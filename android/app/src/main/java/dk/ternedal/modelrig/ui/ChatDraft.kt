package dk.ternedal.modelrig.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue

/**
 * What is not sent yet, and how it was going to be sent. The chat is taken down while another screen
 * is shown, so this is kept above the screens: one goes to Indstillinger to allow something for the
 * question one is writing (P2.3 on #2820). It is for the conversation it was written in; choosing
 * another one in Samtaler clears it, as before.
 */
internal class ChatDraft {
    var text by mutableStateOf("")
    var picture by mutableStateOf<String?>(null)
    var documents by mutableStateOf(false)
    var documentSource by mutableStateOf<String?>(null)

    /** The source and the model as the chat was left, and what was stored then. */
    private class Left(val conversation: Long?, val mode: String, val storedMode: String, val model: String, val storedModel: String)
    private var left: Left? = null

    fun leave(conversation: Long?, mode: String, storedMode: String, model: String, storedModel: String) {
        left = Left(conversation, mode, storedMode, model, storedModel)
    }

    fun clear() {
        left = null
        text = ""
        picture = null
        documents = false
        documentSource = null
    }

    /** True when the chat comes back to the conversation it was left in. Anything else starts afresh. */
    fun returnTo(conversation: Long?): Boolean {
        if (left != null && left?.conversation != conversation) clear()
        return left != null
    }

    /** As it was left, unless another was chosen meanwhile, or what it needs is gone. */
    fun mode(storedMode: String, hasRig: Boolean, hasCloud: Boolean): String {
        val wanted = left?.takeIf { it.storedMode == storedMode }?.mode ?: storedMode
        val mode = when {
            hasRig && hasCloud -> wanted
            hasCloud -> "cloud"
            else -> "rig"
        }
        if (mode == "cloud") documents = false
        return mode
    }

    fun model(storedModel: String): String = left?.takeIf { it.storedModel == storedModel }?.model ?: storedModel
}
