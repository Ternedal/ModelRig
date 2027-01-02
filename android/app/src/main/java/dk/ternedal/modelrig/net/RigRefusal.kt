package dk.ternedal.modelrig.net

import org.json.JSONObject

/**
 * Why the rig refused a chat before anything was sent to a model (#2576).
 *
 * A refusal is a decision by the rig, not a rig that is down. The automatic
 * cloud fallback answers a rig that is down; it must not answer a refusal,
 * because the rig refused in order to keep the conversation on the machine.
 *
 * The server's `reason` is matched against the codes below and is never
 * carried as text. An unknown reason, another status, or a body that is not
 * one small JSON object is not a refusal here: the failure stays what it was
 * ("chat failed (403)") and is handled as before.
 */
enum class RigRefusal(val reason: String) {
    /** The Ollama egress lock is required and not verified (#2554). */
    EGRESS_LOCK("egress_lock_unverified"),

    /**
     * The chosen model is an Ollama Cloud model: the rig's Ollama would have sent the whole
     * conversation on (#2545). Answered by the backend's chat path before anything is sent.
     *
     * `model_unverified` and `model_not_installed` are not here: they also cover an Ollama
     * that is down or a model that is gone, which is what the opt-in fallback answers.
     */
    MODEL_CLOUD("model_cloud_tagged"),

    /** The model is listed, but as one that does not run on the rig itself (#2545). */
    MODEL_NOT_LOCAL("model_not_local"),
    ;

    companion object {
        /** A refusal body is three short fields; anything longer is not read as one. */
        const val MAX_BODY_BYTES = 4096L

        fun fromErrorBody(status: Int, body: String?): RigRefusal? {
            if (status != 403) return null
            val reason = reasonIn(body) ?: return null
            return entries.firstOrNull { it.reason == reason }
        }

        private fun reasonIn(body: String?): String? {
            if (body == null || body.toByteArray().size > MAX_BODY_BYTES) return null
            return runCatching { JSONObject(body).opt("reason") as? String }.getOrNull()
        }

        /**
         * What a failed /api/v1/chat is, as the status the screens already explain (#2545). The
         * backend answers 403 for every model it will not run, and the screens read a 403 as the
         * tool layer being off. A model that is not there is a 404, and one the rig could not
         * check, mostly because Ollama is down, is a 502. Neither is a refusal: the opt-in
         * fallback answers them as before.
         */
        fun chatStatus(status: Int, body: String?): Int = when (if (status == 403) reasonIn(body) else null) {
            MODEL_NOT_INSTALLED -> 404
            MODEL_UNVERIFIED -> 502
            else -> status
        }

        const val MODEL_NOT_INSTALLED = "model_not_installed"
        const val MODEL_UNVERIFIED = "model_unverified"

        /**
         * The same refusal on a stream (#2585). A stream has sent its headers, so the rig
         * writes the refusal as a line: `{"error", "reason", "detail", "status": 403}`.
         * Only a line that says status 403 AND names a known reason is one.
         */
        fun fromStreamError(line: JSONObject): RigRefusal? {
            if (line.opt("status") != 403) return null
            val reason = line.opt("reason") as? String ?: return null
            return entries.firstOrNull { it.reason == reason }
        }

        /**
         * The refusal an ANSWERED turn carries (#2579): work was already queued when a later
         * model call of the same turn was refused, so the turn stands and the refusal rides
         * on it as `refusal: {"reason", "detail"}`. Null on older rigs and on every other turn.
         */
        fun fromTurn(turn: JSONObject): RigRefusal? {
            val reason = turn.optJSONObject("refusal")?.opt("reason") as? String ?: return null
            return entries.firstOrNull { it.reason == reason }
        }
    }
}

/**
 * What the rig was asked to do when it refused. The sentence differs because what holds
 * differs: see [RigRefusalText.EGRESS_LOCK_SAVE].
 */
enum class RefusedAct {
    /** A chat message, a spoken turn, a question to the documents. */
    MESSAGE,

    /** A save in Viden: a document, a text or a photo to be indexed. */
    SAVE,

    /** The rest of an answer whose first part had already arrived on the stream. */
    MESSAGE_AFTER_CONTENT,
}

