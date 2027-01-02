package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import java.io.ByteArrayOutputStream
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.nio.ByteBuffer
import java.time.Duration
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CompletionStage
import java.util.concurrent.Flow
import java.util.concurrent.TimeUnit

@Serializable
data class ChatMessage(val role: String, val content: String)

@Serializable
private data class ChatRequest(
    val model: String,
    val messages: List<ChatMessage>,
    val stream: Boolean = false,
    // null = omitted (local default behavior); false = ask the model to answer
    // directly. Reasoning models otherwise think server-side first, which on
    // ollama.com meant 200 + silence until the request timeout.
    val think: Boolean? = null,
)

@Serializable
private data class RespMessage(val role: String = "", val content: String = "")

/** One Ollama NDJSON chat line. A terminal line carries done=true. */
@Serializable
private data class ChatResponse(
    val message: RespMessage = RespMessage(),
    val done: Boolean = false,
    val error: String? = null,
)

@Serializable
private data class TagModel(val name: String = "")

@Serializable
private data class TagsResponse(val models: List<TagModel> = emptyList())

@Serializable
private data class DetailedTagModel(val name: String = "", val size: Long = 0)

@Serializable
private data class DetailedTagsResponse(val models: List<DetailedTagModel> = emptyList())

@Serializable
private data class RunningModelInfo(val name: String = "", val size_vram: Long = 0, val expires_at: String = "")

@Serializable
private data class RunningModelsResponse(val models: List<RunningModelInfo> = emptyList())

@Serializable
private data class PullRequest(val model: String)

@Serializable
private data class ShowRequest(val model: String)

/** As the rig's own bound on model metadata (local_model_guard.go). */
private const val PROOF_MAX_BYTES = 4 shl 20

/** The whole body, or null -- and the rest is not read -- once it is longer than [max]. */
private class BoundedBody(private val max: Int) : HttpResponse.BodySubscriber<ByteArray?> {
    private val result = CompletableFuture<ByteArray?>()
    private val out = ByteArrayOutputStream()
    private lateinit var subscription: Flow.Subscription

    override fun getBody(): CompletionStage<ByteArray?> = result
    override fun onSubscribe(s: Flow.Subscription) {
        subscription = s
        s.request(Long.MAX_VALUE)
    }
    override fun onNext(item: List<ByteBuffer>) {
        for (buffer in item) {
            if (result.isDone) return
            if (buffer.remaining() > max - out.size()) {
                subscription.cancel()
                result.complete(null)
                return
            }
            out.write(ByteArray(buffer.remaining()).also { buffer.get(it) })
        }
    }
    override fun onError(t: Throwable) { result.completeExceptionally(t) }
    override fun onComplete() { result.complete(out.toByteArray()) }
}

@Serializable
private data class PullProgressLine(
    val status: String = "",
    val total: Long = 0,
    val completed: Long = 0,
    val error: String = "",
)

class OllamaException(message: String) : RuntimeException(message)

internal object OllamaClientErrors {
    fun transport(operation: String): String = "$operation unavailable"
    fun invalidEndpoint(operation: String): String = "$operation failed (invalid endpoint)"
    fun invalidRequest(operation: String): String = "$operation failed (invalid request)"
    fun http(operation: String, status: Int): String = "$operation failed ($status)"
    fun invalidResponse(operation: String): String = "$operation failed (invalid response)"
    fun remote(operation: String): String = "$operation failed (remote error)"
}

/**
 * Minimal non-streaming chat client for any Ollama-compatible /api/chat endpoint.
 *
 * The same request/response shape works against all three of:
 *   - local Ollama:        baseUrl=http://localhost:11434, path=/api/chat
 *   - Ollama Cloud:        baseUrl=https://ollama.com,      path=/api/chat, bearer=OLLAMA_API_KEY
 *   - the ModelRig backend: baseUrl=http://host:8080,       path=/api/v1/chat, bearer=deviceToken
 *
 * Streaming is intentionally omitted for V1; add an NDJSON reader for token
 * streaming in V1.1.
 *
 * [proveLocalModel] is for a source shown as local that is an Ollama daemon and not the rig
 * (#2545): the model must be proven local before every message ([LocalModelProof]).
 */
