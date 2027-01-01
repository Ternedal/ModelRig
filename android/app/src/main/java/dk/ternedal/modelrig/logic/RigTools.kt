package dk.ternedal.modelrig.logic

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import dk.ternedal.modelrig.net.ModelRigClient
import dk.ternedal.modelrig.net.ToolRegistry
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * The rig's tools as the rig last said they are, and the brake for them.
 *
 * It lives as long as the app, not as the dialog that shows it: a brake that is pulled is pulled,
 * also when the dialog is shut in the same second (P2.1 on #2820). While a change is on its way
 * nothing is read, so an older answer cannot be shown over it. Used from the main thread alone.
 */
internal class RigTools(private val scope: CoroutineScope, private val client: (Rig) -> ModelRigClient) {
    data class Rig(val url: String, val token: String?)

    var registry by mutableStateOf<ToolRegistry?>(null)
        private set
    var error by mutableStateOf<Throwable?>(null)
        private set
    var busy by mutableStateOf(false)
        private set

    private var rig: Rig? = null
    private var latest = 0
    private var changing = false

    /** The dialog is opened: what the rig says now, or what the change under way ends with. */
    fun open(rig: Rig) {
        if (rig == this.rig && changing) return
        this.rig = rig
        registry = null
        run(change = false) { it.toolsList() }
    }

    /** No question first and no delay: this is a brake. [tool] null is all of them. */
    fun set(enabled: Boolean, tool: String?) {
        if (busy) return
        run(change = true) { it.setToolsEnabled(enabled, tool) }
    }

    private fun run(change: Boolean, ask: (ModelRigClient) -> ToolRegistry) {
        val rig = rig ?: return
        val mine = ++latest
        busy = true
        changing = change
        error = null
        scope.launch {
            val answer = withContext(Dispatchers.IO) { runCatching { ask(client(rig)) } }
            // No answer to a change says nothing about whether it was made: the rig is asked.
            val now = answer.getOrNull()
                ?: if (change) withContext(Dispatchers.IO) { runCatching { client(rig).toolsList() }.getOrNull() } else null
            // Another rig, or a newer question, has taken over.
            if (mine != latest) return@launch
            busy = false
            changing = false
            // What was known is kept, and its switches with it, so the brake can be tried again.
            if (now != null) registry = now
            error = answer.exceptionOrNull()
        }
    }

    companion object {
        val shared = RigTools(MainScope()) { ModelRigClient(it.url, it.token) }
    }
}
