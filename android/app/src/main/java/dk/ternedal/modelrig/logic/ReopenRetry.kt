package dk.ternedal.modelrig.logic

/**
 * U1-S3c-3 (owner decision 19/12, #2541 comment 7876084291): a conversation reopened with its
 * last user message unanswered offers "Prøv igen". Error bubbles are not saved, so after a
 * reopen or restart nothing would offer a retry; this bubble does, and the retry sends the
 * message under its saved client id, so the rig does not record it twice. An answer the rig
 * already has is refused there (`turn_already_recorded`) and comes with the sync.
 */
object ReopenRetry {
    const val TEXT = "Beskeden blev ikke besvaret. Tryk på pilen for at sende den igen."

    /**
     * Whether the reopened conversation ends in an unanswered user message to offer a retry
     * for: [roles] are its messages in order. Not while a turn is running (it may still answer
     * it), and not for a conversation deleted on the rig (it cannot be written to).
     */
    fun offers(roles: List<String>, busy: Boolean, rigDeleted: Boolean): Boolean =
        !busy && !rigDeleted && roles.lastOrNull() == "user"
}
