package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.ConversationClient
import dk.ternedal.modelrig.desktop.net.ConversationGoneException
import dk.ternedal.modelrig.desktop.net.ConversationTurnRefusedException
import dk.ternedal.modelrig.desktop.net.RecordedTurn

/**
 * Unified U1-S4: when a desktop chat turn is written to the rig's conversation
 * authority, and how conversations on the rig reach the desktop. The same rules as
 * Android's U1-S3 (`ConversationRecording`, `ConversationSync`); see the design doc,
 * section 11.
 */
object ConversationRecording {

    /**
     * The ids for a rig turn, or null when nothing is to be recorded: the local source is
     * not the rig, the rig does not keep conversations now, the conversation has no rig id,
     * or the turn has no text. Fails closed once the rig keeps conversations.
     */
    fun forRigTurn(
        client: ConversationClient,
        localIsRig: Boolean,
        conversationRef: String?,
        userMessageId: String,
        userText: String,
        title: String,
        model: String,
    ): RecordedTurn? {
        if (!localIsRig || conversationRef == null || userText.isBlank()) return null
        if (client.availability() != ConversationClient.Availability.AVAILABLE) return null
        try {
            client.ensure(conversationRef, title, "rig", model)
        } catch (e: ConversationGoneException) {
            throw e
        } catch (_: Exception) {
            throw ConversationTurnRefusedException(ConversationTurnRefusedException.STORE_UNAVAILABLE)
        }
        return RecordedTurn(conversationRef, userMessageId)
    }

    /** O5: writes a turn the cloud answered to the rig. Never throws. */
    fun recordCloudTurn(
        client: ConversationClient,
        localIsRig: Boolean,
        conversationRef: String?,
        userMessageId: String,
        userText: String,
        reply: String,
        title: String,
        model: String,
    ): Boolean {
        if (!localIsRig || conversationRef == null || userText.isBlank() || reply.isBlank()) return false
        return try {
            if (client.availability() != ConversationClient.Availability.AVAILABLE) return false
            client.ensure(conversationRef, title, "cloud", model)
            client.append(conversationRef, userMessageId, "user", userText)
            client.append(conversationRef, ConversationClient.replyMessageId(userMessageId), "assistant", reply)
            true
        } catch (_: Exception) {
            false
        }
    }
}

/**
 * Pull only, into the desktop's own database. Messages whose client id the conversation
 * already holds are skipped: nothing the desktop sent comes twice, and a reply the rig
 * recorded but the desktop never received arrives.
 */
object ConversationSync {

    interface Local {
        fun byRef(ref: String): Long?
        fun create(ref: String, title: String, source: String, model: String): Long
        fun clientIds(convId: Long): Set<String>
        fun rigSeq(convId: Long): Long
        fun addFromRig(convId: Long, messages: List<ConversationClient.RemoteMessage>, lastSeq: Long)
    }

    data class Result(val conversationsCreated: Int, val messagesAdded: Int)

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
                        break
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
