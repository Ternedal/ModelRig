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
     * Rev. 2 (P2.2 on #2650): the id a retry sends, or null when there is none to send. Only a
     * saved, valid client id: the message is then recorded once, however often it is retried
     * and reopened. A message with no id (saved before U1, or a voice transcript) is never
     * retried. A fresh id would differ on every retry and every reopen, so the rig could record
     * the message twice (fail-closed).
     */
    fun retryId(saved: String?): String? = saved?.takeIf { dk.ternedal.modelrig.net.ConversationClient.isUuid(it) }

    /**
     * Whether the reopened conversation ends in an unanswered user message to offer a retry
     * for: [roles] are its messages in order, and [lastUserId] is the last message's saved id.
     * Not while a turn is running (it may still answer it), not for a conversation deleted on
     * the rig (it cannot be written to), and not for a message with no saved id (rev. 2, P2.2).
     */
    fun offers(roles: List<String>, busy: Boolean, rigDeleted: Boolean, lastUserId: String?): Boolean =
        !busy && !rigDeleted && roles.lastOrNull() == "user" && retryId(lastUserId) != null

    /**
     * Rev. 2 (P2.2): whether a bubble runs a retry: an error right after a user message with a
     * saved id, and the [last] one, as on the pc (P2.2 on #2827). An answer is saved after what is
     * already there, so one to an earlier question would end up under a later one.
     */
    fun canRetry(last: Boolean, error: Boolean, previousRole: String?, previousId: String?): Boolean =
        last && error && previousRole == "user" && retryId(previousId) != null

    /**
     * P2.2 on #2671: takes the retry id off the message a turn marked as never to be sent again,
     * in the list on screen. Only while that list still shows the turn ([shown]): another
     * conversation may hold a message under the same id. The saved mark decides either way.
     */
    fun <T> withdraw(messages: MutableList<T>, shown: Boolean, id: String, idOf: (T) -> String?, withoutId: (T) -> T) {
        if (!shown) return
        val at = messages.indexOfFirst { idOf(it) == id }
        if (at >= 0) messages[at] = withoutId(messages[at])
    }

    /** A reopened message as the chat screen shows it (rev. 1, N2 on #2650). */
    data class Restored(
        val role: String,
        val text: String,
        val mediaJobs: List<dk.ternedal.modelrig.net.MediaJobRef>,
        val clientMessageId: String?,
        val error: Boolean = false,
        val note: String? = null,
        val cloud: CloudAnswer? = null,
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
        val (text, note) = InterruptedReply.split(m.role, m.content, m.provisional)
        Restored(
            m.role, if (m.role == "assistant") clean(text) else text, m.mediaJobs, note = note, cloud = m.cloud,
            clientMessageId = if (m.role == "user" && m.repeatable) m.clientId else null,
        )
    } + if (offers(stored.map { it.role }, busy, rigDeleted, stored.lastOrNull()?.takeIf { it.role == "user" && it.repeatable }?.clientId)) listOf(Restored("assistant", TEXT, emptyList(), null, error = true)) else emptyList()
}
