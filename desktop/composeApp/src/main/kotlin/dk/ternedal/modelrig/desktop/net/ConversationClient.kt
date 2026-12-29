package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import java.net.URI
import java.net.URLEncoder
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.security.MessageDigest
import java.time.Duration
import java.util.UUID

/**
 * Unified U1-S4: the desktop's side of the rig's conversation authority
 * (`docs/system/UNIFIED_U1_CONVERSATION_AUTHORITY.md`, sections 4, 8, 11). The same
 * contract as Android's `ConversationClient` (U1-S3), on the desktop's own HTTP client.
 *
 * O6 (Anders 16/12): used only while the rig answers this API. O5: a turn the cloud
 * answered is written to the rig afterwards; nothing here talks to the cloud (#2248).
 */
class ConversationClient(baseUrl: String, private val token: String?) {

    enum class Availability { AVAILABLE, OFF, UNAVAILABLE, UNAUTHORIZED, UNREACHABLE }

    data class RemoteConversation(val id: String, val title: String, val source: String, val model: String, val lastSeq: Long)
    data class RemoteMessage(
        val seq: Long, val role: String, val content: String, val deviceId: String, val clientMessageId: String,
        // The picture/clip jobs the rig holds for this message (#2419), job ids only.
        val mediaJobs: List<DesktopMediaJobRef> = emptyList(),
    )
    /**
     * [listedIds]: every conversation the page names, an unavailable one included (U1-S3c-2):
     * a conversation the rig still lists is not deleted there.
     */
    data class Page<T>(val items: List<T>, val next: String?, val hasMore: Boolean, val listedIds: List<String> = emptyList())

