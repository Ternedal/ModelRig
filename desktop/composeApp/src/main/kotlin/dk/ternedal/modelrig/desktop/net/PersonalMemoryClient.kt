package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.UncheckedIOException
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.nio.ByteBuffer
import java.time.Duration
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CompletionStage
import java.util.concurrent.ExecutionException
import java.util.concurrent.Flow
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/** One thing Kaliv remembers, as the rig shows it. [version] names it as it was seen here. */
data class RememberedItem(
    val id: String,
    val version: String,
    val subject: String,
    val predicate: String,
    val value: String,
    val reviewStatus: String,
    val sourceType: String,
    val createdAt: Double,
    val updatedAt: Double,
    val expiresAt: Double?,
    val canCorrect: Boolean,
    val canForget: Boolean,
)

/** Why the rig did not do it, or why it is not known whether it did. */
enum class MemoryProblem {
    /** The rig has no such routes: its switch is off, or it is older. */
    OFF,
    NO_GRANT,
    UNPAIRED,
    UNAVAILABLE,
    UNREACHABLE,
    GONE,
    CHANGED,
    NOT_CHANGEABLE,
    /** A change was asked for, and nothing says what came of it. */
    UNKNOWN,
    /** The change was made, and then the device's access ended. */
    DONE_ACCESS_ENDED,
}

sealed interface MemoryAnswer<out T> {
    data class Ok<T>(val value: T) : MemoryAnswer<T>
    data class No(val problem: MemoryProblem) : MemoryAnswer<Nothing>
}

data class MemoryPage(val items: List<RememberedItem>, val nextCursor: String)

/** What the screen needs from the rig. Blocking; never throws. */
interface PersonalMemoryApi {
    fun page(cursor: String): MemoryAnswer<MemoryPage>
    fun correct(item: RememberedItem, value: String): MemoryAnswer<RememberedItem>
    fun forget(item: RememberedItem): MemoryAnswer<Unit>
}

/**
 * U2-M1c-4 (#2655): see, correct and forget what Kaliv remembers, on the rig
 * (`docs/system/UNIFIED_U2_PERSONAL_MEMORY.md`). The same contract and the same readings as
 * Android's `PersonalMemoryClient` (#2722). Only the rig is asked, and nothing it answers is stored
 * on this pc or put into an error text.
 */
