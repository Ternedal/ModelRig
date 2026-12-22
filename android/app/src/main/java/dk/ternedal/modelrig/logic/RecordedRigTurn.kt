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

    /** The rig a turn talks to: read once when the turn starts, used for every call of it. */
    class Target(val base: String, val token: String?) {
        val key: String? = ConversationSync.rigKey(token)
        fun client(): dk.ternedal.modelrig.net.ModelRigClient = dk.ternedal.modelrig.net.ModelRigClient(base, token)
        fun conversations(): ConversationClient = ConversationClient(base, token)
    }

    /** A conversation's local binding to a rig (`conversation.rig_key`). */
    sealed interface Binding {
        data object Gone : Binding
        /** U1-S3c: the rig reported the conversation deleted; it is read-only here. */
        data object DeletedOnRig : Binding
        data object Unbound : Binding
        data class Bound(val rigKey: String) : Binding
    }

    /**
     * Nothing of a conversation bound to another rig is sent to [rigKey], nor anything of
     * one that is gone (deleted while the turn ran).
     */
    fun checkBinding(binding: Binding, rigKey: String?) {
        when (binding) {
            Binding.Gone -> throw ConversationTurnRefusedException(ConversationTurnRefusedException.REFUSED)
            Binding.DeletedOnRig -> throw dk.ternedal.modelrig.net.ConversationGoneException(fromRig = false)
            Binding.Unbound -> Unit
            is Binding.Bound -> if (binding.rigKey != rigKey) {
                throw ConversationTurnRefusedException(ConversationTurnRefusedException.OTHER_RIG)
            }
        }
    }

    /**
     * The tools route (P2.5a.1/P2.5b): same pinned [target], same binding and sticky Stop as
     * the plain chat. In cloud mode the rig's reachability is probed first (stop-aware);
     * [call] gets the pinned client and is the only way the route reaches the rig.
     *
     * U1-S3f: the rig records the tool turn (#2628 section 14), as a chat turn: the same
     * preflight (O6: the conversation bound to this rig and created there, source "tools")
     * and the binding again after it. [call] gets the record for the turn's headers (null:
     * the rig keeps no conversations now; the turn is unrecorded, exactly as before). A turn
     * on a cloud model passes the rig too, so it is recorded on the rig only.
     *
     * P2.1 on #2668 (the desktop's retry; the same here): only a recorded turn is protected
     * against running an action twice. A [retry] is sent only with a record, and a first turn
     * without one is marked as never to be sent again ([markNotRepeatable]) before the request,
     * so no later retry can offer it to a rig that records by then and would take it as new. A
     * rig that did not answer the probe gets nothing, and the message stays repeatable. The one
     * probe decides, and Stop and the binding are read last (P2.1b).
     *
     * P2.1 on #2671: a [retry] first asks the database ([mayRepeat]); the id on screen only names
     * the message and is no permission.
     */
    fun <T> tools(
        target: Target,
        conversationRef: String?,
        userMessageId: String,
        userText: String,
        model: String,
        binding: () -> Binding,
        bind: () -> Boolean,
        stop: Stop,
        viaCloud: Boolean,
        unreachable: () -> Exception,
        retry: Boolean = false,
        // Both fail closed: a caller that does not answer for the message sends nothing.
        mayRepeat: () -> Boolean = { false },
        markNotRepeatable: () -> Boolean = { false },
        call: (dk.ternedal.modelrig.net.ModelRigClient, dk.ternedal.modelrig.net.RecordedTurn?) -> T,
    ): T {
        stop.check()
        checkBinding(binding(), target.key)
        // The saved mark decides, whatever id the screen still holds (P2.1 on #2671).
        if (retry && !mayRepeat()) throw dk.ternedal.modelrig.net.ModelRigException("Beskeden kan ikke sendes igen, fordi handlingen måske allerede er udført. Skriv den igen, hvis den skal køres.")
        val client = target.client()
        if (viaCloud) {
            val reachable = client.quickHealth(stop::register)
            stop.check()
            if (!reachable) throw unreachable()
        }
        stop.check()
        checkBinding(binding(), target.key)
        var notKept: dk.ternedal.modelrig.net.ConversationClient.Availability? = null
        val recorded = ConversationRecording.forRigTurn(
            target.conversations(), conversationRef, userMessageId, userText, title = userText, source = "tools", model = model,
            boundToThisRig = { target.key != null && bind() },
            register = stop::register,
            stopped = { stop.stopped },
            onNotKept = { notKept = it },
        )
        stop.check()
        // The binding again after the preflight: a sync may have bound or marked it meanwhile.
        checkBinding(binding(), target.key)
        if (recorded == null) {
            if (retry) throw dk.ternedal.modelrig.net.ModelRigException("Rig'en kan ikke sikre lige nu, at en handling ikke udføres to gange, så beskeden blev ikke sendt igen.")
            if (notKept == dk.ternedal.modelrig.net.ConversationClient.Availability.UNREACHABLE) throw unreachable()
            val marked = markNotRepeatable()
            // Last before the request, whatever happened while the mark was set.
            stop.check()
            checkBinding(binding(), target.key)
            if (!marked) throw dk.ternedal.modelrig.net.ModelRigException("Beskeden kunne ikke opdateres på telefonen, så den blev ikke sendt.")
        }
        return call(client, recorded)
    }

    /**
     * U1-S3d: a document (RAG) turn on the rig. The same binding, preflight (O6: the rig keeps
     * conversations, the conversation is bound to it and exists there) and sticky Stop as the
     * chat turn, recorded as source "rag". There is no cloud route: document chat runs on the
     * rig only, so nothing here can reach the cloud. [call] sends the document turn with the
     * record it is given (null: the rig does not keep conversations now; unrecorded).
     */
    fun rag(
        target: Target,
        conversationRef: String?,
        userMessageId: String,
        userText: String,
        model: String,
        binding: () -> Binding,
        bind: () -> Boolean,
        stop: Stop,
        call: (
            client: dk.ternedal.modelrig.net.ModelRigClient,
            record: dk.ternedal.modelrig.net.RecordedTurn?,
            register: (Call) -> Unit,
        ) -> Unit,
    ) {
        stop.check()
        checkBinding(binding(), target.key)
        val recorded = ConversationRecording.forRigTurn(
            target.conversations(), conversationRef, userMessageId, userText, title = userText, source = "rag", model = model,
            boundToThisRig = { target.key != null && bind() },
            register = stop::register,
            stopped = { stop.stopped },
        )
        stop.check()
        // The binding again after the preflight: a sync may have bound or marked it meanwhile.
        checkBinding(binding(), target.key)
        call(target.client(), recorded, stop::register)
    }

    /**
     * U1-S3e: the preflight of a voice turn (section 15). The binding before and after, and O6
     * (the conversation bound to this rig and created there, as source "rig", which is what
     * a voice conversation is locally). The user's words exist only after the rig's speech
     * recognition, so nothing of them is sent here. [stopped] is the voice turn's own Stop;
     * [register] reaches the probe and the create. Returns the record for the stream, or null
     * while the rig keeps no conversations (the turn is then unrecorded, as before).
     */
    fun prepareVoice(
        target: Target,
        conversationRef: String?,
        userMessageId: String,
        model: String,
        binding: () -> Binding,
        bind: () -> Boolean,
        register: (Call) -> Unit,
        stopped: () -> Boolean,
    ): dk.ternedal.modelrig.net.RecordedTurn? {
        if (stopped()) throw java.io.IOException("Canceled")
        checkBinding(binding(), target.key)
        val recorded = ConversationRecording.forRigTurn(
            target.conversations(), conversationRef, userMessageId, userText = VOICE_PLACEHOLDER,
            title = VOICE_PLACEHOLDER, source = "rig", model = model,
            boundToThisRig = { target.key != null && bind() },
            register = register,
            stopped = stopped,
        )
        if (stopped()) throw java.io.IOException("Canceled")
        // The binding again after the preflight: a sync may have bound or marked it meanwhile.
        checkBinding(binding(), target.key)
        return recorded
    }

    /** The title a voice conversation gets before its words are known (as before this slice). */
    const val VOICE_PLACEHOLDER = "tale"

    /**
     * Runs the turn. Returns true when the cloud answered (the fallback). [chat] sends the rig
     * chat with the record it is given (null: unrecorded); [cloud] is the fallback, or null
     * without a cloud key.
     */
    fun run(
        target: Target,
        conversationRef: String?,
        userMessageId: String,
        userText: String,
        model: String,
        binding: () -> Binding,
        bind: () -> Boolean,
        stop: Stop,
        optedIn: () -> Boolean,
        chat: (
            client: dk.ternedal.modelrig.net.ModelRigClient,
            record: dk.ternedal.modelrig.net.RecordedTurn?,
            register: (Call) -> Unit,
            onEmit: () -> Unit,
        ) -> Unit,
        cloud: ((register: (Call) -> Unit) -> Unit)?,
        checkpoint: (String) -> Unit = {},
    ): Boolean {
        stop.check()
        checkBinding(binding(), target.key)
        val recorded = ConversationRecording.forRigTurn(
            target.conversations(), conversationRef, userMessageId, userText, title = userText, source = "rig", model = model,
            boundToThisRig = { checkpoint("bind"); target.key != null && bind() },
            register = stop::register,
            stopped = { stop.stopped },
        )
        checkpoint("before-chat")
        stop.check()
        // P2.5a.2: the binding again after the preflight -- a sync may have bound the
        // conversation to another rig meanwhile, or it may be gone.
        checkBinding(binding(), target.key)
        return CloudFallbackPolicy.runLocalFirst(
            hasCloudKey = cloud != null,
            optedIn = optedIn,
            register = stop::register,
            rig = { register, onEmit -> chat(target.client(), recorded, register, onEmit) },
            // U1-S3c (P1.1 on #2629, rev. 2): the binding once more just before the fallback
            // -- a sync may have marked the conversation deleted while the rig was asked.
            cloud = { register ->
                stop.check()
                checkBinding(binding(), target.key)
                cloud!!.invoke(register)
            },
        )
    }
}
