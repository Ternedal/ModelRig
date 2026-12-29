package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationClient
import dk.ternedal.modelrig.net.ConversationGoneException
import dk.ternedal.modelrig.net.ConversationTurnRefusedException
import dk.ternedal.modelrig.net.RecordedTurn

/**
 * Unified U1-S3a: when a chat turn is written to the rig's conversation authority.
 *
 * - A rig turn ([forRigTurn]) is recorded BY THE RIG (U1-S2): the phone only names the
 *   conversation and the user message's client id in two headers, after making sure the
 *   conversation exists there.
 * - A turn the cloud answered ([recordCloudTurn], O5) does not pass the rig, so the phone
 *   writes the user message and the reply to the rig afterwards. Only to the rig: nothing
 *   more goes to the cloud (#2248).
 *
 * O6: all of it only while the rig answers the conversation API. A rig with the switch
 * off, or out of reach, records nothing and the chat works as before.
 */
object ConversationRecording {

    /**
     * The ids for a rig turn, or null when nothing is to be recorded: the rig does not
     * keep conversations now, the conversation has no rig id, or the turn has no text
     * (an image-only turn: the rig records text and would refuse it).
     *
     * Fails closed once the rig keeps conversations: a conversation deleted there throws
     * [ConversationGoneException]; one that cannot be created there throws
     * [ConversationTurnRefusedException], so the turn is not run unrecorded beside the
     * history. Neither is answered by the cloud fallback.
     */
    fun forRigTurn(
        client: ConversationClient,
        conversationRef: String?,
        userMessageId: String,
        userText: String,
        title: String,
        source: String,
        model: String,
        // P2.5: the conversation belongs to the rig this turn talks to (binds an unbound one).
        boundToThisRig: () -> Boolean = { true },
        // P2.5: Stop reaches the probe and the create; a stopped preflight ends the turn.
        register: ((okhttp3.Call) -> Unit)? = null,
        // P2.5b: the turn's sticky Stop; checked between the calls, so a Stop that lands
        // while no call is open (after the probe, during the binding) still ends the turn.
        stopped: () -> Boolean = { false },
        // The probe's answer when it is not AVAILABLE (the turn is then unrecorded).
        onNotKept: (ConversationClient.Availability) -> Unit = {},
    ): RecordedTurn? {
        if (conversationRef == null || userText.isBlank()) return null
        var last: okhttp3.Call? = null
        val reg: (okhttp3.Call) -> Unit = { last = it; register?.invoke(it) }
        fun checkStop() { if (stopped()) throw java.io.IOException("Canceled") }
        checkStop()
        val kept = client.availability(reg)
        if (kept != ConversationClient.Availability.AVAILABLE) { checkStop(); onNotKept(kept); return null }
        checkStop()
        // P2.5a.2: this rig keeps conversations, and the conversation could not be bound to
        // it (bound to another rig meanwhile, or gone). Not a reason to send it unrecorded:
        // the turn stops here, before the model and before any fallback.
        if (!boundToThisRig()) {
            throw ConversationTurnRefusedException(ConversationTurnRefusedException.OTHER_RIG)
        }
        checkStop()
        try {
            client.ensure(conversationRef, title, source, model, reg)
        } catch (e: ConversationGoneException) {
            throw e
        } catch (e: Exception) {
            if (last?.isCanceled() == true) throw java.io.IOException("Canceled", e)
            throw ConversationTurnRefusedException(ConversationTurnRefusedException.STORE_UNAVAILABLE)
        }
        if (last?.isCanceled() == true) throw java.io.IOException("Canceled")
        checkStop()
        return RecordedTurn(conversationRef, userMessageId)
    }

    /**
     * O5: writes a turn the cloud answered to the rig, the user message and then the
     * reply under the id the rig itself would give it. Idempotent: a user message the
     * rig already recorded (a rig attempt that failed before the fallback) is a replay.
     * Returns whether both are on the rig. Never throws: the answer is already on screen
     * and saved on the phone.
     */
    fun recordCloudTurn(
        client: ConversationClient,
        conversationRef: String?,
        userMessageId: String,
        userText: String,
        reply: String,
        title: String,
        source: String,
        model: String,
        boundToThisRig: () -> Boolean = { true },
        onGone: () -> Unit = {},
        stillWritable: () -> Boolean = { true },
        // U5-V5c: the rig stored the reply as new, so its copy is this answer and not its own.
        onReplyStored: () -> Unit = {},
    ): Boolean {
        if (conversationRef == null || userText.isBlank() || reply.isBlank()) return false
        return try {
            // U1-S3c (P2.3 on #2629, rev. 2): a conversation deleted on the rig sends nothing,
            // checked before each request, so a mark that lands meanwhile stops the rest.
            if (!stillWritable()) return false
            if (client.availability() != ConversationClient.Availability.AVAILABLE) return false
            if (!stillWritable() || !boundToThisRig()) return false
            // P2.3 rev. 3: a mark that lands while the binding is read stops the writeback too.
            if (!stillWritable()) return false
            client.ensure(conversationRef, title, source, model)
            if (!stillWritable()) return false
            client.append(conversationRef, userMessageId, "user", userText)
            if (!stillWritable()) return false
            if (client.append(conversationRef, ConversationClient.replyMessageId(userMessageId), "assistant", reply)) runCatching { onReplyStored() }
            true
        } catch (e: dk.ternedal.modelrig.net.ConversationGoneException) {
            // U1-S3c (P2.3 on #2629): the rig answered 410; the caller marks the conversation
            // only when the authority's own read confirms it (P2.1 rev. 2).
            if (e.fromRig && client.confirmGone(conversationRef)) runCatching { onGone() }
            false
        } catch (_: Exception) {
            false
        }
    }
}
