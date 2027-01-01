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
 * One rig's tools as that rig last said they are, and the brake for them.
 *
 * It lives as long as the app, not as the dialog that shows it: a brake that is pulled is pulled,
 * also when the dialog is shut in the same second (P2.1 on #2820). Each rig has its own ([of]), so
 * a change on its way to one is not forgotten by looking at another, and neither answers for the
 * other. While a change is on its way nothing is read, so an older answer cannot be shown over it.
 * Used from the main thread alone.
 */
internal class RigTools private constructor(private val url: String, private val scope: CoroutineScope) {
    /** What the rig last said. Kept through a lost connection, and then not [confirmed]. */
    var registry by mutableStateOf<ToolRegistry?>(null)
        private set
    var confirmed by mutableStateOf(false)
        private set
    var error by mutableStateOf<Throwable?>(null)
        private set
    var busy by mutableStateOf(false)
        private set

    /** A change is on its way. A read never holds the brake back, nor does asking how a change ended. */
    var changing by mutableStateOf(false)
        private set

    private var token: String? = null
    private var latest = 0

    /** The dialog is opened: what the rig says now, or what the change under way ends with. */
    fun open() {
        if (!changing) run(change = false) { it.toolsList() }
    }

    /** No question first and no delay: this is a brake. [tool] null is all of them. */
    fun set(enabled: Boolean, tool: String?) {
        if (!changing) run(change = true) { it.setToolsEnabled(enabled, tool) }
    }

    private fun run(change: Boolean, ask: (ModelRigClient) -> ToolRegistry) {
        val mine = ++latest
        val client = ModelRigClient(url, token)
        busy = true
        changing = change
        confirmed = false
        error = null
        scope.launch {
            val answer = withContext(Dispatchers.IO) { runCatching { ask(client) } }
            if (mine != latest) return@launch // a newer question has taken over
            changing = false
            error = answer.exceptionOrNull()
            // No answer to a change says nothing about whether it was made: the rig is asked.
            val now = answer.getOrNull()
                ?: if (change) withContext(Dispatchers.IO) { runCatching { client.toolsList() }.getOrNull() } else null
            if (mine != latest) return@launch
            busy = false
            if (now != null) registry = now
            confirmed = now != null
        }
    }

    companion object {
        private val scope = MainScope()
        private val rigs = mutableMapOf<String, RigTools>()

        fun of(url: String, token: String?): RigTools =
            url.trimEnd('/').let { at -> rigs.getOrPut(at) { RigTools(at, scope) } }.also { it.token = token }
    }
}
