package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationClient
import dk.ternedal.modelrig.net.ConversationTurnRefusedException
import okhttp3.Call

/**
 * U1-S3: one plain rig chat turn, the same for send and retry (ChatGPT P2.3/P2.5 on #2610).
 * The screen supplies the pinned rig, the history and the callbacks; this decides, in order:
 *
 * 1. a conversation bound to another rig is not sent here at all -- not its history, not
 *    to the model, not to the cloud (P2.5a); the check reads the local binding only, so it
 *    holds whether this rig keeps conversations or not;
 * 2. whether the rig records the turn (O6, [ConversationRecording.forRigTurn]);
 * 3. the rig chat, with the opt-in cloud fallback ([CloudFallbackPolicy]).
 *
 * Stop is sticky for the whole turn ([Stop]): a call registered after it is cancelled before
 * it is sent, and the gaps between calls are checked, so nothing goes out after Stop (P2.5b).
 */
object RecordedRigTurn {

    /** Stop for one turn. Once stopped, every call registered is cancelled at once. */
    class Stop {
        @Volatile
        var stopped: Boolean = false
            private set
        private var current: Call? = null

        fun register(call: Call) {
            synchronized(this) {
                current = call
                if (stopped) call.cancel()
            }
        }

        fun stop() {
            synchronized(this) {
                stopped = true
                current?.cancel()
            }
        }

        fun check() {
            if (stopped) throw java.io.IOException("Canceled")
        }
    }

    /**
     * The conversation's own binding, read before anything is sent. [boundRigKey] is the rig
     * it is bound to (null: unbound); [rigKey] the rig this turn talks to (null: unpaired).
     */
    fun checkBinding(boundRigKey: String?, rigKey: String?) {
        if (boundRigKey != null && boundRigKey != rigKey) {
            throw ConversationTurnRefusedException(ConversationTurnRefusedException.OTHER_RIG)
        }
    }

    /**
     * Runs the turn. Returns true when the cloud answered (the fallback). [chat] sends the rig
     * chat with the record it is given (null: unrecorded); [cloud] is the fallback, or null
     * without a cloud key.
     */
    fun run(
        conversations: ConversationClient,
        conversationRef: String?,
        userMessageId: String,
        userText: String,
        model: String,
        rigKey: String?,
        boundRigKey: () -> String?,
        bind: () -> Boolean,
        stop: Stop,
        optedIn: () -> Boolean,
        chat: (record: dk.ternedal.modelrig.net.RecordedTurn?, register: (Call) -> Unit, onEmit: () -> Unit) -> Unit,
        cloud: ((register: (Call) -> Unit) -> Unit)?,
        checkpoint: (String) -> Unit = {},
    ): Boolean {
        stop.check()
        checkBinding(boundRigKey(), rigKey)
        val recorded = ConversationRecording.forRigTurn(
            conversations, conversationRef, userMessageId, userText, title = userText, source = "rig", model = model,
            boundToThisRig = { checkpoint("bind"); rigKey != null && bind() },
            register = stop::register,
            stopped = { stop.stopped },
        )
        checkpoint("before-chat")
        stop.check()
        return CloudFallbackPolicy.runLocalFirst(
            hasCloudKey = cloud != null,
            optedIn = optedIn,
            register = stop::register,
            rig = { register, onEmit -> chat(recorded, register, onEmit) },
            cloud = { register -> cloud!!.invoke(register) },
        )
    }
}
