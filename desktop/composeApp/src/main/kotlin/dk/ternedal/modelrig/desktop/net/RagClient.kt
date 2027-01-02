package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.time.Duration

@Serializable
private data class RagChatRequest(
    val query: String,
    val top_k: Int = 4,
    val model: String? = null,
    val source: String? = null,
    val system: String? = null,
)

@Serializable
private data class RagSourceHit(val source: String = "")

@Serializable
private data class RagSourcesLine(val sources: List<RagSourceHit>? = null)

@Serializable
private data class RagMsg(val content: String = "")

@Serializable
private data class RagContentLine(
    val message: RagMsg = RagMsg(),
    val done: Boolean = false,
)

@Serializable
private data class RagErrorLine(
    val error: String = "",
    // An error line can be the rig's refusal ({"error", "reason", "status": 403}). Raw JSON on
    // purpose: a status or a reason of an unexpected type must not make the line undecodable,
    // which would lose the error altogether.
    val reason: JsonElement? = null,
    val status: JsonElement? = null,
)

@Serializable
private data class RagPhaseLine(val phase: String = "", val person: JsonElement? = null)

@Serializable
private data class RagSourceEntry(val source: String = "")

@Serializable
private data class RagSourceListResponse(val sources: List<RagSourceEntry> = emptyList())

/**
 * Hvad en linje i `/rag/chat`-stroemmen ER -- afgjort af dens FORM, ikke dens
 * plads i stroemmen.
 *
 * Den tidligere loekke genkendte kildehovedet med `if (first)`. Det virkede,
 * fordi hovedet altid kom foerst, men det gjorde parseren afhaengig af
 * raekkefoelgen: den dag workeren udsender en linje foer hovedet -- fx
 * fase-signalet (ROADMAP, fase-signal) -- ville `first` blive brugt op paa den
 * linje, hovedet ville falde igennem til indholdsgrenen, og kildechipsene
 * ville forsvinde UDEN en fejl. En tavs forsvinding er den dyreste slags.
 *
 * Formbaseret dispatch gaer det umuligt og giver samtidig paritet med Androids
 * `StreamContract`, som allerede afgoer efter form. Ukendte linjer bliver
 * [Event.Ignored] -- praecis som Androids `StreamEvent.Ignored` -- saa nye
 * event-typer er additive og bagudkompatible.
 */
internal object RagStreamParser {
    private val json = Json { ignoreUnknownKeys = true }

    internal sealed interface Event {
        data class Sources(val names: List<String>) : Event
        data class Delta(val text: String) : Event

        /** Workerens terminale linje. `trailingDelta` kan baere sidste tekst. */
        data class Done(val trailingDelta: String = "") : Event

        /**
         * Hvad riggen laver lige nu, med dens egne ord.
         *
         * Workeren udsender `searching` foer retrieval og `generating` foer
         * foerste token. Bevidst IKKE indhold: en fase maa aldrig taelle som
         * svar, ellers ville en stroem der annoncerede en fase og saa doede
         * ligne et afbrudt svar i stedet for et der aldrig startede.
         */
        data class Phase(val name: String, /** U4-P4c: who answers, when the rig says so. */ val person: String? = null) : Event

        /**
         * En bar `{"error": "..."}` fra workeren.
         *
         * Den linje forsvandt tavst her: den har ingen `message.content`, saa
         * den gamle afkodning gav en tom delta og droppede den. Workeren
         * udsender den netop for at efterlade en GRUND paa traaden naar Ollama
         * doer midt i et svar (`main_impl.py`, /rag/chat). Uden dette tilfaelde
         * saa brugeren et afbrudt svar uden aarsag.
         */
        data object Failure : Event

        /**
         * The error line is the rig REFUSING (the egress lock): status 403 and a reason the app
         * knows. Kept apart from [Failure] so the reader can say what happened instead of
         * "remote error".
         */
        data class Refused(val refusal: RigRefusal) : Event

        data object Ignored : Event
    }

    fun parse(line: String): Event {
        if (line.isBlank()) return Event.Ignored
        val sources = runCatching {
            json.decodeFromString(RagSourcesLine.serializer(), line).sources
        }.getOrNull()
        if (sources != null) {
            return Event.Sources(sources.map { it.source }.filter { it.isNotEmpty() })
        }
        val errorLine = runCatching {
            json.decodeFromString(RagErrorLine.serializer(), line)
        }.getOrNull()
        if (errorLine != null && errorLine.error.isNotEmpty()) {
            RigRefusal.fromStreamError(errorLine.status, errorLine.reason)?.let { return Event.Refused(it) }
            return Event.Failure
        }
        val phase = runCatching { json.decodeFromString(RagPhaseLine.serializer(), line) }.getOrNull()
        if (phase != null && phase.phase.isNotEmpty()) return Event.Phase(phase.phase, AnsweredBy.of(phase.person))
        val content = runCatching {
            json.decodeFromString(RagContentLine.serializer(), line)
        }.getOrNull() ?: return Event.Ignored
        if (content.done) return Event.Done(content.message.content)
        return if (content.message.content.isNotEmpty()) {
            Event.Delta(content.message.content)
        } else {
            Event.Ignored
        }
    }

