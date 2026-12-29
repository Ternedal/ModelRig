package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.intOrNull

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
        const val MAX_BODY_CHARS = 4096

        private val json = Json { ignoreUnknownKeys = true }

        fun fromErrorBody(status: Int, body: String?): RigRefusal? {
            if (status != 403) return null
            val reason = reasonIn(body) ?: return null
            return entries.firstOrNull { it.reason == reason }
        }

        private fun reasonIn(body: String?): String? {
            if (body == null || body.length > MAX_BODY_CHARS) return null
            return runCatching {
                val root = json.parseToJsonElement(body) as? JsonObject
                (root?.get("reason") as? JsonPrimitive)?.takeIf { it.isString }?.content
            }.getOrNull()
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

        private fun known(reason: JsonElement?): RigRefusal? {
            val text = (reason as? JsonPrimitive)?.takeIf { it.isString }?.content ?: return null
            return entries.firstOrNull { it.reason == text }
        }

        /**
         * The same refusal on a stream (#2585). A stream has sent its headers, so the rig
         * writes the refusal as a line: `{"error", "reason", "detail", "status": 403}`.
         * Only a line that says status 403 (a number) AND names a known reason is one.
         */
        fun fromStreamError(status: JsonElement?, reason: JsonElement?): RigRefusal? {
            val code = (status as? JsonPrimitive)?.takeIf { !it.isString }?.intOrNull
            return if (code == 403) known(reason) else null
        }

        /**
         * The refusal an ANSWERED turn carries (#2579): work was already queued when a later
         * model call of the same turn was refused, so the turn stands and the refusal rides
         * on it as `refusal: {"reason", "detail"}`. Null on older rigs and on every other turn.
         */
        fun fromTurn(refusal: JsonElement?): RigRefusal? = known((refusal as? JsonObject)?.get("reason"))

        /**
         * The start of an error body that arrived as lines, bounded: a refusal is a few short
         * fields, so nothing past [MAX_BODY_CHARS] is read. Null when the body is longer than
         * that or cannot be read.
         */
        fun boundedBody(lines: java.util.stream.Stream<String>): String? = runCatching {
            lines.use { stream ->
                val out = StringBuilder()
                val iterator = stream.iterator()
                while (iterator.hasNext()) {
                    out.append(iterator.next()).append('\n')
                    if (out.length > MAX_BODY_CHARS) return@use null
                }
                out.toString()
            }
        }.getOrNull()
    }
}

/** One fixed, client-authored sentence per refusal. Nothing the server sent is shown. */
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
     * For a refusal that arrives on a stream after part of the answer was shown (review
     * 6366510789 on #2591). The worker proves the lock before each call, so this is not a
     * path seen in the current worker; the clients accept the order, so the sentence must
     * not say that no answer came while the start of one is on the screen.
     */
    const val EGRESS_LOCK_INTERRUPTED =
        "Rig'en afbrød svaret, fordi Ollama-låsen ikke er verificeret."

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

    fun of(refusal: RigRefusal, afterContent: Boolean = false): String = when (refusal) {
        RigRefusal.EGRESS_LOCK -> if (afterContent) EGRESS_LOCK_INTERRUPTED else EGRESS_LOCK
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
 * "chat failed (403)" so that [ChatRouter] can stop instead of moving on to
 * the next source, and so that the screen can say what happened.
 */
class RigRefusedException(val refusal: RigRefusal, val afterContent: Boolean = false) :
    RuntimeException(RigRefusalText.of(refusal, afterContent))
