package dk.ternedal.modelrig.net

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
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
    // U1-S3c (P2.1 on #2629, rev. 2): the conversation authority is asked directly; a
    // redirect is an answer from somewhere else, never followed.
    private val http = OkHttpClient.Builder()
        .connectTimeout(3, TimeUnit.SECONDS)
        .readTimeout(10, TimeUnit.SECONDS)
        .followRedirects(false)
        .followSslRedirects(false)
        .build()
    private val jsonType = "application/json".toMediaType()

    /**
     * Whether the rig keeps conversations now. A rig with the switch off has no
     * routes (404); a rig whose store did not open answers 503. Never throws.
     */
    fun availability(register: ((okhttp3.Call) -> Unit)? = null): Availability {
        val call = http.newCall(request("$base$PATH?limit=1").get().build())
        register?.invoke(call)
        return try {
            availabilityOf(call)
        } catch (e: Exception) {
            // Stop during the probe ends the turn; it is not "the rig is off".
            if (call.isCanceled()) throw java.io.IOException("Canceled", e)
            Availability.UNREACHABLE
        }
    }

    private fun availabilityOf(call: okhttp3.Call): Availability =
        call.execute().use { resp ->
            when (resp.code) {
                200 -> Availability.AVAILABLE
                404 -> Availability.OFF
                401 -> Availability.UNAUTHORIZED
                503 -> Availability.UNAVAILABLE
                else -> Availability.UNAVAILABLE
            }
        }

    /**
     * Creates the conversation on the rig, or finds it (PUT is idempotent by id).
     * Throws [ConversationGoneException] for a deleted id, and [ModelRigException]
     * for anything else that is not 200/201.
     */
    fun ensure(id: String, title: String, source: String, model: String, register: ((okhttp3.Call) -> Unit)? = null) {
        require(isUuid(id)) { "conversation id must be a lowercase UUID" }
        val body = JSONObject().put("title", titleFor(title)).put("source", labelFor(source)).put("model", labelFor(model))
        val call = http.newCall(request("$base$PATH/$id").put(body.toString().toRequestBody(jsonType)).build())
        register?.invoke(call)
        call.execute().use { resp ->
            when (resp.code) {
                200, 201 -> Unit
                410 -> if (isAuthorityGone(resp)) throw ConversationGoneException()
                    else throw ModelRigException("conversation create failed (410)")
                else -> throw ModelRigException("conversation create failed (${resp.code})")
            }
        }
    }

    /**
     * Appends one message (O5: a turn the cloud answered). Idempotent by
     * [clientMessageId]: sending the same message again is a replay, not a copy.
     * True only when the rig stored it now (201). False for a replay (200): the same words were
     * there already, and who wrote them is not known here.
     */
    fun append(id: String, clientMessageId: String, role: String, content: String): Boolean {
        require(isUuid(id) && isUuid(clientMessageId)) { "ids must be lowercase UUIDs" }
        require(role == "user" || role == "assistant") { "role must be user or assistant" }
        val body = JSONObject().put("client_message_id", clientMessageId).put("role", role).put("content", content)
        return http.newCall(request("$base$PATH/$id/messages").post(body.toString().toRequestBody(jsonType)).build()).execute().use { resp ->
            when (resp.code) {
                201 -> true
                200 -> false
                410 -> if (isAuthorityGone(resp)) throw ConversationGoneException()
                    else throw ModelRigException("conversation append failed (410)")
                else -> throw ModelRigException("conversation append failed (${resp.code})")
            }
        }
    }

    /**
     * U1-S3c (P2.1 on #2629, rev. 2): asks the conversation authority itself whether [id] is
     * deleted, by its own read of the conversation (`GET /api/v1/conversations/{id}`, served
     * by the rig's backend and never forwarded to the worker or the model), with no redirect
     * followed. True only for its 410 with its exact body. Any other answer, or no answer, is
     * false: a 410 seen elsewhere (a turn, a writeback) marks a conversation only when this
     * confirms it. Never throws.
     */
    fun confirmGone(id: String): Boolean {
        if (!isUuid(id)) return false
        return runCatching {
            http.newCall(request("$base$PATH/$id").get().build()).execute().use { resp -> isAuthorityGone(resp) }
        }.getOrDefault(false)
    }

    enum class Deletion { DELETED, NOT_THERE, FAILED }

    /**
     * Deletes [id] on the rig, for every device. Asking again is harmless. Only the authority's
     * own answers count: 200 with `deleted: true`, or its own 404 for an id it never had. Anything
     * else (off, no grant, unreachable, another system's answer) is a failure to try again later.
     * Never throws.
     */
    fun delete(id: String): Deletion {
        if (!isUuid(id)) return Deletion.FAILED
        return runCatching {
            http.newCall(request("$base$PATH/$id").delete().build()).execute().use { resp ->
                val body = resp.takeIf { it.priorResponse == null && (it.code == 200 || it.code == 404) }
                    ?.let { runCatching { JSONObject(it.peekBody(4096).string()) }.getOrNull() }
                when {
                    body == null -> Deletion.FAILED
                    resp.code == 200 && body.opt("deleted") == true -> Deletion.DELETED
                    resp.code == 404 && body.opt("error") == AUTHORITY_UNKNOWN_ERROR -> Deletion.NOT_THERE
                    else -> Deletion.FAILED
                }
            }
        }.getOrDefault(Deletion.FAILED)
    }

    /** A conversation as the rig lists it (U1-S3b). */
    data class RemoteConversation(val id: String, val title: String, val source: String, val model: String, val lastSeq: Long)

    /** A message as the rig keeps it (U1-S3b). */
    data class RemoteMessage(
        val seq: Long,
        val role: String,
        val content: String,
        val deviceId: String,
        val clientMessageId: String,
        val mediaJobs: List<MediaJobRef> = emptyList(),
    )

    /**
     * [listedIds]: every id the rig listed on this page, unavailable ones included (U1-S3c).
     * [wellFormed] (U1-S3e rev. 6, P2.4f on #2643): a message page was exactly as the rig
     * writes it. Only a well-formed page can end a read as complete; the items are the same
     * either way, so the sync takes what it took before.
     * [ordered] (rev. 7, P2.4g): the page's rows run on from the asked position with no gap
     * (the rig's seq is contiguous from 1) and its `next_after_seq`, if given, agrees. Only an
     * ordered page may move the stored read position; [wellFormed] implies [ordered].
     * [trustedThrough] (rev. 8, P2.4h): the seq through which every row was processed in full,
     * from the asked position; the stored read position never moves past it.
     */
    data class Page<T>(
        val items: List<T>,
        val next: String?,
        val hasMore: Boolean,
        val listedIds: List<String> = emptyList(),
        val wellFormed: Boolean = true,
        val ordered: Boolean = true,
        val trustedThrough: Long? = null,
    )

    /** One page of the rig's conversations, newest first. */
    fun list(cursor: String? = null, limit: Int = 100): Page<RemoteConversation> {
        val q = "?limit=$limit" + (cursor?.let { "&cursor=" + java.net.URLEncoder.encode(it, "UTF-8") } ?: "")
        http.newCall(request("$base$PATH$q").get().build()).execute().use { resp ->
            if (resp.code != 200) throw ModelRigException("conversation list failed (${resp.code})")
            // U1-S3c (P2.5 on #2629): a page is read strictly, because a list walked to its
            // end decides which conversations are asked for: an object with a "conversations"
            // array of objects with a lowercase-UUID "id", a boolean "has_more", and a non-empty
            // string "next_cursor" when there is more. Anything else is not a page.
            val root = runCatching { JSONObject(resp.body?.string().orEmpty()) }.getOrNull()
                ?: throw ModelRigException("conversation list is not a JSON object")
            val arr = root.opt("conversations") as? org.json.JSONArray
                ?: throw ModelRigException("conversation list has no conversations array")
            val hasMore = root.opt("has_more") as? Boolean
                ?: throw ModelRigException("conversation list has no has_more")
            val next = when (val c = root.opt("next_cursor")) {
                is String -> c.takeIf { it.isNotEmpty() }
                null, JSONObject.NULL -> null
                else -> throw ModelRigException("conversation list next_cursor is not a string")
            }
            if (hasMore && next == null) throw ModelRigException("conversation list says has_more without a cursor")
            // U1-S3c (P2.5 on #2629, rev. 3): a last page has no cursor -- the rig sends "" (or
            // nothing, or null); a non-empty cursor on it contradicts itself and is not a page.
            if (!hasMore && next != null) {
                throw ModelRigException("conversation list says it ended but gives a cursor")
            }
            val listed = ArrayList<String>(arr.length())
            val items = ArrayList<RemoteConversation>(arr.length())
            for (i in 0 until arr.length()) {
                val o = arr.opt(i) as? JSONObject ?: throw ModelRigException("conversation list item is not an object")
                val id = o.opt("id") as? String
                if (id == null || !isUuid(id)) throw ModelRigException("conversation list item has no valid id")
                // U1-S3c (P2.5 on #2629, rev. 4): one item per conversation on a page.
                if (id in listed) throw ModelRigException("conversation list page names a conversation twice")
                listed.add(id)
                val unavailable = when (val u = o.opt("unavailable")) {
                    null, JSONObject.NULL -> false
                    is Boolean -> u
                    else -> throw ModelRigException("conversation list item unavailable is not a boolean")
                }
                if (unavailable) continue
                // The fields a sync acts on, of their own types (P2.5 rev. 3).
                fun text(key: String): String = when (val v = o.opt(key)) {
                    null, JSONObject.NULL -> ""
                    is String -> v
                    else -> throw ModelRigException("conversation list item field is not a string")
                }
                val lastSeq = when (val v = o.opt("last_seq")) {
                    is Int -> v.toLong()
                    is Long -> v
                    else -> throw ModelRigException("conversation list item has no integer last_seq")
                }
                if (lastSeq < 0) throw ModelRigException("conversation list item has a negative last_seq")
                items.add(RemoteConversation(id, text("title"), text("source"), text("model"), lastSeq))
            }
            return Page(items, next, hasMore, listed)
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
                410 -> if (isAuthorityGone(resp)) throw ConversationGoneException()
                    else throw ModelRigException("conversation messages failed (410)")
                else -> throw ModelRigException("conversation messages failed (${resp.code})")
            }
            val root = JSONObject(resp.body?.string().orEmpty())
            val arr = root.optJSONArray("messages")
            // P2.4f: as the rig writes a page (handleConversationMessages): a `messages` array,
            // a boolean `has_more`, and rows with an integer `seq` rising past [afterSeq], a
            // UUID client id, a user or assistant role, string content, and `media_jobs` an
            // array or absent/null (older entries). Anything else is noted, not refused.
            var wellFormed = root.opt("messages") is JSONArray && root.opt("has_more") is Boolean
            // Rev. 8 (P2.4h): one invariant for the read position. It advances only through the
            // unbroken run of rows, from afterSeq + 1, that this phone processed in full: each row
            // an object with the next seq, string content, a valid role and client id, and every
            // media job readable. The first row that is not stops the run; rows after it are
            // still given (deduplicated by client id) but never move the position past it.
            var trustedThrough = afterSeq
            var runIntact = true
            var lastSeq = afterSeq
            val items = (0 until (arr?.length() ?: 0)).mapNotNull { i ->
                val o = arr!!.optJSONObject(i)
                if (o == null) { wellFormed = false; runIntact = false; return@mapNotNull null }
                val seq = when (val raw = o.opt("seq")) { is Int -> raw.toLong(); is Long -> raw; else -> null }
                var rowOk = seq != null && seq == lastSeq + 1
                if (seq != null) lastSeq = maxOf(lastSeq, seq)
                if (o.opt("content") !is String) rowOk = false
                val rawJobs = o.opt("media_jobs")
                if (rawJobs != null && rawJobs != JSONObject.NULL && rawJobs !is JSONArray) rowOk = false
                val role = o.optString("role")
                val cid = o.optString("client_message_id")
                // The rig keeps media-only messages too (a picture or a clip without words):
                // they are taken, with their job references, so no valid row is skipped.
                val jobsArr = rawJobs as? JSONArray
                val jobs = (0 until (jobsArr?.length() ?: 0)).mapNotNull { j ->
                    val jo = jobsArr!!.optJSONObject(j) ?: run { rowOk = false; return@mapNotNull null }
                    // N6: string fields as strings, not coerced.
                    val kind = (jo.opt("kind") as? String)?.let { MediaJobRef.Kind.parse(it) } ?: run { rowOk = false; return@mapNotNull null }
                    val jobId = (jo.opt("job_id") as? String)?.takeIf { it.isNotBlank() } ?: run { rowOk = false; return@mapNotNull null }
                    MediaJobRef(jobId, kind)
                }
                val usable = (role == "user" || role == "assistant") && isUuid(cid)
                if (!usable) rowOk = false
                if (!rowOk) { wellFormed = false; runIntact = false }
                if (runIntact) trustedThrough = seq!!
                if (!usable) return@mapNotNull null
                RemoteMessage(o.optLong("seq"), role, o.optString("content"), o.optString("device_id"), cid, jobs)
            }
            // Rev. 7 (P2.4g): next_after_seq is the last row's seq, or afterSeq on an empty page.
            // Absent, it cannot confirm the page (not well-formed) but does not contradict it;
            // present and different, the page is inconsistent and nothing on it is trusted.
            val next = when (val raw = root.opt("next_after_seq")) { is Int -> raw.toLong(); is Long -> raw; else -> null }
            if (next == null) wellFormed = false
            if (root.has("next_after_seq") && next != lastSeq) {
                wellFormed = false
                runIntact = false
                trustedThrough = afterSeq
            }
            return Page(
                items, root.optLong("next_after_seq", afterSeq).toString(), root.optBoolean("has_more"),
                wellFormed = wellFormed, ordered = runIntact, trustedThrough = trustedThrough,
            )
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

        /** The exact body the rig's conversation authority answers a deleted conversation with. */
        const val AUTHORITY_GONE_ERROR = "conversation deleted"

        /** What it answers for an id it never had; a rig without the routes answers no JSON. */
        const val AUTHORITY_UNKNOWN_ERROR = "unknown conversation"

        /**
         * U1-S3c (P2.1 on #2629): whether a 410 is the rig's conversation authority saying the
         * conversation is deleted, and not some other system's 410: the 410 was the first answer
         * (no redirect was followed to get it), and its
         * body is exactly `{"error":"conversation deleted"}`. Only then may the phone mark it.
         */
        fun isAuthorityGone(resp: okhttp3.Response, body: String? = null): Boolean {
            if (resp.code != 410 || resp.priorResponse != null) return false
            val text = body ?: runCatching {
                val peeked = resp.peekBody(257).bytes()
                if (peeked.size > 256) null else String(peeked, Charsets.UTF_8)
            }.getOrNull() ?: return false
            val o = runCatching { org.json.JSONObject(text.trim()) }.getOrNull() ?: return false
            if (o.length() != 1 || !o.has("error")) return false
            val e = o.opt("error")
            return e is String && e == AUTHORITY_GONE_ERROR
        }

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
/**
 * The conversation is deleted on the rig. [fromRig]: the rig's conversation authority said
 * so itself ([ConversationClient.isAuthorityGone]); only then may the phone mark it (U1-S3c).
 * false: the phone refused locally because it is already marked (nothing was sent).
 */
class ConversationGoneException(val fromRig: Boolean = true) : RuntimeException(TEXT) {
    companion object {
        const val TEXT = "Samtalen er slettet på rig'en og kan ikke bruges igen."
    }
}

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
        const val CONFLICT = "conversation_conflict"
        const val LIMIT = "conversation_limit"
        const val INVALID = "conversation_invalid"
        const val REFUSED = "conversation_refused"
        /** The rig does not have the chosen model, or could not check it (403 before the model, #2545). */
        const val MODEL_MISSING = RigRefusal.MODEL_NOT_INSTALLED
        const val MODEL_UNCHECKED = RigRefusal.MODEL_UNVERIFIED
        const val UNCERTAIN = "conversation_uncertain"
        const val OTHER_RIG = "conversation_other_rig"
        /** U1-S3d: the rig answered a recorded document turn without recording it (a rig without #2628). */
        const val NOT_RECORDED = "turn_not_recorded"
        /** U1-S3f: a confirmation of this turn is under way (409, on the turn and on a card). */
        const val CONFIRMING = "confirmation_in_progress"
        /** U1-S3f: the card is not this turn's on this device, or no longer held (409). */
        const val CARD_NOT_BOUND = "confirmation_not_bound"
        /** U1-S3f: the card belongs to a recorded turn and was sent without its headers (409). */
        const val CARD_BOUND_TO_TURN = "confirmation_bound_to_turn"
        /** U1-S3f: the rig cannot decide the card right now (503: capacity or unverifiable). */
        const val CARD_UNAVAILABLE = "confirmation_unavailable"
        /** The response header a rig that records the turn sets before it runs it (#2628). */
        const val USER_SEQ_HEADER = "X-Kaliv-Conversation-User-Seq"

        /** The app's own sentence for a reason. Anything unknown gets the generic one. */
        fun textFor(reason: String): String = when (reason) {
            ALREADY_RECORDED -> "Beskeden er allerede besvaret og gemt på rig'en. Åbn samtalen igen for at se svaret."
            IN_PROGRESS -> "Rig'en er allerede i gang med at besvare denne besked."
            UNRECORDABLE, INVALID -> "Beskeden kunne ikke gemmes i samtalen på rig'en, så den blev ikke sendt."
            CONFLICT -> "Rig'en har allerede en anden besked under samme id, så denne blev ikke sendt."
            LIMIT -> "Samtalen på rig'en er fuld, så beskeden blev ikke sendt."
            UNCERTAIN -> "Rig'en nåede ikke at svare på beskeden. Den kan stadig være i gang – prøv igen om lidt."
            NOT_RECORDED -> "Rig'en gemmer ikke denne slags svar i samtalen endnu (den skal opdateres), så svaret blev ikke vist."
            OTHER_RIG -> "Samtalen hører til en anden rig. Skift tilbage til den, eller start en ny samtale."
            CONFIRMING -> "En bekræftelse af denne tur er i gang på rig'en. Vent på den, eller lad kortet udløbe."
            CARD_NOT_BOUND -> "Kortet hører ikke længere til denne tur på rig'en (udløbet eller brugt). Intet blev sendt."
            CARD_BOUND_TO_TURN -> "Kortet hører til en tur, rig'en gemmer, og blev ikke sendt."
            CARD_UNAVAILABLE -> "Rig'en kan ikke afgøre kortet lige nu. Intet blev sendt – prøv igen om lidt."
            STORE_UNAVAILABLE -> "Samtalerne på rig'en er ikke tilgængelige lige nu, så beskeden blev ikke sendt."
            MODEL_MISSING -> "Den valgte model findes ikke på rig'en, så beskeden blev ikke sendt. Vælg en anden model."
            MODEL_UNCHECKED -> "Rig'en kunne ikke kontrollere modellen, så beskeden blev ikke sendt. Tjek, at Ollama kører på rig'en."
            else -> "Rig'en tog ikke imod beskeden, så den blev ikke sendt."
        }

        /**
         * How the rig answered a recorded turn it did not complete (U1-S2). Every status is
         * typed: there is no machine-readable signal that a 5xx left the turn unanswered and
         * unrecorded (it can be a failed journal write before the model, or a proxy), so any
         * other 5xx is UNCERTAIN, never a reason for the cloud (P2.4a). Only the rig's reason
         * codes are read; nothing from its body is ever shown.
         */
        fun fromResponse(status: Int, body: String?): ConversationTurnRefusedException {
            val reason = body?.takeIf { it.length <= 4096 }
                ?.let { runCatching { org.json.JSONObject(it).opt("reason") as? String }.getOrNull() }
            val code = when (status) {
                409 -> if (reason == ALREADY_RECORDED || reason == IN_PROGRESS || reason == CONFIRMING) reason else CONFLICT
                400 -> if (reason == UNRECORDABLE) UNRECORDABLE else INVALID
                403 -> if (reason == MODEL_MISSING || reason == MODEL_UNCHECKED) reason else REFUSED
                413 -> INVALID
                404, 503 -> STORE_UNAVAILABLE
                507 -> LIMIT
                in 500..599 -> UNCERTAIN
                else -> REFUSED
            }
            return ConversationTurnRefusedException(code)
        }

        /**
         * U1-S3f: the rig's own refusal of a recorded card's confirmation, before the worker
         * (#2628 section 14), or null for an answer the worker gave (410 expired, 409 no
         * longer active): those keep their status for [dk.ternedal.modelrig.logic.ToolConfirmationPolicy].
         * Only the rig's reason codes are read.
         */
        fun ofConfirm(status: Int, body: String?): ConversationTurnRefusedException? {
            val reason = body?.takeIf { it.length <= 4096 }
                ?.let { runCatching { org.json.JSONObject(it).opt("reason") as? String }.getOrNull() }
            val code = when {
                status == 409 && reason in setOf(CARD_NOT_BOUND, ALREADY_RECORDED, IN_PROGRESS, CONFIRMING, CARD_BOUND_TO_TURN) -> reason
                status == 503 && (reason == "confirmation_capacity" || reason == "confirmation_unverifiable") -> CARD_UNAVAILABLE
                status == 503 && reason == null -> STORE_UNAVAILABLE
                status == 400 && reason == UNRECORDABLE -> UNRECORDABLE
                else -> null
            }
            return code?.let { ConversationTurnRefusedException(it) }
        }
    }
}