    /**
     * Hvad en udtoemt stroem betyder. Null = en aegte fuldfoerelse.
     *
     * Samme ordlyd som Androids `StreamContract.terminalFailure`, saa de to
     * klienter siger det samme til den samme bruger: et afbrudt svar og et
     * svar der aldrig startede er forskellige fejl, og ingen af dem er succes.
     */
    fun terminalFailure(sawTerminal: Boolean, sawContent: Boolean): String? = when {
        sawTerminal -> null
        sawContent -> INTERRUPTED
        else -> EMPTY
    }

    const val INTERRUPTED = "svaret blev afbrudt undervejs — forbindelsen lukkede før modellen var færdig; prøv igen"
    const val EMPTY = "intet svar modtaget (tom stream) — prøv igen"
}

internal object RagClientErrors {
    fun transport(operation: String): String = "$operation unavailable"
    fun invalidEndpoint(operation: String): String = "$operation failed (invalid endpoint)"
    fun http(operation: String, status: Int): String = "$operation failed ($status)"
    fun worker(operation: String): String = "$operation failed (worker error)"
    fun invalidResponse(operation: String): String = "$operation failed (invalid response)"
}
/**
 * Client for the ModelRig backend's RAG endpoints (`/api/v1/rag/chat`,
 * `/api/v1/rag/sources`). Deliberately separate from `OllamaClient`/
 * `ChatRouter`: RAG only makes sense against the backend+worker, never local
 * Ollama directly or Ollama Cloud, so it isn't part of the local/cloud
 * auto-fallback -- it's its own explicit mode.
 *
 * Mirrors Android's `ModelRigClient.ragChatStream()` / `listRagSources()`
 * exactly (same request/response shapes, already verified against the
 * worker's actual contract there): first NDJSON line is a sources header
 * (`{"sources":[{"source":...}]}`), then chat-shaped lines
 * (`{"message":{"content":...}}`).
 *
 * Known simplification (same as Android): single-shot per question -- the
 * worker's `/rag/chat` takes one `query` string, not a message list, so prior
 * conversation turns aren't fed back in as context.
 */

