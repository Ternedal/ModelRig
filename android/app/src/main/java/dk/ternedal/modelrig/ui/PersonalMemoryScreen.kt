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
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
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
    BoundPersonalMemoryContent(base, token, api, onBack)
}

/** The state is acquired only when this composition commits, and released when it is disposed. */
@Composable
internal fun BoundPersonalMemoryContent(
    base: String,
    token: String,
    api: PersonalMemoryApi?,
    onBack: () -> Unit,
    desk: PersonalMemoryDesk = PersonalMemoryDesk.app,
) {
    var state by remember(desk, base, token, api) { mutableStateOf<PersonalMemoryState?>(null) }
    KeepOutOfScreenshots()
    DisposableEffect(desk, base, token, api) {
        val acquired = desk.acquire(base, token, api)
        state = acquired
        acquired.go { arrive() }
        onDispose { acquired.leave() }
    }
    state?.let { PersonalMemoryView(it, onBack) }
}

/** A screen with an explicitly supplied state (also used by the UI tests). */
@Composable
internal fun PersonalMemoryContent(
    api: PersonalMemoryApi?,
    onBack: () -> Unit,
    io: CoroutineDispatcher = Dispatchers.IO,
    state: PersonalMemoryState = remember { PersonalMemoryState(io) },
) {
    DisposableEffect(state) {
        state.enter(api)
        state.go { arrive() }
        onDispose { state.leave() }
    }
    KeepOutOfScreenshots()
    PersonalMemoryView(state, onBack)
}

@Composable
private fun PersonalMemoryView(state: PersonalMemoryState, onBack: () -> Unit) {
    // Render and acknowledge the same concrete rows, including the current change result.
    val messages = state.messages()
    val visit = state.visit
    SideEffect { state.saw(messages.mapNotNull { it.outcome }, visit) }

    state.forgetting?.let { item ->
        AlertDialog(
            onDismissRequest = { state.keep() },
            properties = DialogProperties(securePolicy = SecureFlagPolicy.SecureOn), // a window of its own
            title = { Text(PersonalMemoryText.FORGET_TITLE) },
            text = { Text("“${item.value.take(200)}${if (item.value.length > 200) "…" else ""}”\n\n${PersonalMemoryText.FORGET_BODY}") },
            confirmButton = {
                TextButton(enabled = !state.busy, onClick = { state.go { forget() } }) {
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
            onMenu = { state.go { reload() } },
            menuIcon = R.drawable.ic_kaliv_retry,
        )
        KnowledgeIntroNote(Modifier.padding(bottom = 13.dp), text = PersonalMemoryText.INTRO)
        messages.forEach { Said(it.text, if (it.danger) KalivTheme.colors.danger else KalivTheme.colors.textSoft) }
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
                MemoryCard(item, state, onSave = { state.go { save() } })
                Spacer(Modifier.height(11.dp))
            }
            if (state.next.isNotEmpty()) {
                item {
                    TextButton(enabled = !state.busy, onClick = { state.go { more() } }) {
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
