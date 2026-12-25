package dk.ternedal.modelrig.ui

import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.InterceptPlatformTextInput
import androidx.compose.ui.platform.PlatformTextInputInterceptor
import androidx.compose.ui.platform.PlatformTextInputMethodRequest
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.SecureFlagPolicy
import dk.ternedal.modelrig.R
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.logic.PersonalMemoryText
import dk.ternedal.modelrig.net.MemoryAnswer
import dk.ternedal.modelrig.net.MemoryPage
import dk.ternedal.modelrig.net.MemoryProblem
import dk.ternedal.modelrig.net.PersonalMemoryApi
import dk.ternedal.modelrig.net.PersonalMemoryClient
import dk.ternedal.modelrig.net.RememberedItem
import dk.ternedal.modelrig.ui.chat.ConversationsTopBar
import dk.ternedal.modelrig.ui.chat.KnowledgeIntroNote
import dk.ternedal.modelrig.ui.components.kalivScreenInsets
import dk.ternedal.modelrig.ui.theme.KalivTheme
import dk.ternedal.modelrig.ui.theme.KalivTokens
import dk.ternedal.modelrig.ui.theme.KalivType
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Hukommelse (U2-M1c-3): what Kaliv remembers on the rig, and correcting or forgetting it. */
@Composable
fun PersonalMemoryScreen(store: TokenStore, onBack: () -> Unit) {
    // One rig for as long as the screen is open: a change goes to the rig the memory was read from.
    val base = remember { store.baseUrl.orEmpty() }
    val token = remember { store.token.orEmpty() }
    val api = remember { if (base.isEmpty()) null else PersonalMemoryClient(base, token) }
    PersonalMemoryContent(api, onBack, changes = remember { PersonalMemoryChanges.at(base) }, by = token)
}

