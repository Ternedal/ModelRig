package dk.ternedal.modelrig.net

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.TimeUnit

/**
 * Unified U1-S3a: the phone's side of the rig's conversation authority
 * (`docs/system/UNIFIED_U1_CONVERSATION_AUTHORITY.md`, sections 4, 8 and 9).
 *
 * O6 (Anders 16/12): the app uses the rig's conversations when the rig answers
 * this API, and only then. There is no app setting; the rig's
 * `KALIV_CONVERSATIONS_API` is the one switch.
 *
 * Nothing here talks to the cloud. O5 (Anders 16/12): a turn the cloud answered
 * is written to the rig afterwards with [append]; the cloud still gets only the
 * current message (#2248, `CloudCurrentMessageOnlyTest`).
 */
class ConversationClient(baseUrl: String, private val token: String?) {

    enum class Availability { AVAILABLE, OFF, UNAVAILABLE, UNAUTHORIZED, UNREACHABLE }


    private val base = baseUrl.trimEnd('/')
    private val http = OkHttpClient.Builder()
        .connectTimeout(3, TimeUnit.SECONDS)
        .readTimeout(10, TimeUnit.SECONDS)
        .build()
    private val jsonType = "application/json".toMediaType()

    /**
     * Whether the rig keeps conversations now. A rig with the switch off has no
     * routes (404); a rig whose store did not open answers 503. Never throws.
     */
    fun availability(): Availability = try {
        http.newCall(request("$base$PATH?limit=1").get().build()).execute().use { resp ->
            when (resp.code) {
                200 -> Availability.AVAILABLE
                404 -> Availability.OFF
                401 -> Availability.UNAUTHORIZED
                503 -> Availability.UNAVAILABLE
                else -> Availability.UNAVAILABLE
            }
        }
    } catch (_: Exception) {
        Availability.UNREACHABLE
    }

    /**
     * Creates the conversation on the rig, or finds it (PUT is idempotent by id).
     * Throws [ConversationGoneException] for a deleted id, and [ModelRigException]
     * for anything else that is not 200/201.
     */
    fun ensure(id: String, title: String, source: String, model: String) {
        require(isUuid(id)) { "conversation id must be a lowercase UUID" }
        val body = JSONObject().put("title", titleFor(title)).put("source", labelFor(source)).put("model", labelFor(model))
        http.newCall(request("$base$PATH/$id").put(body.toString().toRequestBody(jsonType)).build()).execute().use { resp ->
            when (resp.code) {
                200, 201 -> Unit
                410 -> throw ConversationGoneException()
                else -> throw ModelRigException("conversation create failed (${resp.code})")
            }
        }
    }

    /**
     * Appends one message (O5: a turn the cloud answered). Idempotent by
     * [clientMessageId]: sending the same message again is a replay, not a copy.
     */
    fun append(id: String, clientMessageId: String, role: String, content: String) {
        require(isUuid(id) && isUuid(clientMessageId)) { "ids must be lowercase UUIDs" }
        require(role == "user" || role == "assistant") { "role must be user or assistant" }
        val body = JSONObject().put("client_message_id", clientMessageId).put("role", role).put("content", content)
        http.newCall(request("$base$PATH/$id/messages").post(body.toString().toRequestBody(jsonType)).build()).execute().use { resp ->
            when (resp.code) {
                200, 201 -> Unit
                410 -> throw ConversationGoneException()
                else -> throw ModelRigException("conversation append failed (${resp.code})")
            }
        }
    }

    /** A conversation as the rig lists it (U1-S3b). */
    data class RemoteConversation(val id: String, val title: String, val source: String, val model: String, val lastSeq: Long)

    /** A message as the rig keeps it (U1-S3b). */
    data class RemoteMessage(val seq: Long, val role: String, val content: String, val deviceId: String, val clientMessageId: String)

    data class Page<T>(val items: List<T>, val next: String?, val hasMore: Boolean)

    /** One page of the rig's conversations, newest first. */
    fun list(cursor: String? = null, limit: Int = 100): Page<RemoteConversation> {
        val q = "?limit=$limit" + (cursor?.let { "&cursor=" + java.net.URLEncoder.encode(it, "UTF-8") } ?: "")
        http.newCall(request("$base$PATH$q").get().build()).execute().use { resp ->
            if (resp.code != 200) throw ModelRigException("conversation list failed (${resp.code})")
            val root = JSONObject(resp.body?.string().orEmpty())
            val arr = root.optJSONArray("conversations")
            val items = (0 until (arr?.length() ?: 0)).mapNotNull { i ->
                val o = arr!!.optJSONObject(i) ?: return@mapNotNull null
                val id = o.optString("id")
                if (!isUuid(id) || o.optBoolean("unavailable")) return@mapNotNull null
                RemoteConversation(id, o.optString("title"), o.optString("source"), o.optString("model"), o.optLong("last_seq"))
            }
            val next = root.optString("next_cursor").takeIf { it.isNotEmpty() }
            return Page(items, next, root.optBoolean("has_more"))
        }
    }

    /**
     * One page of a conversation's messages after [afterSeq], in order. A deleted
     * conversation throws [ConversationGoneException].
     */
    fun messages(id: String, afterSeq: Long, limit: Int = 200): Page<RemoteMessage> {
        require(isUuid(id)) { "conversation id must be a lowercase UUID" }
        http.newCall(request("$base$PATH/$id/messages?after_seq=$afterSeq&limit=$limit").get().build()).execute().use { resp ->
            when (resp.code) {
                200 -> Unit
                410 -> throw ConversationGoneException()
                else -> throw ModelRigException("conversation messages failed (${resp.code})")
            }
            val root = JSONObject(resp.body?.string().orEmpty())
            val arr = root.optJSONArray("messages")
            val items = (0 until (arr?.length() ?: 0)).mapNotNull { i ->
                val o = arr!!.optJSONObject(i) ?: return@mapNotNull null
                val role = o.optString("role")
                if (role != "user" && role != "assistant") return@mapNotNull null
                val cid = o.optString("client_message_id")
                if (!isUuid(cid)) return@mapNotNull null
                RemoteMessage(o.optLong("seq"), role, o.optString("content"), o.optString("device_id"), cid)
            }
            return Page(items, root.optLong("next_after_seq", afterSeq).toString(), root.optBoolean("has_more"))
        }
    }

