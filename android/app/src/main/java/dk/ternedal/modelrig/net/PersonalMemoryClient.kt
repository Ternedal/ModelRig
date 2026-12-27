package dk.ternedal.modelrig.net

import okhttp3.ConnectionPool
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.json.JSONArray
import org.json.JSONObject
import java.net.ConnectException
import java.net.UnknownHostException
import java.util.concurrent.TimeUnit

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
 * U2-M1c-3 (#2655): see, correct and forget what Kaliv remembers, on the rig
 * (`docs/system/UNIFIED_U2_PERSONAL_MEMORY.md`). Only the rig is asked, and nothing it answers
 * is stored on the phone or put into an error text.
 */
class PersonalMemoryClient(baseUrl: String, private val token: String?, mostMs: Long = 60_000) : PersonalMemoryApi {
    private val base = baseUrl.trimEnd('/')
    private val jsonType = "application/json".toMediaType()

    // A change is sent once: no redirect, no retry, and no connection kept from earlier that
    // may be dead, because then nobody could say whether it was made.
    private val http = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(45, TimeUnit.SECONDS) // the rig may wait 15 s for its worker, twice
        .callTimeout(mostMs, TimeUnit.MILLISECONDS) // and all of it, however slowly the answer comes
        .followRedirects(false)
        .followSslRedirects(false)
        .retryOnConnectionFailure(false)
        .connectionPool(ConnectionPool(0, 1, TimeUnit.SECONDS))
        .build()

    override fun page(cursor: String): MemoryAnswer<MemoryPage> =
        ask("list", JSONObject().put("cursor", cursor), changes = false) { root ->
            val rows = root.get("memories") as JSONArray
            val items = List(rows.length()) { item(rows.get(it) as JSONObject) }
            check(items.distinctBy { it.id }.size == items.size) { "a memory twice" } // the list is keyed by id
            MemoryPage(items, (root.get("next_cursor") as String).also { check(it.isEmpty() || items.isNotEmpty()) })
        }

    override fun correct(item: RememberedItem, value: String): MemoryAnswer<RememberedItem> =
        ask("correct", JSONObject().put("id", item.id).put("version", item.version).put("value", value), changes = true) { root ->
            // A correction is a new memory in the old one's place, with the text that was asked for.
            item(root.get("memory") as JSONObject).also { check(it.id != item.id && it.value.trim() == value.trim()) }
        }

    override fun forget(item: RememberedItem): MemoryAnswer<Unit> =
        ask("forget", JSONObject().put("id", item.id).put("version", item.version), changes = true) { root ->
            check(root.has("memory") && root.isNull("memory"))
        }

    private fun <T> ask(action: String, body: JSONObject, changes: Boolean, read: (JSONObject) -> T): MemoryAnswer<T> {
        val request = runCatching {
            Request.Builder().url("$base$PATH/$action").post(body.toString().toRequestBody(jsonType))
                .apply { token?.let { header("Authorization", "Bearer $it") } }.build()
        }.getOrNull() ?: return MemoryAnswer.No(MemoryProblem.UNREACHABLE)
        return try {
            http.newCall(request).execute().use { resp ->
                if (resp.code == 200) MemoryAnswer.Ok(read(strictJsonObject(whole(resp, MOST))))
                else MemoryAnswer.No(problem(resp, changes))
            }
        } catch (e: Exception) {
            MemoryAnswer.No(
                when {
                    e is ConnectException || e is UnknownHostException -> MemoryProblem.UNREACHABLE // nothing was sent
                    changes -> MemoryProblem.UNKNOWN
                    e is java.io.IOException -> MemoryProblem.UNREACHABLE
                    else -> MemoryProblem.UNAVAILABLE
                },
            )
        }
    }

    /** The whole body, or an exception if it is longer than [most]: a part of it is never judged. */
    private fun whole(resp: Response, most: Long): ByteArray {
        val source = resp.body.source()
        check(!source.request(most + 1)) { "too long" }
        return source.readByteArray()
    }

    /**
     * From what the rig is known to answer. Anything else, also with a status the rig uses, may
     * come from something between, so it says nothing about whether a change was made.
     */
    private fun problem(resp: Response, changes: Boolean): MemoryProblem {
        val body = whole(resp, MOST_REFUSAL)
        val said = runCatching { strictJsonObject(body) }.getOrNull()
        val reason = if ((said?.opt("error") as? String).isNullOrBlank()) null else said?.opt("reason") as? String
        return when {
            resp.code == 401 && said != null && said.length() == 1 && said.opt("error") in NOT_PAIRED -> MemoryProblem.UNPAIRED
            resp.code == 404 && String(body, Charsets.UTF_8).trim() == "404 page not found" -> MemoryProblem.OFF
            else -> REFUSALS[resp.code to reason] ?: if (changes) CHANGE_REFUSALS[resp.code to reason] else null
        } ?: if (changes) MemoryProblem.UNKNOWN else MemoryProblem.UNAVAILABLE
    }

    /**
     * Every field the rig always sends (`personalMemory` in `personal_memory_api.go`), or an exception.
     * A field more is let through: the rig may be newer than the app.
     */
    private fun item(o: JSONObject): RememberedItem {
        fun text(key: String) = (o.get(key) as String).also { check(it.isNotEmpty()) }
        fun time(key: String) = (o.get(key) as Number).toDouble()
        text("kind") // not shown, but a memory without it is not whole
        return RememberedItem(
            id = text("id"), version = text("version"), subject = text("subject"), predicate = text("predicate"),
            value = text("value"), reviewStatus = text("review_status"), sourceType = text("source_type"),
            createdAt = time("created_at"), updatedAt = time("updated_at"),
            expiresAt = if (o.get("expires_at") == JSONObject.NULL) null else time("expires_at"),
            canCorrect = o.get("can_correct") as Boolean, canForget = o.get("can_forget") as Boolean,
        )
    }

    companion object {
        const val PATH = "/api/v1/memories"

        /** 50 memories of 20,000 characters, escaped, are 6 MB; a refusal is one line. */
        internal const val MOST = 8L shl 20
        internal const val MOST_REFUSAL = 4096L

        /** The two answers of the rig's `authMW` (`backend/internal/httpapi/server.go`). */
        private val NOT_PAIRED = setOf<Any>("missing bearer token", "invalid token")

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
