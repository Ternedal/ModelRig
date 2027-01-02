package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.data.TokenStore

/**
 * What one typed turn is sent as, fixed when it begins; the same for send and retry.
 *
 * The cloud can answer a turn that was meant for the rig (the opt-in fallback). It is then given the
 * cloud's own instructions: what is written for the rig stays with the rig, as on the desktop.
 */
class TurnMessages private constructor(
    /** The instructions of the source that was chosen. */
    val system: String,
    /** To the source that was chosen. */
    val chosen: List<Pair<String, String>>,
    /** To the cloud, chosen or stepping in. */
    val cloud: List<Pair<String, String>>,
) {
    companion object {
        fun of(store: TokenStore, useCloud: Boolean, conversation: List<Pair<String, String>>): TurnMessages {
            val cloudSystem = store.cloudSystem.trim()
            val system = if (useCloud) cloudSystem else store.rigSystem.trim()
            return TurnMessages(system, bounded(system, conversation), bounded(cloudSystem, conversation))
        }

        /**
         * Bounds what's sent as chat history: last [maxMessages] messages, further
         * trimmed from the front if their combined length exceeds [maxChars]. Keeps the
         * system prompt (if any) first and untouched. Applies to both rig and cloud —
         * without this, a long conversation resends its entire text on every turn
         * (slow, and burns cloud quota for no benefit).
         */
        private fun bounded(
            system: String,
            conversation: List<Pair<String, String>>,
            maxMessages: Int = 20,
            maxChars: Int = 24_000,
        ): List<Pair<String, String>> {
            val list = conversation.takeLast(maxMessages).toMutableList()
            var total = list.sumOf { it.second.length }
            while (list.size > 1 && total > maxChars) {
                total -= list.removeAt(0).second.length
            }
            return if (system.isNotEmpty()) listOf("system" to system) + list else list
        }
    }
}
