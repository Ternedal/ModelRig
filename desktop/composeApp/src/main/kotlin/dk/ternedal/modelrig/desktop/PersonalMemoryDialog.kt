package dk.ternedal.modelrig.desktop

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dk.ternedal.modelrig.desktop.net.MemoryAnswer
import dk.ternedal.modelrig.desktop.net.MemoryProblem
import dk.ternedal.modelrig.desktop.net.PersonalMemoryApi
import dk.ternedal.modelrig.desktop.net.RememberedItem
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/** What the screen holds. In memory only: nothing here is saved on this pc. */
internal class PersonalMemoryState(private val api: PersonalMemoryApi, private val io: CoroutineDispatcher) {
    var items by mutableStateOf<List<RememberedItem>>(emptyList())
        private set
    var next by mutableStateOf("")
        private set
    /** The rig's own word on the whole list: only then may an empty one be called empty. */
    var loaded by mutableStateOf(false)
        private set
    /** What is shown was read before something that may have changed it, or could not be read again. */
    var stale by mutableStateOf(false)
        private set
    var busy by mutableStateOf(false)
        private set
    /** A change is under way, or it is being found out what came of it: the window may not be closed. */
    var changing by mutableStateOf(false)
        private set
    /** The pc has another address or pairing now: nothing more is shown, asked or taken in here. */
    var over by mutableStateOf(false)
        private set
    var notice by mutableStateOf<String?>(null)
        private set
    var error by mutableStateOf<String?>(null)
        private set
    var editing by mutableStateOf<RememberedItem?>(null)
        private set
    var draft by mutableStateOf("")
    var forgetting by mutableStateOf<RememberedItem?>(null)

    /** For good, also if the old address or pairing comes back. A change already sent is still waited for. */
    fun giveUp() {
        if (over) return
        over = true
        clear()
        notice = null
        error = PersonalMemoryText.REBOUND
        if (changing) notice = PersonalMemoryText.MAYBE_CHANGED // its answer is not taken in
    }

    fun edit(item: RememberedItem) {
        if (busy || over) return
        editing = item
        draft = item.value
    }

    fun stopEditing() {
        editing = null
        draft = ""
    }

    suspend fun reload() = alone {
        notice = null
        first()
    }

    suspend fun more() = alone {
        if (next.isNotEmpty()) when (val page = ask { it.page(next) }) {
            is MemoryAnswer.Ok -> {
                items = (items + page.value.items).distinctBy { it.id }
                next = page.value.nextCursor
                error = null
            }
            is MemoryAnswer.No -> failed(page.problem, changing = false)
        }
    }

    suspend fun save() = alone(change = true) {
        val item = editing ?: return@alone
        if (!PersonalMemoryText.canSave(item.value, draft)) return@alone
        when (val done = ask { it.correct(item, draft.trim()) }) {
            is MemoryAnswer.Ok -> {
                items = listOf(done.value) + items.filter { it.id != item.id && it.id != done.value.id }
                stopEditing()
                succeeded(PersonalMemoryText.CORRECTED)
            }
            is MemoryAnswer.No -> changeFailed(done.problem)
        }
    }

    suspend fun forget() = alone(change = true) {
        val item = forgetting ?: return@alone
        val done = ask { it.forget(item) }
        forgetting = null
        when (done) {
            is MemoryAnswer.Ok -> {
                items = items.filter { it.id != item.id }
                if (editing?.id == item.id) stopEditing()
                succeeded(PersonalMemoryText.FORGOTTEN)
                if (items.isEmpty()) { // the last one shown is not known to be the last one there is
                    first()
                    notice = PersonalMemoryText.FORGOTTEN
                }
            }
            is MemoryAnswer.No -> changeFailed(done.problem)
        }
    }

    private suspend fun first() {
        loaded = false
        next = "" // the next page belongs to the list that is being replaced, also if that fails
        when (val page = ask { it.page("") }) {
            is MemoryAnswer.Ok -> {
                items = page.value.items
                next = page.value.nextCursor
                loaded = true
                stale = false
                error = null
                // What is being corrected may no longer be what the rig has.
                if (editing != null && editing !in items) stopEditing()
            }
            is MemoryAnswer.No -> {
                stale = items.isNotEmpty()
                failed(page.problem, changing = false)
            }
        }
    }