    private val base = baseUrl.trimEnd('/')
    // U1-S3c-2: no redirect is followed, so a 410 is the first answer of this rig (as Android).
    private val http: HttpClient = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3))
        .followRedirects(HttpClient.Redirect.NEVER).build()
    private val timeout = Duration.ofSeconds(10)
    private val json = Json { ignoreUnknownKeys = true }

    private fun request(path: String): HttpRequest.Builder {
        val b = HttpRequest.newBuilder().uri(URI.create(base + path)).timeout(timeout)
        token?.let { b.header("Authorization", "Bearer $it") }
        return b
    }

    private fun send(req: HttpRequest): HttpResponse<String> = try {
        http.send(req, HttpResponse.BodyHandlers.ofString())
    } catch (_: InterruptedException) {
        Thread.currentThread().interrupt()
        throw OllamaException("conversation request failed (transport)")
    } catch (_: Exception) {
        throw OllamaException("conversation request failed (transport)")
    }

    /** Whether the rig keeps conversations now. Never throws. */
    fun availability(): Availability = try {
        when (send(request("$PATH?limit=1").GET().build()).statusCode()) {
            200 -> Availability.AVAILABLE
            404 -> Availability.OFF
            401 -> Availability.UNAUTHORIZED
            else -> Availability.UNAVAILABLE
        }
    } catch (_: Exception) {
        Availability.UNREACHABLE
    }

    /** Creates the conversation on the rig, or finds it (PUT is idempotent by id). */
    fun ensure(id: String, title: String, source: String, model: String) {
        require(isUuid(id)) { "conversation id must be a lowercase UUID" }
        val body = buildJsonObject {
            put("title", titleFor(title)); put("source", labelFor(source)); put("model", labelFor(model))
        }.toString()
        val resp = send(request("$PATH/$id").header("Content-Type", "application/json")
            .PUT(HttpRequest.BodyPublishers.ofString(body)).build())
        when (resp.statusCode()) {
            200, 201 -> Unit
            410 -> if (isAuthorityGone(resp)) throw ConversationGoneException()
                else throw OllamaException("conversation create failed (410)")
            else -> throw OllamaException("conversation create failed (${resp.statusCode()})")
        }
    }

    /**
     * Whether the rig would take a turn in this conversation, without creating it
     * (#2613 review 6388492104): true when it exists, false when it is new to the rig.
     * A conversation deleted on the rig is [ConversationGoneException]; any other answer,
     * or none, is the store unavailable. Read-only.
     */
    fun existsForTurn(id: String): Boolean {
        require(isUuid(id)) { "conversation id must be a lowercase UUID" }
        val resp = try {
            send(request("$PATH/$id").GET().build())
        } catch (_: Exception) {
            throw ConversationTurnRefusedException(ConversationTurnRefusedException.STORE_UNAVAILABLE)
        }
        return when (resp.statusCode()) {
            200 -> true
            404 -> false
            410 -> if (isAuthorityGone(resp)) throw ConversationGoneException()
                else throw ConversationTurnRefusedException(ConversationTurnRefusedException.STORE_UNAVAILABLE)
            else -> throw ConversationTurnRefusedException(ConversationTurnRefusedException.STORE_UNAVAILABLE)
        }
    }

    /**
     * U1-S3c-2: whether the rig's conversation authority itself says this conversation is
     * deleted -- its own read of it answered with [isAuthorityGone]. Anything else (404, an
     * error, no answer, another 410) is false. Never throws. Only then may the desktop mark it.
     */
    fun confirmGone(id: String): Boolean {
        if (!isUuid(id)) return false
        return try {
            isAuthorityGone(send(request("$PATH/$id").GET().build()))
        } catch (_: Exception) {
            false
        }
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
        return try {
            val resp = send(request("$PATH/$id").DELETE().build())
            val body = parse(resp.body())
            when {
                resp.statusCode() == 200 && (body["deleted"] as? JsonPrimitive)?.let { !it.isString && it.booleanOrNull == true } == true -> Deletion.DELETED
                resp.statusCode() == 404 && body.str("error") == AUTHORITY_UNKNOWN_ERROR -> Deletion.NOT_THERE
                else -> Deletion.FAILED
            }
        } catch (_: Exception) {
            Deletion.FAILED
        }
    }

    /** Appends one message (O5). Idempotent by [clientMessageId]. */
    fun append(id: String, clientMessageId: String, role: String, content: String) {
        require(isUuid(id) && isUuid(clientMessageId)) { "ids must be lowercase UUIDs" }
        require(role == "user" || role == "assistant") { "role must be user or assistant" }
        val body = buildJsonObject {
            put("client_message_id", clientMessageId); put("role", role); put("content", content)
        }.toString()
        val resp = send(request("$PATH/$id/messages").header("Content-Type", "application/json")
            .POST(HttpRequest.BodyPublishers.ofString(body)).build())
        when (resp.statusCode()) {
            200, 201 -> Unit
            410 -> if (isAuthorityGone(resp)) throw ConversationGoneException()
                else throw OllamaException("conversation append failed (410)")
            else -> throw OllamaException("conversation append failed (${resp.statusCode()})")
        }
    }

    /**
     * One page of the rig's conversations, newest first. U1-S3c-2: read strictly, because a
     * list walked to its end decides which conversations are asked for (as Android after
     * #2629): an object with a "conversations" array of objects, each with a lowercase-UUID
     * "id" named once on the page, a boolean "has_more", and a string "next_cursor" that is
     * non-empty exactly when there is more (the rig always sends it, "" on the last page). An
     * available item has an integer "last_seq" >= 0; "unavailable" is a boolean and the text
     * fields are strings -- each may be absent, never null or another type (review on
     * U1-S3c-2, P2.1). Anything else is not a page.
     */
    fun list(cursor: String? = null, limit: Int = 100): Page<RemoteConversation> {
        val q = "?limit=$limit" + (cursor?.let { "&cursor=" + URLEncoder.encode(it, "UTF-8") } ?: "")
        val resp = send(request(PATH + q).GET().build())
        if (resp.statusCode() != 200) throw OllamaException("conversation list failed (${resp.statusCode()})")
        fun bad(why: String): Nothing = throw OllamaException("conversation list $why")
        val root = runCatching { json.parseToJsonElement(resp.body()) }.getOrNull() as? JsonObject ?: bad("is not a JSON object")
        val arr = root["conversations"] as? JsonArray ?: bad("has no conversations array")
        val hasMore = (root["has_more"] as? JsonPrimitive)?.takeIf { !it.isString }?.booleanOrNull ?: bad("has no has_more")
        val next = when (val c = root["next_cursor"]) {
            is JsonPrimitive -> if (c.isString && c !is JsonNull) c.content.takeIf { it.isNotEmpty() } else bad("next_cursor is not a string")
            else -> bad("has no next_cursor string")
        }
        if (hasMore && next == null) bad("says has_more without a cursor")
        if (!hasMore && next != null) bad("says it ended but gives a cursor")
        val listed = ArrayList<String>(arr.size)
        val items = ArrayList<RemoteConversation>(arr.size)
        for (el in arr) {
            val o = el as? JsonObject ?: bad("item is not an object")
            val id = (o["id"] as? JsonPrimitive)?.takeIf { it.isString }?.content
            if (id == null || !isUuid(id)) bad("item has no valid id")
            if (id in listed) bad("page names a conversation twice")
            listed.add(id)
            val unavailable = when (val u = o["unavailable"]) {
                null -> false
                is JsonPrimitive -> if (u.isString || u is JsonNull) bad("item unavailable is not a boolean")
                    else u.booleanOrNull ?: bad("item unavailable is not a boolean")
                else -> bad("item unavailable is not a boolean")
            }
            // Every item is read whole, an unavailable one too (rev. 2, review P2.1a): its fields
            // are checked before it is set aside.
            fun text(key: String): String = when (val v = o[key]) {
                null -> ""
                is JsonPrimitive -> if (v.isString && v !is JsonNull) v.content else bad("item field is not a string")
                else -> bad("item field is not a string")
            }
            val title = text("title")
            val source = text("source")
            val model = text("model")
            val lastSeq = when (val v = o["last_seq"]) {
                null -> if (unavailable) 0L else bad("item has no integer last_seq")
                else -> (v as? JsonPrimitive)?.takeIf { !it.isString && it !is JsonNull }?.longOrNull ?: bad("item has no integer last_seq")
            }
            if (lastSeq < 0) bad("item has a negative last_seq")
            if (unavailable) continue
            items.add(RemoteConversation(id, title, source, model, lastSeq))
        }
        return Page(items, next, hasMore, listed)
    }

    /** One page of a conversation's messages after [afterSeq], in order. */
    fun messages(id: String, afterSeq: Long, limit: Int = 200): Page<RemoteMessage> {
        require(isUuid(id)) { "conversation id must be a lowercase UUID" }
        val resp = send(request("$PATH/$id/messages?after_seq=$afterSeq&limit=$limit").GET().build())
        when (resp.statusCode()) {
            200 -> Unit
            410 -> if (isAuthorityGone(resp)) throw ConversationGoneException()
                else throw OllamaException("conversation messages failed (410)")
            else -> throw OllamaException("conversation messages failed (${resp.statusCode()})")
        }
        val root = parse(resp.body())
        val items = (root["messages"] as? JsonArray).orEmpty().mapNotNull { el ->
            val o = el as? JsonObject ?: return@mapNotNull null
            val role = o.str("role")
            val cid = o.str("client_message_id")
            if ((role != "user" && role != "assistant") || !isUuid(cid)) return@mapNotNull null
            val media = (o["media_jobs"] as? JsonArray).orEmpty().mapNotNull { j ->
                val jo = j as? JsonObject ?: return@mapNotNull null
                val jobId = jo.str("job_id")
                val kind = when (jo.str("kind")) {
                    "image" -> DesktopMediaKind.IMAGE
                    "video" -> DesktopMediaKind.VIDEO
                    else -> return@mapNotNull null
                }
                DesktopMediaJobRef(jobId, kind).takeIf { DesktopMediaContract.isJobId(jobId) }
            }
            RemoteMessage(o.long("seq"), role, o.str("content"), o.str("device_id"), cid, media)
        }
        return Page(items, null, root.bool("has_more"))
    }

    private fun parse(body: String): JsonObject =
        runCatching { json.parseToJsonElement(body) as? JsonObject }.getOrNull()
            ?: throw OllamaException("conversation response could not be read")

    private fun JsonObject.str(k: String) = (this[k] as? JsonPrimitive)?.contentOrNull.orEmpty()
    private fun JsonObject.long(k: String) = (this[k] as? JsonPrimitive)?.longOrNull ?: 0L
    private fun JsonObject.bool(k: String) = (this[k] as? JsonPrimitive)?.booleanOrNull ?: false
    private fun o(root: JsonObject, k: String) = root.str(k)

    companion object {
        const val PATH = "/api/v1/conversations"
        /** The error body of the rig's conversation authority for a deleted conversation. */
        const val AUTHORITY_GONE_ERROR = "conversation deleted"

        /** What it answers for an id it never had; a rig without the routes answers no JSON. */
        const val AUTHORITY_UNKNOWN_ERROR = "unknown conversation"

        /**
         * U1-S3c-2: whether a 410 is the rig's conversation authority saying the conversation
         * is deleted, and not some other system's 410: it was the first answer (no redirect
         * was followed to get it) and its body is exactly `{"error":"conversation deleted"}`.
         */
        fun isAuthorityGone(status: Int, body: String?, redirected: Boolean): Boolean {
            if (status != 410 || redirected || body == null || body.length > 256) return false
            val o = runCatching { Json.parseToJsonElement(body.trim()) }.getOrNull() as? JsonObject ?: return false
            if (o.size != 1) return false
            val e = o["error"] as? JsonPrimitive ?: return false
            return e.isString && e.content == AUTHORITY_GONE_ERROR
        }

        fun isAuthorityGone(resp: HttpResponse<String>): Boolean =
            isAuthorityGone(resp.statusCode(), resp.body(), resp.previousResponse().isPresent)

        const val CONVERSATION_HEADER = "X-Kaliv-Conversation-ID"
        const val MESSAGE_HEADER = "X-Kaliv-Client-Message-ID"
        private const val MAX_TITLE = 200
        private const val REPLY_ID_LABEL = "kaliv-u1-s2/assistant-reply\u0000"
        private val UUID_RE = Regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
        private val LABEL_RE = Regex("^[A-Za-z0-9._:/+@-]{0,100}$")

        fun isUuid(s: String): Boolean = UUID_RE.matches(s)

        fun newMessageId(): String = UUID.randomUUID().toString()

        /** As the rig derives it (`conversationReplyClientID`, conversation_turn.go). */
        fun replyMessageId(userMessageId: String): String {
            val b = MessageDigest.getInstance("SHA-256")
                .digest((REPLY_ID_LABEL + userMessageId).toByteArray(Charsets.UTF_8))
                .copyOf(16)
            b[6] = ((b[6].toInt() and 0x0f) or 0x80).toByte()
            b[8] = ((b[8].toInt() and 0x3f) or 0x80).toByte()
            val hex = b.joinToString("") { "%02x".format(it) }
            return "${hex.substring(0, 8)}-${hex.substring(8, 12)}-${hex.substring(12, 16)}-${hex.substring(16, 20)}-${hex.substring(20)}"
        }

        /** A title the rig accepts: no control characters, at most 200 characters. */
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

        fun labelFor(v: String): String = if (LABEL_RE.matches(v)) v else ""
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

/**
 * The conversation is deleted on the rig: its id may not be used again (410). [fromRig]: the
 * rig's conversation authority said so itself ([ConversationClient.isAuthorityGone]); only then
 * may the desktop mark it (U1-S3c-2). false: refused here, because it is already marked
 * (nothing was sent).
 */
class ConversationGoneException(val fromRig: Boolean = true) : RuntimeException(TEXT) {
    companion object {
        const val TEXT = "Samtalen er slettet på rig'en og kan ikke bruges igen."
    }
}

/**
 * The rig would not run a turn it was asked to record (U1-S2). The rig decided: never
 * answered by the cloud fallback ([ChatRouter]). The text is the app's own.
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
        /** U1-S3f-2: a confirmation of this turn is under way (409, on the turn and on a card). */
        const val CONFIRMING = "confirmation_in_progress"
        /** U1-S3f-2: the card is not this turn's on this device, or no longer held (409). */
        const val CARD_NOT_BOUND = "confirmation_not_bound"
        /** U1-S3f-2: the card belongs to a recorded turn and was sent without its headers (409). */
        const val CARD_BOUND_TO_TURN = "confirmation_bound_to_turn"
        /** U1-S3f-2: the rig cannot decide the card right now (503: capacity or unverifiable). */
        const val CARD_UNAVAILABLE = "confirmation_unavailable"
        /** The response header a rig that records the turn sets before it runs it (#2628). */
        const val USER_SEQ_HEADER = "X-Kaliv-Conversation-User-Seq"
        private val json = Json { ignoreUnknownKeys = true }

        /** The app's own sentence for a reason. Anything unknown gets the generic one. */
        fun textFor(reason: String): String = when (reason) {
            ALREADY_RECORDED -> "Beskeden er allerede besvaret og gemt på rig'en. Åbn samtalen igen for at se svaret."
            IN_PROGRESS -> "Rig'en er allerede i gang med at besvare denne besked."
            UNRECORDABLE, INVALID -> "Beskeden kunne ikke gemmes i samtalen på rig'en, så den blev ikke sendt."
            CONFLICT -> "Rig'en har allerede en anden besked under samme id, så denne blev ikke sendt."
            LIMIT -> "Samtalen på rig'en er fuld, så beskeden blev ikke sendt."
            UNCERTAIN -> "Rig'en nåede ikke at svare på beskeden. Den kan stadig være i gang – prøv igen om lidt."
            OTHER_RIG -> "Samtalen hører til en anden rig. Skift tilbage til den, eller start en ny samtale."
            NOT_RECORDED -> "Rig'en gemmer ikke denne slags svar i samtalen endnu (den skal opdateres), så svaret blev ikke vist."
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
         * typed (as Android, #2610 P2.4a): no 5xx is evidence that the turn was left
         * unanswered and unrecorded, so a 5xx is UNCERTAIN, never a reason for the cloud.
         * Only the rig's reason codes are read; nothing from its body is ever shown.
         */
        fun fromResponse(status: Int, body: String?): ConversationTurnRefusedException {
            val reason = body?.takeIf { it.length <= 4096 }?.let {
                runCatching { ((json.parseToJsonElement(it) as? JsonObject)?.get("reason") as? JsonPrimitive)?.contentOrNull }.getOrNull()
            }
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
         * U1-S3f-2 (as Android, #2649): the rig's own refusal of a recorded card's confirmation,
         * before the worker (#2628 section 14), or null for an answer the worker gave (410
         * expired, 409 no longer active), which keeps its status. Only reason codes are read.
         */
        fun ofConfirm(status: Int, body: String?): ConversationTurnRefusedException? {
            val reason = body?.takeIf { it.length <= 4096 }?.let {
                runCatching { ((json.parseToJsonElement(it) as? JsonObject)?.get("reason") as? JsonPrimitive)?.contentOrNull }.getOrNull()
            }
            val code = when {
                status == 409 && reason in setOf(CARD_NOT_BOUND, ALREADY_RECORDED, IN_PROGRESS, CONFIRMING, CARD_BOUND_TO_TURN) -> reason
                status == 503 && (reason == "confirmation_capacity" || reason == "confirmation_unverifiable") -> CARD_UNAVAILABLE
                status == 400 && reason == UNRECORDABLE -> UNRECORDABLE
                else -> null
            }
            return code?.let { ConversationTurnRefusedException(it) }
        }
    }
}
