package dk.ternedal.modelrig.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue

/**
 * What is not sent yet, and how it was going to be sent. The chat is taken down while another screen
 * is shown, so this is kept above the screens: one goes to Indstillinger to allow something for the
 * question one is writing (P2.3 on #2820).
 *
 * A chat has one and keeps it: beside a list the chat that is left lives a moment longer than the
 * choice of another, and what it still writes goes to its own, which nobody reads (P2.3 on #2824).
 *
 * It belongs to the conversation it was written in. Another conversation does not get it, and a new
 * one does not either. The one exception is "Fortsæt" on the start screen (#2788): what was written
 * there has no conversation yet, and is taken along to the one that is chosen.
 *
 * It is also written to somebody. If that source is gone, or the conversation has another, the draft
 * is [held]: it is not sent to the other one before the user has said so.
 */
internal class ChatDraft {
    private var written by mutableStateOf("")
    private var attached by mutableStateOf<String?>(null)

    var text: String
        get() = written
        set(value) { written = value; if (isEmpty) held = false }
    var picture: String?
        get() = attached
        set(value) { attached = value; if (isEmpty) held = false }
    var documents by mutableStateOf(false)
    var documentSource by mutableStateOf<String?>(null)

    /** The source was changed under it, by something else than a choice of source. */
    var held by mutableStateOf(false)
        private set

    private val isEmpty get() = written.isEmpty() && attached == null

    /** How the chat was left. [mode] and [model] are null when its conversation was not on screen yet. */
    private class Left(val conversation: Long?, val mode: String?, val model: String?)
    private var left: Left? = null

    // Chosen in another screen. A choice is a choice also when it is what was stored already.
    private var chosenMode: String? = null
    private var chosenModel: String? = null

    fun leave(conversation: Long?, mode: String?, model: String?) {
        left = Left(conversation, mode, model)
        if (mode != null) chosen() // otherwise it has not been used yet, and still counts
    }

    /** What was chosen in another screen is in the chat now. */
    fun chosen() {
        chosenMode = null
        chosenModel = null
    }

    /** The source and the model of a saved conversation, unless something was chosen for it since. */
    fun over(saved: Pair<String, String>): Pair<String, String> = (chosenMode ?: saved.first) to (chosenModel ?: saved.second)

    fun choose(mode: String) { chosenMode = mode; release() }
    fun chooseModel(model: String) { chosenModel = model }

    fun hold() { held = !isEmpty }
    fun release() { held = false }

    fun clear() {
        left = null
        chosen()
        text = ""
        picture = null
        documents = false
        documentSource = null
    }

    /** Taken along from the start screen; the documents are the new conversation's own. */
    fun carry() { documentSource = null }

    /**
     * Its conversation is gone without the user's doing. What is written goes on as the start of a
     * new one, to the one it was written for ([leave] first); where that is not known, or not there
     * any more, it is asked before it is sent. The document filter was the old conversation's.
     */
    fun goOn(): ChatDraft = ChatDraft().also { new ->
        new.text = text
        new.picture = picture
        new.documents = documents
        new.held = held
        new.left = Left(null, left?.mode, left?.model)
        if (left?.mode == null) new.hold()
    }

    /** True when the chat comes back to the conversation it was left in, and as it was left. */
    fun returnTo(conversation: Long?): Boolean {
        if (left != null && left?.conversation != conversation) clear()
        return left?.mode != null
    }

    fun mode(storedMode: String, hasRig: Boolean, hasCloud: Boolean): String {
        val wanted = chosenMode ?: left?.mode ?: storedMode
        val mode = when {
            hasRig && hasCloud -> wanted
            hasCloud -> "cloud"
            else -> "rig"
        }
        if (mode == "cloud") documents = false
        if (mode != wanted) hold()
        return mode
    }

    fun model(storedModel: String): String = chosenModel ?: left?.model ?: storedModel
}