    private fun request(url: String): Request.Builder =
        Request.Builder().url(url).also { b -> token?.let { b.header("Authorization", "Bearer $it") } }

    companion object {
        const val PATH = "/api/v1/conversations"
        const val CONVERSATION_HEADER = "X-Kaliv-Conversation-ID"
        const val MESSAGE_HEADER = "X-Kaliv-Client-Message-ID"
        private const val MAX_TITLE = 200
        private const val REPLY_ID_LABEL = "kaliv-u1-s2/assistant-reply\u0000"
        private val UUID_RE = Regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

        private val LABEL_RE = Regex("^[A-Za-z0-9._:/+@-]{0,100}$")

        fun isUuid(s: String): Boolean = UUID_RE.matches(s)

        /**
         * A title the rig accepts (`validateTitle`): no control characters (a newline
         * becomes a space), at most 200 characters, whole code points only.
         */
        fun titleFor(text: String): String {
            val flat = text.map { if (Character.isISOControl(it)) ' ' else it }.joinToString("")
                .replace(Regex("\\s+"), " ").trim()
            var end = 0
            var count = 0
            while (end < flat.length && count < MAX_TITLE) {
                end += Character.charCount(flat.codePointAt(end))
                count++
            }
            return flat.substring(0, end)
        }

        /** A source or model label the rig accepts (`validateLabel`), or empty. */
        fun labelFor(v: String): String = if (LABEL_RE.matches(v)) v else ""

        /** A new client id for a user message. */
        fun newMessageId(): String = UUID.randomUUID().toString()

        /**
         * The reply's client id, derived from the user message's exactly as the rig
         * derives it (`conversationReplyClientID` in `conversation_turn.go`): SHA-256
         * of a fixed label and the user id, as a version-8 UUID. A reply the phone
         * writes (O5) and a reply the rig records can then never both exist.
         */
        fun replyMessageId(userMessageId: String): String {
            val b = MessageDigest.getInstance("SHA-256")
                .digest((REPLY_ID_LABEL + userMessageId).toByteArray(Charsets.UTF_8))
                .copyOf(16)
            b[6] = ((b[6].toInt() and 0x0f) or 0x80).toByte()
            b[8] = ((b[8].toInt() and 0x3f) or 0x80).toByte()
            val hex = b.joinToString("") { "%02x".format(it) }
            return "${hex.substring(0, 8)}-${hex.substring(8, 12)}-${hex.substring(12, 16)}-${hex.substring(16, 20)}-${hex.substring(20)}"
        }
    }
}

/** The two ids a recorded turn carries to the rig (U1-S2 headers). */
data class RecordedTurn(val conversationId: String, val clientMessageId: String) {
    init {
        require(ConversationClient.isUuid(conversationId) && ConversationClient.isUuid(clientMessageId)) {
            "ids must be lowercase UUIDs"
        }
    }
}

/** The conversation is deleted on the rig: its id may not be used again (410). */
class ConversationGoneException : RuntimeException("Samtalen er slettet på rig'en og kan ikke bruges igen.")

/**
 * The rig would not run a turn it was asked to record (U1-S2), and said why. The rig
 * decided: this is never answered by the cloud fallback
 * ([dk.ternedal.modelrig.logic.CloudFallbackPolicy]). The text is the app's own, chosen
 * by the reason code; nothing from the rig's body is shown.
 */
class ConversationTurnRefusedException(val reason: String) : RuntimeException(textFor(reason)) {
    companion object {
        const val ALREADY_RECORDED = "turn_already_recorded"
        const val IN_PROGRESS = "turn_in_progress"
        const val UNRECORDABLE = "unrecordable_turn"
        const val STORE_UNAVAILABLE = "conversation_store_unavailable"

        fun textFor(reason: String): String = when (reason) {
            ALREADY_RECORDED -> "Beskeden er allerede besvaret og gemt på rig'en. Åbn samtalen igen for at se svaret."
            IN_PROGRESS -> "Rig'en er allerede i gang med at besvare denne besked."
            UNRECORDABLE -> "Beskeden kunne ikke gemmes i samtalen på rig'en, så den blev ikke sendt."
            else -> "Samtalerne på rig'en er ikke tilgængelige lige nu, så beskeden blev ikke sendt."
        }

        /**
         * The refusal a recorded turn's error response carries, or null. Only the rig's
         * reason codes for a recorded turn are read; a body that is not one is not one.
         */
        fun fromResponse(status: Int, body: String?): ConversationTurnRefusedException? {
            val reason = body?.takeIf { it.length <= 4096 }
                ?.let { runCatching { org.json.JSONObject(it).opt("reason") as? String }.getOrNull() }
            return when {
                status == 409 && (reason == ALREADY_RECORDED || reason == IN_PROGRESS) -> ConversationTurnRefusedException(reason)
                status == 400 && reason == UNRECORDABLE -> ConversationTurnRefusedException(reason)
                // The store could not take the turn (switch off since the probe, store
                // not open, conversation unknown or unavailable): nothing was sent.
                status == 503 || status == 404 -> ConversationTurnRefusedException(STORE_UNAVAILABLE)
                else -> null
            }
        }
    }
}