class RagClient(private val baseUrl: String, private val bearer: String?) {
    private val http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).build()
    private val json = Json { ignoreUnknownKeys = true }

    private fun endpoint(path: String, operation: String): URI = try {
        URI.create(baseUrl.trimEnd('/') + path)
    } catch (_: IllegalArgumentException) {
        throw OllamaException(RagClientErrors.invalidEndpoint(operation))
    }

    private fun sendLines(request: HttpRequest, operation: String): HttpResponse<java.util.stream.Stream<String>> =
        try {
            http.send(request, HttpResponse.BodyHandlers.ofLines())
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            throw OllamaException(RagClientErrors.transport(operation))
        } catch (_: Exception) {
            throw OllamaException(RagClientErrors.transport(operation))
        }

    private fun sendText(request: HttpRequest, operation: String): HttpResponse<String> =
        try {
            http.send(request, HttpResponse.BodyHandlers.ofString())
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            throw OllamaException(RagClientErrors.transport(operation))
        } catch (_: Exception) {
            throw OllamaException(RagClientErrors.transport(operation))
        }

    fun chatStream(
        query: String,
        model: String?,
        sourceFilter: String?,
        onSources: (List<String>) -> Unit,
        // onPhase staar FOER onDelta med vilje: kaldstederne bruger
        // trailing-lambda for deltaerne, og Kotlin binder den til den SIDSTE
        // parameter. Med onPhase sidst bandt deltaerne til fasen.
        onPhase: (String) -> Unit = {},
        // U1-S3d: the rig records this document turn (#2628, design doc section 13). Null:
        // unrecorded, exactly as before.
        record: RecordedTurn? = null,
        /** The instructions a typed turn to the rig carries (U4-P2a); the person chosen there comes first. */
        system: String? = null,
        /** U4-P4c: who answers, said before the words. */
        onPerson: (String) -> Unit = {},
        onDelta: (String) -> Unit,
    ) {
        var emitted = false
        val reply = StringBuilder()
        try {
        val payload = json.encodeToString(
            RagChatRequest.serializer(),
            RagChatRequest(query = query, model = model, source = sourceFilter, system = system?.trim()?.takeIf { it.isNotEmpty() }),
        )
        val builder = HttpRequest.newBuilder()
            .uri(endpoint("/api/v1/rag/chat", "rag chat"))
            .timeout(Duration.ofSeconds(120))
            .header("Content-Type", "application/json")
            .POST(HttpRequest.BodyPublishers.ofString(payload))
        bearer?.let { builder.header("Authorization", "Bearer $it") }
        // The headers only name the turn; the body is the same either way (as OllamaClient).
        record?.let {
            builder.header(ConversationClient.CONVERSATION_HEADER, it.conversationId)
            builder.header(ConversationClient.MESSAGE_HEADER, it.clientMessageId)
        }

        val resp = sendLines(builder.build(), "rag chat")
        if (resp.statusCode() !in 200..299) {
            val errorBody = RigRefusal.boundedBody(resp.body())
            RigRefusal.fromErrorBody(resp.statusCode(), errorBody)
                ?.let { throw RigRefusedException(it) }
            if (record != null) {
                // As the recorded chat turn: only the authority's own 410 is a deletion; every
                // other answer to a recorded turn is typed and fails closed.
                if (ConversationClient.isAuthorityGone(resp.statusCode(), errorBody, resp.previousResponse().isPresent)) {
                    throw ConversationGoneException()
                }
                throw ConversationTurnRefusedException.fromResponse(resp.statusCode(), errorBody)
            }
            throw OllamaException(RagClientErrors.http("rag chat", resp.statusCode()))
        }
        // U1-S3d: a rig that records the turn says so before it runs it (#2628). One without
        // that answers the document turn unrecorded; its answer is not shown (as Android).
        if (record != null && resp.headers().firstValue(ConversationTurnRefusedException.USER_SEQ_HEADER)
                .orElse(null)?.toLongOrNull()?.let { it > 0 } != true
        ) {
            resp.body().close()
            throw ConversationTurnRefusedException(ConversationTurnRefusedException.NOT_RECORDED)
        }
        // Fail-closed, som OllamaClient.chatStream (F-005) og som Androids
        // ragChatStream: EOF er ikke succes. Et droppet socket eller en
        // proxy-timeout afslutter ogsaa sekvensen paent, saa fuldfoerelse
        // kraever workerens terminale linje -- og et afbrudt svar skal
        // skelnes fra et der aldrig startede.
        var sawDone = false
        var sawContent = false
        resp.body().forEach { line ->
            when (val event = RagStreamParser.parse(line)) {
                is RagStreamParser.Event.Sources -> onSources(event.names)
                // En fase er IKKE indhold: sawContent staar, saa en stroem der
                // kun naaede at annoncere en fase rapporteres som "aldrig
                // startet", ikke som "afbrudt undervejs".
                is RagStreamParser.Event.Phase -> { event.person?.let(onPerson); onPhase(event.name) }
                is RagStreamParser.Event.Delta -> {
                    sawContent = true
                    if (event.text.isNotEmpty()) emitted = true
                    reply.append(event.text)
                    onDelta(event.text)
                }
                is RagStreamParser.Event.Done -> {
                    if (event.trailingDelta.isNotEmpty()) {
                        sawContent = true
                        emitted = true
                        reply.append(event.trailingDelta)
                        onDelta(event.trailingDelta)
                    }
                    sawDone = true
                }
                is RagStreamParser.Event.Refused -> throw RigRefusedException(event.refusal, afterContent = sawContent)
                RagStreamParser.Event.Failure ->
                    throw OllamaException(RagClientErrors.worker("rag chat"))
                RagStreamParser.Event.Ignored -> Unit
            }
        }
        RagStreamParser.terminalFailure(sawDone, sawContent)?.let { throw OllamaException(it) }
        // As the recorded chat turn: done without a reply is no answer.
        if (record != null && reply.isBlank()) {
            throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
        }
        } catch (e: Exception) {
            // As the recorded chat turn (#2610 P2.4b): a recorded turn that ends before any
            // answer, for a reason that is not the rig's typed decision, has an unknown fate on
            // the rig. The sources and phase lines are not an answer. After the first words the
            // failure is the stream's own; the words shown stay (provisional).
            if (record != null && !emitted && e !is RigRefusedException &&
                e !is ConversationTurnRefusedException && e !is ConversationGoneException
            ) {
                throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
            }
            throw e
        }
    }

    /** Lists ingested RAG source names, for the source-filter picker. */
    fun listSources(): List<String> {
        val builder = HttpRequest.newBuilder()
            .uri(endpoint("/api/v1/rag/sources", "rag sources"))
            .timeout(Duration.ofSeconds(10))
            .GET()
        bearer?.let { builder.header("Authorization", "Bearer $it") }
        val resp = sendText(builder.build(), "rag sources")
        if (resp.statusCode() !in 200..299) {
            throw OllamaException(RagClientErrors.http("rag sources", resp.statusCode()))
        }
        return runCatching {
            json.decodeFromString(RagSourceListResponse.serializer(), resp.body())
                .sources.map { it.source }.filter { it.isNotEmpty() }
        }.getOrElse {
            throw OllamaException(RagClientErrors.invalidResponse("rag sources"))
        }
    }
}