/** What the screen holds. In memory only: nothing here is saved on the phone. */
internal class PersonalMemoryState(
    private val api: PersonalMemoryApi?,
    private val io: CoroutineDispatcher,
    private val changes: PersonalMemoryChanges = PersonalMemoryChanges(),
    private val by: String = "",
) {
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
    /** A change is at the rig, perhaps from before the screen was opened, and this waits for it. */
    var waiting by mutableStateOf(false)
        private set
    /** What is shown can be from before a change that nobody knows the end of. */
    val unsettled get() = changes.unsettled && items.isNotEmpty()
    var notice by mutableStateOf<String?>(null)
        private set
    var error by mutableStateOf<String?>(null)
        private set
    var editing by mutableStateOf<RememberedItem?>(null)
        private set
    var draft by mutableStateOf("")
        private set
    var forgetting by mutableStateOf<RememberedItem?>(null)
        private set

    // Asked in every way in, not only shown on the buttons: a tap can have been on its way since
    // before the list was cleared, and must not bring a memory back.
    fun edit(item: RememberedItem) {
        if (busy || item !in items || !item.canCorrect) return
        editing = item
        draft = item.value
    }

    fun write(text: String) {
        if (!busy && editing != null) draft = text
    }

    fun askToForget(item: RememberedItem) {
        if (!busy && item in items && item.canForget) forgetting = item
    }

    fun keep() {
        if (!busy) forgetting = null
    }

    fun cancelEditing() {
        if (!busy) stopEditing()
    }

    private fun stopEditing() {
        editing = null
        draft = ""
    }

    suspend fun reload() = alone {
        notice = null
        first()
        // The screen was left with a change, and this is the first to hear what came of it.
        changes.untold(by)?.let {
            notice = PersonalMemoryText.LAST + when {
                it is MemoryAnswer.No -> PersonalMemoryText.of(it.problem, changing = true)
                (it as MemoryAnswer.Ok).value is RememberedItem -> PersonalMemoryText.CORRECTED
                else -> PersonalMemoryText.FORGOTTEN
            }
        }
    }

    suspend fun more() = alone {
        if (next.isNotEmpty()) when (val page = read(next)) {
            is MemoryAnswer.Ok -> {
                items = (items + page.value.items).distinctBy { it.id }
                next = page.value.nextCursor
                error = null
                if (loaded && next.isEmpty()) changes.seen(items)
            }
            is MemoryAnswer.No -> failed(page.problem, changing = false)
        }
    }

    suspend fun save() = alone {
        val item = editing ?: return@alone
        val text = draft.trim()
        if (!PersonalMemoryText.canSave(item.value, text)) return@alone
        when (val done = change(item) { it.correct(item, text) }) {
            is MemoryAnswer.Ok -> {
                items = listOf(done.value) + items.filter { it.id != item.id && it.id != done.value.id }
                stopEditing()
                succeeded(PersonalMemoryText.CORRECTED)
            }
            is MemoryAnswer.No -> changeFailed(done.problem)
        }
    }

    suspend fun forget() = alone {
        val item = forgetting ?: return@alone
        val done = change(item) { it.forget(item) }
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
        when (val page = read("")) {
            is MemoryAnswer.Ok -> {
                items = page.value.items
                next = page.value.nextCursor
                loaded = true
                if (next.isEmpty()) changes.seen(items)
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
            // No longer this phone's to see.
            MemoryProblem.OFF, MemoryProblem.NO_GRANT, MemoryProblem.UNPAIRED, MemoryProblem.DONE_ACCESS_ENDED -> {
                items = emptyList()
                next = ""
                loaded = false
                stale = false
                forgetting = null
                stopEditing()
            }
            else -> Unit
        }
    }

    private fun succeeded(text: String) {
        error = null
        notice = text
    }

    /** Not before a change that is at the rig is over: the list could be from before it. */
    private suspend fun read(cursor: String): MemoryAnswer<MemoryPage> {
        try { changes.free { waiting = true } } finally { waiting = false }
        return withContext(io) { api!!.page(cursor) }
    }

    private suspend fun <T> change(item: RememberedItem, what: (PersonalMemoryApi) -> MemoryAnswer<T>): MemoryAnswer<T> =
        try { changes.make(item, by, io, { waiting = true }) { what(api!!) } } finally { waiting = false }

    /** One thing at a time, so an answer never lands on a list that another one has replaced. */
    private suspend fun alone(what: suspend () -> Unit) {
        if (busy) return
        if (api == null) {
            error = PersonalMemoryText.NO_RIG
            return
        }
        busy = true
        try {
            what()
        } finally {
            busy = false
        }
    }
}

@Composable
internal fun PersonalMemoryContent(
    api: PersonalMemoryApi?,
    onBack: () -> Unit,
    io: CoroutineDispatcher = Dispatchers.IO,
    changes: PersonalMemoryChanges = remember { PersonalMemoryChanges() },
    by: String = "",
) {
    val scope = rememberCoroutineScope()
    val state = remember { PersonalMemoryState(api, io, changes, by) }
    LaunchedEffect(Unit) { state.reload() }
    KeepOutOfScreenshots()

    state.forgetting?.let { item ->
        AlertDialog(
            onDismissRequest = { state.keep() },
            properties = DialogProperties(securePolicy = SecureFlagPolicy.SecureOn), // a window of its own
            title = { Text(PersonalMemoryText.FORGET_TITLE) },
            text = { Text("“${item.value.take(200)}${if (item.value.length > 200) "…" else ""}”\n\n${PersonalMemoryText.FORGET_BODY}") },
            confirmButton = {
                TextButton(enabled = !state.busy, onClick = { scope.launch { state.forget() } }) {
                    Text(PersonalMemoryText.FORGET, color = KalivTheme.colors.danger)
                }
            },
            dismissButton = {
                TextButton(enabled = !state.busy, onClick = { state.keep() }) { Text(PersonalMemoryText.KEEP) }
            },
        )
    }

    Column(Modifier.fillMaxSize().background(KalivTheme.colors.background).kalivScreenInsets().imePadding()) {
        ConversationsTopBar(
            title = PersonalMemoryText.TITLE,
            onBack = onBack,
            onMenu = { scope.launch { state.reload() } },
            menuIcon = R.drawable.ic_kaliv_retry,
        )
        KnowledgeIntroNote(Modifier.padding(bottom = 13.dp), text = PersonalMemoryText.INTRO)
        state.error?.let { Said(it, KalivTheme.colors.danger) }
        state.notice?.let { Said(it, KalivTheme.colors.textSoft) }
        if (state.waiting) Said(PersonalMemoryText.WAITING, KalivTheme.colors.textSoft)
        else if (state.busy && !state.loaded) Said(PersonalMemoryText.LOADING, KalivTheme.colors.textSoft)
        if (state.stale) Said(PersonalMemoryText.STALE, KalivTheme.colors.textSoft)
        else if (state.unsettled) Said(PersonalMemoryText.UNSETTLED, KalivTheme.colors.textSoft)
        LazyColumn(Modifier.weight(1f).padding(horizontal = 15.dp)) {
            if (state.loaded && state.items.isEmpty()) {
                item {
                    Text(
                        PersonalMemoryText.EMPTY,
                        style = TextStyle(fontFamily = KalivType.Inter, fontSize = 14.5.sp),
                        color = KalivTheme.colors.textMuted,
                    )
                }
            }
            items(state.items, key = { it.id }) { item ->
                MemoryCard(item, state, onSave = { scope.launch { state.save() } })
                Spacer(Modifier.height(11.dp))
            }
            if (state.next.isNotEmpty()) {
                item {
                    TextButton(enabled = !state.busy, onClick = { scope.launch { state.more() } }) {
                        Text(PersonalMemoryText.MORE, color = KalivTheme.colors.signal)
                    }
                }
            }
            item { Spacer(Modifier.height(24.dp)) }
        }
    }
}

@Composable
private fun Said(text: String, color: androidx.compose.ui.graphics.Color) = Text(
    text,
    style = TextStyle(fontFamily = KalivType.Inter, fontSize = 13.5.sp),
    color = color,
    modifier = Modifier.padding(horizontal = 15.dp).padding(bottom = 11.dp).semantics { liveRegion = LiveRegionMode.Polite },
)

@Composable
private fun MemoryCard(item: RememberedItem, state: PersonalMemoryState, onSave: () -> Unit) {
    val shape = RoundedCornerShape(KalivTokens.Radius.card)
    val small = TextStyle(fontFamily = KalivType.Inter, fontSize = 13.sp)
    Column(
        Modifier
            .fillMaxWidth()
            .background(KalivTheme.colors.surface, shape)
            .border(KalivTokens.Layout.hairline, KalivTheme.colors.hairline, shape)
            .padding(start = 16.dp, end = 16.dp, top = 15.dp, bottom = 5.dp),
    ) {
        PersonalMemoryText.about(item)?.let { Text(it, style = small, color = KalivTheme.colors.textMuted) }
        if (state.editing?.id == item.id) {
            val length = PersonalMemoryText.length(state.draft)
            AskKeyboardNotToLearn {
                OutlinedTextField(
                    value = state.draft,
                    onValueChange = { state.write(it) },
                    enabled = !state.busy,
                    isError = length > PersonalMemoryText.MAX,
                    label = { Text("Ny tekst") },
                    modifier = Modifier.fillMaxWidth(),
                )
            }
            if (length > PersonalMemoryText.MAX) {
                Text("$length af ${PersonalMemoryText.MAX} tegn", style = small, color = KalivTheme.colors.danger)
            }
            Text("${PersonalMemoryText.CORRECT_NOTE} ${PersonalMemoryText.KEYBOARD_NOTE}", style = small, color = KalivTheme.colors.textMuted, modifier = Modifier.padding(top = 6.dp))
            Row {
                TextButton(enabled = !state.busy, onClick = { state.cancelEditing() }) { Text(PersonalMemoryText.CANCEL) }
                TextButton(enabled = !state.busy && PersonalMemoryText.canSave(item.value, state.draft), onClick = onSave) {
                    Text(PersonalMemoryText.SAVE)
                }
            }
            return@Column
        }
        Text(
            item.value,
            style = TextStyle(fontFamily = KalivType.Inter, fontSize = 15.5.sp, lineHeight = 22.sp),
            color = KalivTheme.colors.textHigh,
        )
        Spacer(Modifier.height(4.dp))
        Text("Husket " + rememberedAt(item.createdAt), style = small, color = KalivTheme.colors.caps)
        PersonalMemoryText.notUsed(item, System.currentTimeMillis() / 1000.0)?.let {
            Text(it, style = small, color = KalivTheme.colors.textMuted)
        }
        if (!item.canCorrect && !item.canForget) {
            Text(PersonalMemoryText.LOCKED, style = small, color = KalivTheme.colors.textMuted, modifier = Modifier.padding(bottom = 10.dp))
        } else {
            Row {
                if (item.canCorrect) TextButton(enabled = !state.busy, onClick = { state.edit(item) }) { Text(PersonalMemoryText.CORRECT) }
                if (item.canForget) {
                    TextButton(enabled = !state.busy, onClick = { state.askToForget(item) }) {
                        Text(PersonalMemoryText.FORGET, color = KalivTheme.colors.danger)
                    }
                }
            }
        }
    }
}

/** No picture of the memories in the list of recent apps, in screenshots or in a recording. */
@Composable
private fun KeepOutOfScreenshots() {
    val window = LocalActivity.current?.window
    DisposableEffect(window) {
        val flag = WindowManager.LayoutParams.FLAG_SECURE
        val mine = window != null && window.attributes.flags and flag == 0
        if (mine) window?.addFlags(flag)
        onDispose { if (mine) window?.clearFlags(flag) }
    }
}

/** Asks the keyboard not to remember what is written; it is the keyboard that decides. */
@OptIn(ExperimentalComposeUiApi::class)
@Composable
private fun AskKeyboardNotToLearn(field: @Composable () -> Unit) {
    val asking = remember {
        PlatformTextInputInterceptor { request, next ->
            next.startInputMethod(
                PlatformTextInputMethodRequest { info ->
                    request.createInputConnection(info).also {
                        info.imeOptions = info.imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
                    }
                },
            )
        }
    }
    InterceptPlatformTextInput(asking, field)
}

private fun rememberedAt(seconds: Double): String =
    SimpleDateFormat("d/M yyyy HH:mm", Locale("da", "DK")).format(Date((seconds * 1000).toLong()))
