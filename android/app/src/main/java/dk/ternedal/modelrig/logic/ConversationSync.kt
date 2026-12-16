package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationClient
import dk.ternedal.modelrig.net.ConversationGoneException

/**
 * Unified U1-S3b: conversations and messages on the rig that this phone does not have
 * appear on it.
 *
 * Pull only, into the phone's own database, which stays the screen's source:
 * - a rig conversation the phone does not have is created locally under the same id
 *   (`conversation.ref`);
 * - the rig's messages after the last seq this phone has taken are added, except those
 *   whose client id the conversation already holds (`message.client_id`): what this
 *   phone sent and saved is not added twice, and a reply the rig recorded but the phone
 *   never received (a cut-off stream) does arrive;
 * - the seq taken is remembered per conversation, so each message is read once.
 *
 * Nothing is deleted or changed locally (S3c).
 */
object ConversationSync {

    /** The phone's side of a sync: the local database, behind an interface for tests. */
    interface Local {
        /** The local conversation with this rig id, or null. */
        fun byRef(ref: String): Long?
        fun create(ref: String, title: String, source: String, model: String): Long
        /** The client ids of the conversation's messages that have one. */
        fun clientIds(convId: Long): Set<String>
        /** The last rig seq this phone has taken for the conversation (0 if none). */
        fun rigSeq(convId: Long): Long
        /** Adds the messages and remembers [lastSeq], in one step. */
        fun addFromRig(convId: Long, messages: List<ConversationClient.RemoteMessage>, lastSeq: Long)
    }

    data class Result(val conversationsCreated: Int, val messagesAdded: Int)

    /** Pulls everything new. Stops at the first failure; what was taken stays taken. */
    fun pull(client: ConversationClient, local: Local, maxPages: Int = 50): Result {
        if (client.availability() != ConversationClient.Availability.AVAILABLE) return Result(0, 0)
        var created = 0
        var added = 0
        var cursor: String? = null
        var pages = 0
        do {
            val page = client.list(cursor)
            for (rc in page.items) {
                var convId = local.byRef(rc.id)
                val have = convId?.let { local.rigSeq(it) } ?: 0L
                if (rc.lastSeq <= have) continue
                val known = convId?.let { local.clientIds(it) }.orEmpty().toMutableSet()
                var after = have
                var msgPages = 0
                while (msgPages < maxPages) {
                    val msgs = try {
                        client.messages(rc.id, after)
                    } catch (_: ConversationGoneException) {
                        break // deleted between list and read: S3c decides what the phone does
                    }
                    if (msgs.items.isEmpty()) break
                    val fresh = msgs.items.filter { it.clientMessageId !in known && it.content.isNotEmpty() }
                    if (convId == null && fresh.isNotEmpty()) {
                        convId = local.create(rc.id, rc.title, rc.source, rc.model)
                        created++
                    }
                    if (convId != null) {
                        local.addFromRig(convId, fresh, msgs.items.last().seq)
                        added += fresh.size
                        known += fresh.map { it.clientMessageId }
                    }
                    after = msgs.items.last().seq
                    msgPages++
                    if (!msgs.hasMore) break
                }
            }
            cursor = page.next
            pages++
        } while (page.hasMore && cursor != null && pages < maxPages)
        return Result(created, added)
    }
}
