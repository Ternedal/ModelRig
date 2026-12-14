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
    ;

    companion object {
        /** A refusal body is three short fields; anything longer is not read as one. */
        const val MAX_BODY_BYTES = 4096L

        fun fromErrorBody(status: Int, body: String?): RigRefusal? {
            if (status != 403 || body == null || body.toByteArray().size > MAX_BODY_BYTES) return null
            val reason = runCatching { JSONObject(body).opt("reason") as? String }.getOrNull() ?: return null
            return entries.firstOrNull { it.reason == reason }
        }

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

/** One fixed, app-authored sentence per refusal. Nothing the server sent is shown. */
internal object RigRefusalText {
    const val EGRESS_LOCK =
        "Rig'en afviste beskeden, fordi Ollama-låsen ikke er verificeret. " +
            "Intet blev sendt til modellen på rig'en."

    /**
     * For a turn that was answered and then refused part-way (#2585). "Nothing was sent"
     * would be false here: the earlier calls of the turn had been admitted, and what they
     * queued is running.
     */
    const val EGRESS_LOCK_FOLLOW_UP =
        "Rig'en afviste resten af svaret, fordi Ollama-låsen ikke er verificeret. " +
            "Det, der allerede var sat i gang, fortsætter."

    fun of(refusal: RigRefusal): String = when (refusal) {
        RigRefusal.EGRESS_LOCK -> EGRESS_LOCK
    }

    fun followUp(refusal: RigRefusal): String = when (refusal) {
        RigRefusal.EGRESS_LOCK -> EGRESS_LOCK_FOLLOW_UP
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
 * carries a code; the screen maps the code to its own sentence.
 */
class RigRefusedException(val refusal: RigRefusal) : RuntimeException(RigRefusalText.of(refusal))