class PersonalMemoryClient internal constructor(
    baseUrl: String,
    private val token: String?,
    private val answerWithin: Duration, // until the answer begins
    private val doneWithin: Duration, // until it has been read
) : PersonalMemoryApi {
    /** The rig may wait 15 s for its worker, twice. */
    constructor(baseUrl: String, token: String?) : this(baseUrl, token, Duration.ofSeconds(45), Duration.ofSeconds(60))

    private val base = baseUrl.trimEnd('/')

    override fun page(cursor: String): MemoryAnswer<MemoryPage> =
        ask("list", mapOf("cursor" to cursor), changes = false) { root ->
            val items = (root.getValue("memories") as List<*>).map(::item)
            check(items.distinctBy { it.id }.size == items.size) { "a memory twice" } // the list is keyed by id
            MemoryPage(items, (root["next_cursor"] as String).also { check(it.isEmpty() || items.isNotEmpty()) })
        }

    override fun correct(item: RememberedItem, value: String): MemoryAnswer<RememberedItem> =
        ask("correct", mapOf("id" to item.id, "version" to item.version, "value" to value), changes = true) { root ->
            // A correction is a new memory in the old one's place, with the text that was asked for.
            item(root["memory"]).also { check(it.id != item.id && it.value.trim() == value.trim()) }
        }

    override fun forget(item: RememberedItem): MemoryAnswer<Unit> =
        ask("forget", mapOf("id" to item.id, "version" to item.version), changes = true) { root ->
            check("memory" in root && root["memory"] == null)
        }

    private fun <T> ask(action: String, body: Map<String, String>, changes: Boolean, read: (Map<String, Any?>) -> T): MemoryAnswer<T> {
        val once = Once(buildJsonObject { body.forEach { (k, v) -> put(k, v) } }.toString().toByteArray())
        val request = runCatching {
            HttpRequest.newBuilder(URI.create("$base$PATH/$action"))
                .header("Content-Type", "application/json")
                .apply { token?.let { header("Authorization", "Bearer $it") } }
                .timeout(answerWithin)
                .POST(once)
                .build()
        }.getOrNull() ?: return MemoryAnswer.No(MemoryProblem.UNREACHABLE)
        return try {
            val resp = send(request)
            if (resp.statusCode() == 200) MemoryAnswer.Ok(read(strictJsonObject(checkNotNull(resp.body()) { "too long" })))
            else MemoryAnswer.No(problem(resp, changes))
        } catch (e: Exception) {
            if (e is InterruptedException) Thread.currentThread().interrupt()
            val why = if (e is ExecutionException) e.cause else e
            MemoryAnswer.No(
                when {
                    // Not from the kind of error: a connection refused can be a second attempt's.
                    // Asked by closing it, so the answer still holds if the JDK comes for the body later.
                    once.close() -> MemoryProblem.UNREACHABLE
                    changes -> MemoryProblem.UNKNOWN
                    why is IOException || why is java.util.concurrent.TimeoutException -> MemoryProblem.UNREACHABLE
                    else -> MemoryProblem.UNAVAILABLE
                },
            )
        }
    }

    /**
     * A body that can be handed over once. Whether the JDK sends a POST again is a setting of the whole
     * program (`jdk.httpclient.enableAllMethodRetry`), so it is not left to that: a second attempt stops
     * here, before anything of it is written, and the rig never gets a change twice.
     */
    internal class Once(private val body: ByteArray) : HttpRequest.BodyPublisher {
        private enum class Is { WAITING, HANDED_OVER, CLOSED }
        private val state = AtomicReference(Is.WAITING)

        /**
         * True: the body was not handed over and never will be, so the rig cannot have got the request.
         * False: it may have. Giving up the wait does not stop the JDK at once, so this has to.
         */
        fun close(): Boolean = state.compareAndSet(Is.WAITING, Is.CLOSED) || state.get() == Is.CLOSED

        override fun contentLength(): Long = if (state.get() != Is.WAITING) throw UncheckedIOException(IOException(AGAIN)) else body.size.toLong()
        override fun subscribe(subscriber: Flow.Subscriber<in ByteBuffer>) {
            if (state.compareAndSet(Is.WAITING, Is.HANDED_OVER)) HttpRequest.BodyPublishers.ofByteArray(body).subscribe(subscriber)
            else HttpRequest.BodyPublishers.fromPublisher { it.onSubscribe(None); it.onError(IOException(AGAIN)) }.subscribe(subscriber)
        }
        private object None : Flow.Subscription {
            override fun request(n: Long) = Unit
            override fun cancel() = Unit
        }
        private companion object { const val AGAIN = "a request is sent once" }
    }

    /**
     * No redirect, and a connection of its own: one kept from earlier may be dead, and then nobody
     * could say whether a change was made. The wait has an end also while the body is read, which the
     * request's own timeout does not cover.
     */
    private fun send(request: HttpRequest): HttpResponse<ByteArray?> {
        val http = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(5)).followRedirects(HttpClient.Redirect.NEVER).build()
        try {
            return http.sendAsync(request) { info -> Whole(if (info.statusCode() == 200) MOST else MOST_REFUSAL) }
                .get(doneWithin.toMillis(), TimeUnit.MILLISECONDS)
        } finally {
            http.shutdownNow()
        }
    }

    /** The whole body, or null if it is longer than [most]: a part of it is never judged. */
    private class Whole(private val most: Int) : HttpResponse.BodySubscriber<ByteArray?> {
        private val all = CompletableFuture<ByteArray?>()
        private val read = ByteArrayOutputStream()
        private var from: Flow.Subscription? = null

        override fun getBody(): CompletionStage<ByteArray?> = all
        override fun onSubscribe(subscription: Flow.Subscription) {
            from = subscription
            subscription.request(Long.MAX_VALUE)
        }
        override fun onNext(parts: List<ByteBuffer>) {
            if (all.isDone) return
            for (part in parts) {
                if (read.size() + part.remaining() > most) {
                    all.complete(null)
                    from?.cancel()
                    return
                }
                read.writeBytes(ByteArray(part.remaining()).also(part::get))
            }
        }
        override fun onError(problem: Throwable) { all.completeExceptionally(problem) }
        override fun onComplete() { all.complete(read.toByteArray()) }
    }

    /**
     * From what the rig is known to answer. Anything else, also with a status the rig uses, may
     * come from something between, so it says nothing about whether a change was made.
     */
    private fun problem(resp: HttpResponse<ByteArray?>, changes: Boolean): MemoryProblem {
        val code = resp.statusCode()
        val body = resp.body() ?: ByteArray(0)
        val said = runCatching { strictJsonObject(body) }.getOrNull()
        val reason = if ((said?.get("error") as? String).isNullOrBlank()) null else said?.get("reason") as? String
        return when {
            code == 401 && said?.keys == setOf("error") && said["error"] in NOT_PAIRED -> MemoryProblem.UNPAIRED
            code == 404 && String(body, Charsets.UTF_8).trim() == "404 page not found" -> MemoryProblem.OFF
            else -> REFUSALS[code to reason] ?: if (changes) CHANGE_REFUSALS[code to reason] else null
        } ?: if (changes) MemoryProblem.UNKNOWN else MemoryProblem.UNAVAILABLE
    }

    /**
     * Every field the rig always sends (`personalMemory` in `personal_memory_api.go`), or an exception.
     * A field more is let through: the rig may be newer than the app.
     */
    private fun item(row: Any?): RememberedItem {
        val o = row as Map<*, *>
        fun text(key: String) = (o[key] as String).also { check(it.isNotEmpty()) }
        fun time(key: String) = o[key] as Double
        text("kind") // not shown, but a memory without it is not whole
        check("expires_at" in o)
        return RememberedItem(
            id = text("id"), version = text("version"), subject = text("subject"), predicate = text("predicate"),
            value = text("value"), reviewStatus = text("review_status"), sourceType = text("source_type"),
            createdAt = time("created_at"), updatedAt = time("updated_at"), expiresAt = o["expires_at"] as Double?,
            canCorrect = o["can_correct"] as Boolean, canForget = o["can_forget"] as Boolean,
        )
    }

    companion object {
        const val PATH = "/api/v1/memories"

        /** 50 memories of 20,000 characters, escaped, are 6 MB; a refusal is one line. */
        internal const val MOST = 8 shl 20
        internal const val MOST_REFUSAL = 4096

        /** The two answers of the rig's `authMW` (`backend/internal/httpapi/server.go`). */
        private val NOT_PAIRED = setOf<Any?>("missing bearer token", "invalid token")

        /** What `personal_memory_api.go` answers to anything, before something was done. */
        private val REFUSALS = mapOf(
            (400 to "invalid_request") to MemoryProblem.UNAVAILABLE,
            (403 to "personal_memory_grant_required") to MemoryProblem.NO_GRANT,
            (503 to "memory_unavailable") to MemoryProblem.UNAVAILABLE,
        )

        /** What it answers only to a correction or a forgetting. */
        private val CHANGE_REFUSALS = mapOf(
            (403 to "memory_changed_access_ended") to MemoryProblem.DONE_ACCESS_ENDED,
            (404 to "memory_gone") to MemoryProblem.GONE,
            (409 to "memory_changed") to MemoryProblem.CHANGED,
            (422 to "memory_not_changeable") to MemoryProblem.NOT_CHANGEABLE,
            (503 to "memory_change_unknown") to MemoryProblem.UNKNOWN,
        )
    }
}