class OllamaClient(
    private val baseUrl: String,
    private val chatPath: String = "/api/chat",
    private val bearer: String? = null,
    private val think: Boolean? = null,
    connectTimeout: Duration = Duration.ofSeconds(5),
    private val requestTimeout: Duration = Duration.ofSeconds(120),
    private val proveLocalModel: Boolean = false,
    private val proofTimeout: Duration = Duration.ofSeconds(10),
) {
    private val http: HttpClient = HttpClient.newBuilder()
        .connectTimeout(connectTimeout)
        .build()

    private val json = Json { ignoreUnknownKeys = true }

    private fun endpoint(path: String, operation: String): URI = try {
        URI.create(baseUrl.trimEnd('/') + path)
    } catch (_: IllegalArgumentException) {
        throw OllamaException(OllamaClientErrors.invalidEndpoint(operation))
    }

    private val isRig: Boolean get() = chatPath.trimEnd('/').endsWith("/api/v1/chat")

    /** The model reasons are the rig's own; a direct Ollama's or the cloud's 403 stays a 403 (#2684 P2.1). */
    private fun failedStatus(status: Int, body: String?): Int =
        if (isRig) RigRefusal.chatStatus(status, body) else status

    private fun authorize(builder: HttpRequest.Builder, operation: String) {
        try {
            bearer?.let { builder.header("Authorization", "Bearer $it") }
        } catch (_: IllegalArgumentException) {
            throw OllamaException(OllamaClientErrors.invalidRequest(operation))
        }
    }

    private fun sendText(request: HttpRequest, operation: String): HttpResponse<String> =
        try {
            http.send(request, HttpResponse.BodyHandlers.ofString())
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            throw OllamaException(OllamaClientErrors.transport(operation))
        } catch (_: Exception) {
            throw OllamaException(OllamaClientErrors.transport(operation))
        }

    private fun sendLines(request: HttpRequest, operation: String): HttpResponse<java.util.stream.Stream<String>> =
        try {
            http.send(request, HttpResponse.BodyHandlers.ofLines())
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            throw OllamaException(OllamaClientErrors.transport(operation))
        } catch (_: Exception) {
            throw OllamaException(OllamaClientErrors.transport(operation))
        }

    /**
     * #2545: throws unless [model] is proven to run on the daemon itself. Asks the daemon's own
     * /api/tags and /api/show, beside [chatPath], each time -- an answer is never remembered.
     *
     * A daemon that cannot be reached or answers with an error is a source that is down, and a
     * model it does not have is the 404 it would have answered: both stay the failures they
     * were, so the opt-in fallback works as before. Nothing of the conversation is sent.
     */
    private fun requireLocalModel(model: String) {
        if (!proveLocalModel) return
        fun refuse(verdict: LocalModelProof.Verdict): Nothing = throw ModelNotLocalException(verdict)
        if (LocalModelProof.isCloudTagged(model)) refuse(LocalModelProof.Verdict.CLOUD_TAGGED)
        // Another path shape has no known place to ask, so nothing can be proven.
        val root = chatPath.trimEnd('/').takeIf { it.endsWith("/api/chat") }?.removeSuffix("/chat")
            ?: refuse(LocalModelProof.Verdict.UNVERIFIED)
        val tags = proofJson("$root/tags", null)
        when (val listed = LocalModelProof.assessInventory(model, tags)) {
            LocalModelProof.Verdict.LOCAL -> Unit
            LocalModelProof.Verdict.NOT_INSTALLED -> throw OllamaException(OllamaClientErrors.http("chat", 404))
            else -> refuse(listed)
        }
        val show = proofJson("$root/show", json.encodeToString(ShowRequest.serializer(), ShowRequest(model)))
        val verdict = LocalModelProof.assess(model, tags, show)
        if (verdict != LocalModelProof.Verdict.LOCAL) refuse(verdict)
    }

    /**
     * One metadata answer, bounded in size and in time -- the time covers the body too, which
     * HttpRequest.timeout does not. Null when it cannot be read as one: not a proof.
     */
    private fun proofJson(path: String, body: String?): JsonElement? {
        val builder = HttpRequest.newBuilder()
            .uri(endpoint(path, "chat"))
            .timeout(proofTimeout)
        if (body == null) builder.GET()
        else builder.header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString(body))
        authorize(builder, "chat")
        val pending = http.sendAsync(builder.build()) { BoundedBody(PROOF_MAX_BYTES) }
        val resp = try {
            pending.get(proofTimeout.toMillis(), TimeUnit.MILLISECONDS)
        } catch (_: InterruptedException) {
            pending.cancel(true)
            Thread.currentThread().interrupt()
            throw OllamaException(OllamaClientErrors.transport("chat"))
        } catch (_: Exception) {
            pending.cancel(true)
            throw OllamaException(OllamaClientErrors.transport("chat"))
        }
        if (resp.statusCode() !in 200..299) throw OllamaException(OllamaClientErrors.http("chat", resp.statusCode()))
        return resp.body()?.let(LocalModelProof::parse)
    }

    fun chat(model: String, messages: List<ChatMessage>): String {
        requireLocalModel(model)
        val payload = json.encodeToString(
            ChatRequest.serializer(),
            ChatRequest(model = model, messages = messages, stream = false, think = think),
        )
        val builder = HttpRequest.newBuilder()
            .uri(endpoint(chatPath, "chat"))
            .timeout(requestTimeout)
            .header("Content-Type", "application/json")
            .POST(HttpRequest.BodyPublishers.ofString(payload))
        authorize(builder, "chat")

        val resp = sendText(builder.build(), "chat")
        if (resp.statusCode() !in 200..299) {
            RigRefusal.fromErrorBody(resp.statusCode(), resp.body())?.let { throw RigRefusedException(it) }
            throw OllamaException(OllamaClientErrors.http("chat", failedStatus(resp.statusCode(), resp.body())))
        }
        return runCatching {
            json.decodeFromString(ChatResponse.serializer(), resp.body()).message.content
        }.getOrElse {
            throw OllamaException(OllamaClientErrors.invalidResponse("chat"))
        }
    }

    /**
     * Streaming chat: invokes onDelta for each NDJSON token chunk as it arrives.
     * Uses stream=true; each line is a partial ChatResponse whose message.content
     * is the delta.
     */
    fun chatStream(model: String, messages: List<ChatMessage>, record: RecordedTurn? = null, onDelta: (String) -> Unit) =
        chatStream(model, messages, record, answering = { it() }, onDelta = onDelta)

    /** The model check is preflight, not a request for an answer (P2-T1 on #2683). */
    fun chatStream(
        model: String, messages: List<ChatMessage>, record: RecordedTurn? = null,
        answering: (() -> Unit) -> Unit, onPerson: (String) -> Unit = {}, onDelta: (String) -> Unit,
    ) {
        requireLocalModel(model)
        answering { streamAnswer(model, messages, record, onPerson, onDelta) }
    }

    private fun streamAnswer(
        model: String, messages: List<ChatMessage>, record: RecordedTurn?,
        onPerson: (String) -> Unit, onDelta: (String) -> Unit,
    ) {
        var emitted = false
        val reply = StringBuilder()
        // #2613 P2.3: the whole recorded request -- building it included -- is inside the
        // recorded classification below.
        try {
            val payload = json.encodeToString(
                ChatRequest.serializer(),
                ChatRequest(model = model, messages = messages, stream = true, think = think),
            )
            val builder = HttpRequest.newBuilder()
                .uri(endpoint(chatPath, "chat"))
                .timeout(requestTimeout)
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(payload))
            authorize(builder, "chat")
            // U1-S2: the rig records this turn; the headers only name it, the body is unchanged.
            record?.let {
                builder.header(ConversationClient.CONVERSATION_HEADER, it.conversationId)
                builder.header(ConversationClient.MESSAGE_HEADER, it.clientMessageId)
            }
            val resp = sendLines(builder.build(), "chat stream")
            if (resp.statusCode() !in 200..299) {
                val errorBody = RigRefusal.boundedBody(resp.body())
                RigRefusal.fromErrorBody(resp.statusCode(), errorBody)?.let { throw RigRefusedException(it) }
                if (record != null) {
                    // U1-S3c-2: only the authority's own 410 says the conversation is deleted.
                    if (ConversationClient.isAuthorityGone(resp.statusCode(), errorBody, resp.previousResponse().isPresent)) {
                        throw ConversationGoneException()
                    }
                    // As Android (#2610 P2.4): every answer to a recorded turn is typed and
                    // fails closed: the authority's decisions by status, any other 5xx uncertain.
                    throw ConversationTurnRefusedException.fromResponse(resp.statusCode(), errorBody)
                }
                throw OllamaException(OllamaClientErrors.http("chat", failedStatus(resp.statusCode(), errorBody)))
            }
            // U4-P4c: who will answer, if it does (StreamedTurn shows it with the first words).
            // Only the rig knows persons: a direct Ollama's or the cloud's headers are not asked.
            if (isRig) {
                fun header(name: String) = resp.headers().firstValue(name).orElse(null)
                AnsweredBy.of(header(AnsweredBy.ID_HEADER), header(AnsweredBy.NAME_HEADER))?.let(onPerson)
            }
            // Fail-closed streaming (analysis F-005, ported from PR #3): EOF is not
            // success. A dropped socket or proxy timeout also ends the sequence
            // cleanly, so completion requires Ollama's explicit done=true line, and
            // an undecodable line is an error rather than silently skipped.
            var sawDone = false
            resp.body().use { lines -> lines.forEach { line ->
                if (line.isBlank()) return@forEach
                val item = runCatching {
                    json.decodeFromString(ChatResponse.serializer(), line)
                }.getOrElse {
                    throw OllamaException(OllamaClientErrors.invalidResponse("chat stream"))
                }
                item.error?.takeIf { it.isNotBlank() }
                    ?.let { throw OllamaException(OllamaClientErrors.remote("chat stream")) }
                if (item.message.content.isNotEmpty()) {
                    emitted = true
                    reply.append(item.message.content)
                    onDelta(item.message.content)
                }
                if (item.done) sawDone = true
            } }
            if (!sawDone) {
                throw OllamaException(
                    "chat stream ended without done=true — the response was interrupted and is not complete"
                )
            }
            // #2613 P2.3: a recorded turn is a success only with a reply the rig records
            // (non-blank). done=true without one is not an answer: uncertain, not the cloud's.
            if (record != null && reply.isBlank()) {
                throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
            }
        } catch (e: Exception) {
            // As Android (#2610 P2.4b): a recorded turn that ends before any answer for a
            // reason that is not the rig's typed decision -- transport, an empty, cut or
            // error stream -- has an unknown fate on the rig. Not the cloud's to answer.
            if (record != null && !emitted && e !is RigRefusedException &&
                e !is ConversationTurnRefusedException && e !is ConversationGoneException
            ) {
                throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
            }
            throw e
        }
    }

    /** Lists available model names via /api/tags (local) or the backend equivalent. */
    fun listModels(modelsPath: String = "/api/tags"): List<String> {
        val builder = HttpRequest.newBuilder()
            .uri(endpoint(modelsPath, "models"))
            .timeout(Duration.ofSeconds(10))
            .GET()
        authorize(builder, "models")
        val resp = sendText(builder.build(), "models")
        if (resp.statusCode() !in 200..299) {
            throw OllamaException(OllamaClientErrors.http("models", resp.statusCode()))
        }
        return runCatching {
            json.decodeFromString(TagsResponse.serializer(), resp.body())
                .models.map { it.name }.filter { it.isNotEmpty() }
        }.getOrElse {
            throw OllamaException(OllamaClientErrors.invalidResponse("models"))
        }
    }

    data class ModelInfo(val name: String, val sizeBytes: Long)
    data class RunningModel(val name: String, val sizeVramBytes: Long, val expiresAt: String)

    /** Installed models with size (vs. listModels()'s plain names for the chat picker). */
    fun listModelsDetailed(modelsPath: String = "/api/tags"): List<ModelInfo> {
        val builder = HttpRequest.newBuilder()
            .uri(endpoint(modelsPath, "models"))
            .timeout(Duration.ofSeconds(10))
            .GET()
        authorize(builder, "models")
        val resp = sendText(builder.build(), "models")
        if (resp.statusCode() !in 200..299) throw OllamaException(OllamaClientErrors.http("models", resp.statusCode()))
        return runCatching {
            json.decodeFromString(DetailedTagsResponse.serializer(), resp.body())
                .models.filter { it.name.isNotEmpty() }.map { ModelInfo(it.name, it.size) }
        }.getOrElse {
            throw OllamaException(OllamaClientErrors.invalidResponse("models"))
        }
    }

    /** Models currently loaded in memory (Ollama's /api/ps, direct or via backend), with VRAM usage. */
    fun listRunningModels(psPath: String = "/api/ps"): List<RunningModel> {
        val builder = HttpRequest.newBuilder()
            .uri(endpoint(psPath, "running models"))
            .timeout(Duration.ofSeconds(10))
            .GET()
        authorize(builder, "running models")
        val resp = sendText(builder.build(), "running models")
        if (resp.statusCode() !in 200..299) throw OllamaException(OllamaClientErrors.http("running models", resp.statusCode()))
        return runCatching {
            json.decodeFromString(RunningModelsResponse.serializer(), resp.body())
                .models.filter { it.name.isNotEmpty() }.map { RunningModel(it.name, it.size_vram, it.expires_at) }
        }.getOrElse {
            throw OllamaException(OllamaClientErrors.invalidResponse("running models"))
        }
    }

    /**
     * Pulls (downloads) a model, streaming Ollama's NDJSON progress lines back
     * via [onProgress] (status text, bytes completed, bytes total). Can take
     * minutes for a large model.
     */
    fun pullModel(model: String, pullPath: String = "/api/pull", onProgress: (String, Long, Long) -> Unit) {
        val payload = json.encodeToString(PullRequest.serializer(), PullRequest(model))
        val builder = HttpRequest.newBuilder()
            .uri(endpoint(pullPath, "pull"))
            .timeout(Duration.ofHours(2))
            .header("Content-Type", "application/json")
            .POST(HttpRequest.BodyPublishers.ofString(payload))
        authorize(builder, "pull")
        val resp = sendLines(builder.build(), "pull")
        if (resp.statusCode() !in 200..299) throw OllamaException(OllamaClientErrors.http("pull", resp.statusCode()))
        // Same contract as Kaliv's pullModel (1.58.39) and chatStream above:
        // stream end is NOT success. Completion requires BOTH the final
        // status=success line AND the model appearing in the installed list.
        var sawSuccess = false
        resp.body().forEach { line ->
            if (line.isBlank()) return@forEach
            val p = runCatching {
                json.decodeFromString(PullProgressLine.serializer(), line)
            }.getOrElse {
                throw OllamaException(OllamaClientErrors.invalidResponse("pull stream"))
            }
            if (p.error.isNotEmpty()) throw OllamaException(OllamaClientErrors.remote("pull"))
            if (p.status == "success") sawSuccess = true
            onProgress(p.status, p.completed, p.total)
        }
        if (!sawSuccess) {
            throw OllamaException(
                "pull stream ended without Ollama status=success — the download is not complete"
            )
        }
        val modelsPath = if (pullPath.startsWith("/api/v1/")) "/api/v1/models" else "/api/tags"
        val installed = try {
            listModels(modelsPath)
        } catch (_: Exception) {
            throw OllamaException(
                "pull reported success, but installed-model verification failed"
            )
        }
        val latestName = if (model.contains(':')) model else "$model:latest"
        if (model !in installed && latestName !in installed) {
            throw OllamaException(
                "pull reported success, but $model is not present in the installed model list"
            )
        }
    }

    /** Deletes an installed model. Irreversible on the Ollama/rig side. */
    fun deleteModel(model: String, deletePath: String = "/api/delete") {
        val payload = json.encodeToString(PullRequest.serializer(), PullRequest(model))
        val builder = HttpRequest.newBuilder()
            .uri(endpoint(deletePath, "delete"))
            .timeout(Duration.ofSeconds(15))
            .header("Content-Type", "application/json")
            .method("DELETE", HttpRequest.BodyPublishers.ofString(payload))
        authorize(builder, "delete")
        val resp = sendText(builder.build(), "delete")
        if (resp.statusCode() !in 200..299) throw OllamaException(OllamaClientErrors.http("delete", resp.statusCode()))
    }
}
