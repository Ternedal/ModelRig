package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ToolTurn

/**
 * The cloud model that wrote an answer (U5-V5). Without it, an answer is not claimed to be the
 * cloud's: a typed answer from a chosen cloud model looked exactly like one from the rig, and so
 * did a retry that fell back to the cloud.
 */
data class CloudAnswer(
    val model: String,
    val fallback: Boolean,
    /**
     * The rig's copy under this reply's id is known to be this answer: the rig said that the cloud
     * wrote it ([ofTool]), or it stored this phone's writeback as a new message. Otherwise the
     * rig's copy may be its own answer to the same turn, also when the words are equal.
     */
    val onRig: Boolean = false,
) {
    val label: String get() = if (fallback) "☁ via cloud (rig utilgængelig)" else "☁ Ollama Cloud · $model"

    /**
     * As the phone's database keeps it beside [words]: one letter for how, a digest of the words, the
     * model's name. An app version that does not know the column may replace the words and leave
     * the mark; the digest then no longer fits, and the mark is not read.
     */
    fun storedFor(words: String): String =
        (if (fallback) "f" else "c").let { if (onRig) it.uppercase() else it } + ":" + digest(words) + ":" + model

    companion object {
        private const val DIGEST = 32

        private fun digest(words: String): String =
            java.security.MessageDigest.getInstance("SHA-256").digest(words.toByteArray())
                .joinToString("") { "%02x".format(it) }.take(DIGEST)

        /**
         * The one reading of a stored mark, for the message and for the conversation list. Null for
         * anything but an assistant's words that the mark was written for: no mark is better than
         * a wrong one.
         */
        fun fromStored(raw: String?, role: String, words: String): CloudAnswer? {
            if (raw == null || role != "assistant" || words.isBlank()) return null
            val model = raw.drop(2 + DIGEST + 1)
            if (model.isBlank()) return null
            val by = when (raw.take(2)) {
                "c:" -> CloudAnswer(model, fallback = false)
                "f:" -> CloudAnswer(model, fallback = true)
                "C:" -> CloudAnswer(model, fallback = false, onRig = true)
                "F:" -> CloudAnswer(model, fallback = true, onRig = true)
                else -> return null
            }
            return by.takeIf { it.storedFor(words) == raw }
        }

        /**
         * Who wrote a tool turn's answer, from what the rig says about it and never from the
         * source that was chosen. The rig's own fixed text (`answer_fallback`: a receipt or a
         * refusal in place of the model's words; `answer_source`: not the model) is not the
         * cloud's, and neither is an answer without a stated origin (an older rig).
         */
        fun ofTool(turn: ToolTurn, model: String): CloudAnswer? =
            if (turn.origin == "cloud" && !turn.fixedAnswer && turn.answer.isNotBlank()) CloudAnswer(model, fallback = false, onRig = true) else null

        /**
         * Who wrote a voice turn's answer, from the rig's own closing line ([viaCloud], [model]) and
         * never from the switch: the switch may be turned while the turn runs.
         */
        fun ofVoice(viaCloud: Boolean, model: String?, answer: String): CloudAnswer? =
            if (viaCloud && !model.isNullOrBlank() && answer.isNotBlank()) CloudAnswer(model, fallback = false) else null

        /** The mark under a message. Not on the app's own error text, nor beside no words at all. */
        fun shown(by: CloudAnswer?, error: Boolean, text: String): String? =
            by?.label?.takeIf { !error && text.isNotBlank() }
    }
}

/**
 * Where a typed cloud request puts its words. `CloudClient.chatStream` takes this and not a plain
 * function, so a cloud request that does not say whether it is the user's choice or the fallback,
 * and where to put the mark, does not compile.
 *
 * The first words mark the answer: one that breaks off halfway is marked too, and a request that
 * delivered nothing is not.
 */
class CloudWords(
    private val fallback: Boolean,
    private val mark: (CloudAnswer) -> Unit,
    private val onDelta: (String) -> Unit,
) {
    private var marked = false

    fun add(model: String, words: String) {
        if (!marked && words.isNotEmpty()) {
            marked = true
            mark(CloudAnswer(model, fallback))
        }
        onDelta(words)
    }
}
