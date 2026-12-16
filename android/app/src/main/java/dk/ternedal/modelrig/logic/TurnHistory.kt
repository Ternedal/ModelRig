package dk.ternedal.modelrig.logic

/**
 * U1-S3 (P2.3): what a retry may send. Retrying the error bubble at [index] answers the
 * question right before it, so the history is everything before the bubble, without other
 * error bubbles -- never a later turn. Its last message is that question, which is what the
 * rig records under the question's client id and what the cloud gets as the current message.
 */
object TurnHistory {
    fun <T> forRetry(messages: List<T>, index: Int, isError: (T) -> Boolean): List<T> =
        messages.subList(0, index.coerceIn(0, messages.size)).filterNot(isError)
}