    private suspend fun changeFailed(problem: MemoryProblem) {
        failed(problem, changing = true)
        when (problem) {
            // What is shown may be out of date: look again, and keep saying why.
            MemoryProblem.GONE, MemoryProblem.CHANGED, MemoryProblem.UNKNOWN -> {
                val why = error
                stopEditing()
                error = null
                stale = items.isNotEmpty() // already now, while it is being read again
                first()
                notice = if (loaded) "$why ${PersonalMemoryText.READ_AGAIN}" else why
            }
            else -> Unit // nothing was changed, and what was written is still there to try again
        }
    }

    private fun failed(problem: MemoryProblem, changing: Boolean) {
        notice = null
        error = PersonalMemoryText.of(problem, changing)
        when (problem) {
            // No longer this pc's to see.
            MemoryProblem.OFF, MemoryProblem.NO_GRANT, MemoryProblem.UNPAIRED, MemoryProblem.DONE_ACCESS_ENDED -> {
                clear()
            }
            else -> Unit
        }
    }

    private fun clear() {
        items = emptyList()
        next = ""
        loaded = false
        stale = false
        forgetting = null
        stopEditing()
    }

    private fun succeeded(text: String) {
        error = null
        notice = text
    }

    private object GivenUp : RuntimeException() { private fun readResolve(): Any = GivenUp }

    /** An answer that comes after [giveUp] is nobody's: it goes no further than here. */
    private suspend fun <T> ask(what: (PersonalMemoryApi) -> MemoryAnswer<T>): MemoryAnswer<T> =
        withContext(io) { what(api) }.also { if (over) throw GivenUp }

    /** One thing at a time, so an answer never lands on a list that another one has replaced. */
    private suspend fun alone(change: Boolean = false, what: suspend () -> Unit) {
        if (busy || over) return
        busy = true
        changing = change
        try {
            what()
        } catch (_: GivenUp) {
            // The window is over, and says so.
        } finally {
            busy = false
            changing = false
        }
    }
}

/**
 * Hukommelse (U2-M1c-4): what Kaliv remembers on the rig, and correcting or forgetting it. [api] is
 * one rig for as long as the window is open: a change goes to the rig the memory was read from. When
 * the program has another address or pairing than that, [current] is false, and the window is over.
 */
