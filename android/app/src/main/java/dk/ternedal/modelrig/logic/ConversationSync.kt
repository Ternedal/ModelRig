package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationClient
import dk.ternedal.modelrig.net.ConversationGoneException

/**
 * Unified U1-S3b: conversations and messages written on the rig by another device
 * appear on this phone.
 *
 * Pull only, into the phone's own database, which stays the screen's source:
 * - a rig conversation the phone does not have is created locally under the same id
 *   (`conversation.ref`);
 * - messages after the last seq this phone has taken from the rig are added, except
 *   those this device wrote itself (`device_id`), which the phone saved when it sent
 *   them;
 * - the seq taken is remembered per conversation, so each message comes once.
 *
 * Nothing is deleted or changed locally (S3c). A phone that does not know its own
 * device id cannot tell its messages from others', so it does not sync at all rather
 * than show its own messages twice.
 */
object ConversationSync {

    /** The phone's side of a sync: the local database, behind an interface for tests. */
    interface Local {
        /** The local conversation with this rig id, or null. */
        fun byRef(ref: String): Long?
        fun create(ref: String, title: String, source: String, model: String): Long
        /** The last rig seq this phone has taken for the conversation (0 if none). */
        fun rigSeq(convId: Long): Long
        /** Adds the messages and remembers [lastSeq], in one step. */
        fun addFromRig(convId: Long, messages: List<ConversationClient.RemoteMessage>, lastSeq: Long)
    }

    data class Result(val conversationsCreated: Int, val messagesAdded: Int)

    /** Pulls everything new. Stops at the first failure; what was taken stays taken. */
    fun pull(client: ConversationClient, local: Local, ownDeviceId: String?, maxPages: Int = 50): Result {
        if (ownDeviceId.isNullOrBlank()) return Result(0, 0)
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
                var after = have
                var more: Boolean
                var msgPages = 0
                do {
                    val msgs = try {
                        client.messages(rc.id, after)
                    } catch (_: ConversationGoneException) {
                        break // deleted between list and read: S3c decides what the phone does
                    }
                    if (msgs.items.isEmpty()) break
                    val foreign = msgs.items.filter { it.deviceId != ownDeviceId && it.content.isNotEmpty() }
                    if (convId == null) {
                        if (foreign.isEmpty()) {
                            // Only this device's own messages (e.g. a conversation it started
                            // and then lost locally): nothing to show, and no empty shell.
                            after = msgs.items.last().seq
                            more = msgs.hasMore
                            continue
                        }
                        convId = local.create(rc.id, rc.title, rc.source, rc.model)
                        created++
                    }
                    local.addFromRig(convId, foreign, msgs.items.last().seq)
                    added += foreign.size
                    after = msgs.items.last().seq
                    more = msgs.hasMore
                    msgPages++
                } while (more && msgPages < maxPages)
            }
            cursor = page.next
            pages++
        } while (page.hasMore && cursor != null && pages < maxPages)
        return Result(created, added)
    }
}
