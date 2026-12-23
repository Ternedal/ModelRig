package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ToolTurn

/**
 * The cloud model that wrote an answer (U5-V5). Without it, an answer is not claimed to be the
 * cloud's: a typed answer from a chosen cloud model looked exactly like one from the rig, and so
 * did a retry that fell back to the cloud.
 */
data class CloudAnswer(val model: String, val fallback: Boolean) {
    val label: String get() = if (fallback) "☁ via cloud (rig utilgængelig)" else "☁ Ollama Cloud · $model"

    /** As the phone's database keeps it: one letter for how, then the model's name. */
    val stored: String get() = (if (fallback) "f:" else "c:") + model

    companion object {
        /** Null for anything this app did not write: no mark is better than a wrong one. */
        fun fromStored(raw: String?): CloudAnswer? = when {
            raw == null || raw.length <= 2 -> null
            raw.startsWith("c:") -> CloudAnswer(raw.substring(2), fallback = false)
            raw.startsWith("f:") -> CloudAnswer(raw.substring(2), fallback = true)
            else -> null
        }

        /**
         * Who wrote a tool turn's answer, from what the rig says about it and never from the
         * source that was chosen. The rig's own fixed text (`answer_fallback`: a receipt or a
         * refusal in place of the model's words; `answer_source`: not the model) is not the
         * cloud's, and neither is an answer without a stated origin (an older rig).
         */
        fun ofTool(turn: ToolTurn, model: String): CloudAnswer? =
            if (turn.origin == "cloud" && !turn.fixedAnswer && turn.answer.isNotBlank()) CloudAnswer(model, fallback = false) else null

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
