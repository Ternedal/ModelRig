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

    /** A reopened message as the chat screen shows it (rev. 1, N2 on #2650). */
    data class Restored(
        val role: String,
        val text: String,
        val mediaJobs: List<dk.ternedal.modelrig.net.MediaJobRef>,
        val clientMessageId: String?,
        val error: Boolean = false,
    )

    /**
     * Rev. 1 (N2 on #2650): the reopened conversation as the screen shows it, from its saved
     * rows. A user message keeps its saved client id; a reply is shown cleaned ([clean]); and,
     * when [offers] allows it, an error bubble offers "Prøv igen" for an unanswered last
     * message. Pure, so the whole chain from the database to the retry's id is testable.
     */
    fun restore(
        stored: List<dk.ternedal.modelrig.data.ChatDb.StoredMessage>,
        busy: Boolean,
        rigDeleted: Boolean,
        clean: (String) -> String,
    ): List<Restored> = stored.map { m ->
        Restored(
            m.role, if (m.role == "assistant") clean(m.content) else m.content, m.mediaJobs,
            clientMessageId = if (m.role == "user") m.clientId else null,
        )
    } + if (offers(stored.map { it.role }, busy, rigDeleted)) listOf(Restored("assistant", TEXT, emptyList(), null, error = true)) else emptyList()
}
