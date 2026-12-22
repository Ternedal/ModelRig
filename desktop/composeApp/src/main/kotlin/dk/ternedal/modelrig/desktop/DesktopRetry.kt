package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import dk.ternedal.modelrig.desktop.net.ConversationClient

/**
 * U1-S3c-4 rev. 1 (P2.2): what Kaliv said, apart from this pc's line about it. The two are shown
 * together, but only the first is history.
 */
object InterruptedReply {
    const val NOTE = "[afbrudt]"
    private const val OLD_LINE = "\n[afbrudt: "

    /**
     * A saved row's own text and, for an interrupted reply, the line under it. Rev. 2 (P2.2a):
     * decided by how the row was saved, never by what it says; any other row is its whole text.
     */
    fun split(row: DesktopChatDb.MsgRow): Pair<String, String?> {
        if (row.role != "assistant") return row.content to null
        return when (row.provisional) {
            DesktopChatDb.PROVISIONAL_TEXT_ONLY -> row.content to NOTE
            DesktopChatDb.PROVISIONAL_WITH_LINE -> {
                val at = row.content.lastIndexOf(OLD_LINE)
                if (at < 0) row.content to NOTE
                else row.content.substring(0, at) to row.content.substring(at + 1)
            }
            else -> row.content to null
        }
    }
}

/**
 * U1-S3c-4 (owner decision 20/12, #2541 comment 7886754545): "Prøv igen" on the Windows
 * desktop, as on Android (#2650).
 *
 * - A failed answer during the session offers "Prøv igen".
 * - A reopened conversation whose last user message is unanswered offers it too (error
 *   bubbles are not saved, so without this nothing would).
 * - Both send the message again under its saved client id, so the rig records it once. An
 *   answer the rig already has is refused there (`turn_already_recorded`) and comes with the sync.
 *
 * Deliberate limits, both fail-closed:
 * - Only the last bubble offers a retry. A retry then always continues the conversation from
 *   its own question, never from under a later turn (P2.3 on Android).
 * - A message with no saved client id (saved before U1) is not retried. Its retry would need
 *   a new id, and the rig could then record the message twice. The same
 *   goes for a message not marked repeatable (P2.1): an unrecorded tool turn, or one saved
 *   before the mark existed, whose way to the rig is not known.
 */
object DesktopRetry {
    const val REOPEN_TEXT = "Beskeden blev ikke besvaret. Klik på Prøv igen for at sende den igen."

    /** A message as the chat shows it, for the decisions below. */
    data class Row(val role: String, val text: String, val error: Boolean, val clientMessageId: String?)

    /** What a retry sends: the question again, in its own [conversation], under its own id; [errorIndex] is the bubble it replaces. */
    data class Target(val conversation: Long, val errorIndex: Int, val text: String, val clientMessageId: String)

    /**
     * The retry a press on the bubble at [index] would run, or null when there is none: an
     * error bubble that is the last one, right after a user message with a saved id. Never
     * while a turn runs or a card waits (one turn at a time), and never in a conversation
     * deleted on the rig (it is read-only).
     */
    fun target(conversation: Long?, rows: List<Row>, index: Int, busy: Boolean, cardOpen: Boolean, rigDeleted: Boolean): Target? {
        if (conversation == null || busy || cardOpen || rigDeleted) return null
        if (index < 1 || index != rows.lastIndex) return null
        val err = rows[index]
        if (err.role != "assistant" || !err.error) return null
        val user = rows[index - 1]
        if (user.role != "user" || user.text.isBlank()) return null
        val id = user.clientMessageId?.takeIf { ConversationClient.isUuid(it) } ?: return null
        return Target(conversation, index, user.text, id)
    }

    /** A saved message as the reopened chat shows it. */
    data class Restored(
        val role: String,
        val text: String,
        val at: Long,
        val mediaJobs: String,
        val clientMessageId: String?,
        val error: Boolean = false,
        val note: String? = null,
    )

    /**
     * The reopened conversation from its saved rows: a user message keeps its saved id, and an
     * unanswered last message with a saved id gets an error bubble that offers "Prøv igen".
     * Not for a conversation deleted on the rig.
     */
    fun restore(stored: List<dk.ternedal.modelrig.desktop.data.DesktopChatDb.MsgRow>, rigDeleted: Boolean, now: Long): List<Restored> {
        val shown = stored.map { r ->
            val (text, note) = InterruptedReply.split(r)
            Restored(r.role, text, r.at, r.mediaJobs, clientMessageId = if (r.role == "user" && r.repeatable) r.clientId else null, note = note)
        }
        val last = shown.lastOrNull()
        val offer = !rigDeleted && last != null && last.role == "user" &&
            last.clientMessageId?.let { ConversationClient.isUuid(it) } == true
        return if (offer) shown + Restored("assistant", REOPEN_TEXT, now, "", null, error = true) else shown
    }
}
