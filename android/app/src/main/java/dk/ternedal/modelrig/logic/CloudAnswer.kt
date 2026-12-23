package dk.ternedal.modelrig.logic

/**
 * Who in the cloud wrote an answer (U5-V5). Without it, an answer is the rig's: a typed answer
 * from a chosen cloud model looked exactly like one from the rig, and so did a retry that fell
 * back to the cloud.
 *
 * It is about the turn as it was sent. The answer after an approved card is not marked: the app
 * does not send the cloud key with a decision, so the cloud does not write that answer.
 */
data class CloudAnswer(val model: String, val fallback: Boolean) {
    val label: String get() = if (fallback) "☁ via cloud (rig utilgængelig)" else "☁ Ollama Cloud · $model"

    companion object {
        /**
         * The words of a cloud request, marked as such with the first one. An answer that breaks
         * off halfway is therefore marked too, and a request that delivered nothing is not.
         */
        fun marking(model: String, fallback: Boolean, mark: (CloudAnswer) -> Unit, onDelta: (String) -> Unit): (String) -> Unit {
            var marked = false
            return { words ->
                if (!marked && words.isNotEmpty()) {
                    marked = true
                    mark(CloudAnswer(model, fallback))
                }
                onDelta(words)
            }
        }
    }
}