/** One fixed, app-authored sentence per refusal. Nothing the server sent is shown. */
internal object RigRefusalText {
    /**
     * For a refused message. It does not say that nothing was sent (#2591): the worker
     * proves the lock again before every call it makes to Ollama, and a request can make
     * more than one (document chat embeds the question before it generates the answer; a
     * tools turn can call the model several times), so a refusal can come after an earlier
     * call went to the model on the rig while the lock was verified. What holds in every
     * case is that the message got no answer; a turn that was answered and then refused
     * part-way has [EGRESS_LOCK_FOLLOW_UP].
     */
    const val EGRESS_LOCK =
        "Rig'en afviste beskeden, fordi Ollama-låsen ikke er verificeret. " +
            "Der kom intet svar."

    /**
     * For a turn that was answered and then refused part-way (#2585). "Nothing was sent"
     * would be false here: the earlier calls of the turn had been admitted, and what they
     * queued is running.
     */
    const val EGRESS_LOCK_FOLLOW_UP =
        "Rig'en afviste resten af svaret, fordi Ollama-låsen ikke er verificeret. " +
            "Det, der allerede var sat i gang, fortsætter."

    /**
     * For a save in Viden. "Nothing was sent" is not promised here: the rig proves the lock
     * again before every batch it embeds, and a photo is read by a model before its text is
     * embedded, so a save can be refused part-way, after earlier calls went to the model on
     * the rig while the lock was verified. What does hold is that nothing was saved: the rig
     * writes a source only when all of it is embedded, in one transaction.
     */
    /**
     * For a refusal that arrives on a stream after part of the answer was shown (review
     * 6366510789 on #2591). The worker proves the lock before each call, so this is not a
     * path seen in the current worker; the clients accept the order, so the sentence must
     * not say that no answer came while the start of one is on the screen.
     */
    const val EGRESS_LOCK_INTERRUPTED =
        "Rig'en afbrød svaret, fordi Ollama-låsen ikke er verificeret."

    const val EGRESS_LOCK_SAVE =
        "Rig'en afviste at gemme i Dokumenter, fordi Ollama-låsen ikke er verificeret. " +
            "Intet blev gemt."

    /**
     * #2545: the backend's chat path refuses the model before it sends anything, so these hold
     * whatever was asked for. No model name: it is the user's own choice, shown beside the chat.
     */
    const val MODEL_CLOUD =
        "Rig'en afviste beskeden, fordi den valgte model kører i Ollama Cloud, ikke lokalt. " +
            "Vælg en lokal model."
    const val MODEL_NOT_LOCAL =
        "Rig'en afviste beskeden, fordi den valgte model ikke kører lokalt på rig'en. " +
            "Vælg en anden model."

    fun of(refusal: RigRefusal, act: RefusedAct = RefusedAct.MESSAGE): String = when (refusal) {
        RigRefusal.EGRESS_LOCK -> when (act) {
            RefusedAct.MESSAGE -> EGRESS_LOCK
            RefusedAct.SAVE -> EGRESS_LOCK_SAVE
            RefusedAct.MESSAGE_AFTER_CONTENT -> EGRESS_LOCK_INTERRUPTED
        }
        RigRefusal.MODEL_CLOUD -> MODEL_CLOUD
        RigRefusal.MODEL_NOT_LOCAL -> MODEL_NOT_LOCAL
    }

    fun followUp(refusal: RigRefusal): String = when (refusal) {
        RigRefusal.EGRESS_LOCK -> EGRESS_LOCK_FOLLOW_UP
        RigRefusal.MODEL_CLOUD -> MODEL_CLOUD
        RigRefusal.MODEL_NOT_LOCAL -> MODEL_NOT_LOCAL
    }
}

/**
 * The rig answered with a refusal. Thrown instead of the generic
 * "chat failed (403)" so that the cloud fallback can stop
 * ([dk.ternedal.modelrig.logic.CloudFallbackPolicy]) and the screen can say
 * what happened.
 *
 * Deliberately not a [ModelRigException]: that hierarchy is closed, and its
 * messages are shown verbatim wherever an error is displayed. This type
 * carries a code; the screen maps the code to its own sentence. [act] says what was
 * refused, also as a code, so that the sentence is the one that is true of it.
 */
class RigRefusedException(val refusal: RigRefusal, val act: RefusedAct = RefusedAct.MESSAGE) :
    RuntimeException(RigRefusalText.of(refusal, act))