@Composable
internal fun PersonalMemoryDialog(
    api: PersonalMemoryApi,
    onDismiss: () -> Unit,
    current: Boolean = true,
    io: CoroutineDispatcher = Dispatchers.IO,
) {
    val scope = rememberCoroutineScope()
    val state = remember { PersonalMemoryState(api, io) }
    remember(current) { if (!current) state.giveUp() } // before anything is drawn, not after
    LaunchedEffect(Unit) { state.reload() }

    AlertDialog(
        // A click beside the window never throws away what is being written; "Luk" does.
        onDismissRequest = { if (state.editing == null && !state.busy) onDismiss() },
        title = { Text(PersonalMemoryText.TITLE, fontWeight = FontWeight.SemiBold) },
        text = {
            Column(Modifier.fillMaxWidth()) {
                Text(PersonalMemoryText.INTRO, color = KalivTheme.colors.TextMuted, fontSize = 13.sp)
                Spacer(Modifier.height(10.dp))
                state.error?.let { Said(it, KalivTheme.colors.Danger) }
                state.notice?.let { Said(it, KalivTheme.colors.TextHigh) }
                if (state.stale) Said(PersonalMemoryText.STALE, KalivTheme.colors.TextHigh)
                if (state.changing) Said(PersonalMemoryText.WAITING, KalivTheme.colors.TextMuted)
                else if (state.busy && state.items.isEmpty()) Said(PersonalMemoryText.LOADING, KalivTheme.colors.TextMuted)
                if (state.loaded && state.items.isEmpty()) Said(PersonalMemoryText.EMPTY, KalivTheme.colors.TextMuted)
                LazyColumn(Modifier.heightIn(max = 420.dp)) {
                    items(state.items, key = { it.id }) { item ->
                        MemoryCard(item, state, onSave = { scope.launch { state.save() } })
                        Spacer(Modifier.height(9.dp))
                    }
                    if (state.next.isNotEmpty()) {
                        item {
                            TextButton(enabled = !state.busy, onClick = { scope.launch { state.more() } }) {
                                Text(PersonalMemoryText.MORE)
                            }
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(enabled = !state.changing, onClick = onDismiss) { Text(PersonalMemoryText.CLOSE) } },
        dismissButton = {
            TextButton(enabled = !state.busy && !state.over, onClick = { scope.launch { state.reload() } }) { Text(PersonalMemoryText.RELOAD) }
        },
    )

    state.forgetting?.let { item ->
        AlertDialog(
            onDismissRequest = { if (!state.busy) state.forgetting = null },
            title = { Text(PersonalMemoryText.FORGET_TITLE) },
            text = { Text("“${item.value.take(200)}${if (item.value.length > 200) "…" else ""}”\n\n${PersonalMemoryText.FORGET_BODY}") },
            confirmButton = {
                TextButton(enabled = !state.busy, onClick = { scope.launch { state.forget() } }) {
                    Text(PersonalMemoryText.FORGET, color = KalivTheme.colors.Danger)
                }
            },
            dismissButton = {
                TextButton(enabled = !state.busy, onClick = { state.forgetting = null }) { Text(PersonalMemoryText.KEEP) }
            },
        )
    }
}

@Composable
private fun Said(text: String, color: Color) = Text(
    text, color = color, fontSize = 13.sp,
    modifier = Modifier.padding(bottom = 9.dp).semantics { liveRegion = LiveRegionMode.Polite },
)

@Composable
private fun MemoryCard(item: RememberedItem, state: PersonalMemoryState, onSave: () -> Unit) {
    val c = KalivTheme.colors
    val shape = RoundedCornerShape(10.dp)
    Column(
        Modifier.fillMaxWidth().background(c.Surface, shape).border(1.dp, c.Border, shape)
            .padding(start = 14.dp, end = 14.dp, top = 11.dp, bottom = 4.dp),
    ) {
        PersonalMemoryText.about(item)?.let { Text(it, fontSize = 12.sp, color = c.TextMuted) }
        if (state.editing?.id == item.id) {
            val length = PersonalMemoryText.length(state.draft)
            OutlinedTextField(
                value = state.draft,
                onValueChange = { state.draft = it },
                enabled = !state.busy,
                isError = length > PersonalMemoryText.MAX,
                label = { Text("Ny tekst") },
                modifier = Modifier.fillMaxWidth(),
            )
            if (length > PersonalMemoryText.MAX) Text("$length af ${PersonalMemoryText.MAX} tegn", fontSize = 12.sp, color = c.Danger)
            Text(PersonalMemoryText.CORRECT_NOTE, fontSize = 12.sp, color = c.TextMuted, modifier = Modifier.padding(top = 5.dp))
            Row {
                TextButton(enabled = !state.busy, onClick = { state.stopEditing() }) { Text(PersonalMemoryText.CANCEL) }
                TextButton(enabled = !state.busy && PersonalMemoryText.canSave(item.value, state.draft), onClick = onSave) {
                    Text(PersonalMemoryText.SAVE)
                }
            }
            return@Column
        }
        Text(item.value, fontSize = 14.sp, lineHeight = 20.sp, color = c.TextHigh)
        Spacer(Modifier.height(3.dp))
        Text("Husket " + rememberedAt(item.createdAt), fontSize = 12.sp, color = c.TextMuted)
        PersonalMemoryText.notUsed(item, System.currentTimeMillis() / 1000.0)?.let { Text(it, fontSize = 12.sp, color = c.TextMuted) }
        if (!item.canCorrect && !item.canForget) {
            Text(PersonalMemoryText.LOCKED, fontSize = 12.sp, color = c.TextMuted, modifier = Modifier.padding(bottom = 7.dp))
        } else {
            Row {
                if (item.canCorrect) TextButton(enabled = !state.busy, onClick = { state.edit(item) }) { Text(PersonalMemoryText.CORRECT) }
                if (item.canForget) {
                    TextButton(enabled = !state.busy, onClick = { state.forgetting = item }) {
                        Text(PersonalMemoryText.FORGET, color = c.Danger)
                    }
                }
            }
        }
    }
}

private fun rememberedAt(seconds: Double): String =
    DateTimeFormatter.ofPattern("d/M yyyy HH:mm").withZone(ZoneId.systemDefault()).format(Instant.ofEpochMilli((seconds * 1000).toLong()))
