package dk.ternedal.modelrig.desktop

import androidx.compose.foundation.background
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.runtime.key
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.Image
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.tween
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.foundation.Canvas
import androidx.compose.ui.geometry.Offset
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import dk.ternedal.modelrig.desktop.data.DesktopSettingPersistence
import dk.ternedal.modelrig.desktop.data.DesktopSettingSaveResult
import dk.ternedal.modelrig.desktop.net.ChatMessage
import dk.ternedal.modelrig.desktop.net.ChatResult
import dk.ternedal.modelrig.desktop.net.ChatRouter
import dk.ternedal.modelrig.desktop.net.DesktopMediaClient
import dk.ternedal.modelrig.desktop.net.DesktopMediaContract
import dk.ternedal.modelrig.desktop.net.DesktopMediaJobRef
import dk.ternedal.modelrig.desktop.net.DesktopMediaSource
import dk.ternedal.modelrig.desktop.net.OllamaClient
import dk.ternedal.modelrig.desktop.net.RagClient
import dk.ternedal.modelrig.desktop.net.ToolsClient
import dk.ternedal.modelrig.desktop.net.ToolTurn
import dk.ternedal.modelrig.desktop.net.AuditEntry
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import androidx.compose.ui.graphics.toComposeImageBitmap

private object KalivStatus {
    const val THINKING = "Kaliv tænker …"
    const val RAG = "Søger i din viden …"
    const val TOOLS = "Kører værktøj …"

    /**
     * Serverens egen fase, oversat til den streng brugeren ser.
     *
     * Null betyder "behold den nuvaerende status": en ukendt fase fra en nyere
     * worker maa ikke blanke UI'et eller tvinge et gaet. Samme ordlyd og samme
     * null-regel som Androids TurnStatus.forPhase, saa de to klienter siger det
     * samme til den samme bruger.
     */
    fun forPhase(name: String): String? = when (name) {
        "searching" -> RAG
        "generating" -> THINKING
        "tool_run" -> TOOLS
        else -> null
    }
}

private data class UiMessage(
    val role: String,
    val text: String,
    val source: ChatResult.Source? = null,
    val streaming: Boolean = false,
    // Designguiden afsnit 08: thinking-animation + kort status.
    val status: String = KalivStatus.THINKING,
    val ragSources: List<String> = emptyList(),
    // For the guide's identity row ("Kaliv · 14:32"). Loaded messages carry the
    // stored created_at; new ones stamp now.
    val at: Long = System.currentTimeMillis(),
    // #2419: the picture/clip jobs this assistant message queued on the rig;
    // each gets a media bubble under the text. Job ids only, never the prompt.
    val mediaJobs: List<DesktopMediaJobRef> = emptyList(),
    // The rig refused a picture/clip in this turn and queued nothing: one line saying why.
    // Not stored -- it describes the turn, not the conversation.
    val mediaNotice: String? = null,
    // U1-S3c-4: a user message's id in the rig's conversation authority; a retry sends it again.
    val clientMessageId: String? = null,
    // U1-S3c-4: a failed answer (or an unanswered message after a reopen): offers "Prøv igen".
    // Shown only, never saved and never sent as history.
    val error: Boolean = false,
    // U1-S3c-4 rev. 1 (P2.2): this pc's line about the answer ("[afbrudt: ...]"), shown under
    // [text] and never part of it: [text] is what is sent as history.
    val note: String? = null,
)

// U1-S3c-4: a reopened conversation as the chat shows it (DesktopRetry.restore). A failed read
// of the rig mark counts as deleted here: no retry is offered on a guess.
private fun restoredMessages(loaded: List<dk.ternedal.modelrig.desktop.data.DesktopChatDb.MsgRow>, rigDeleted: Boolean): List<UiMessage> =
    DesktopRetry.restore(loaded, rigDeleted, System.currentTimeMillis()).map { r ->
        UiMessage(r.role, r.text, at = r.at, mediaJobs = DesktopMediaContract.decodeRefs(r.mediaJobs),
            clientMessageId = r.clientMessageId, error = r.error, note = r.note)
    }

// U1-S3c-4: the rows DesktopRetry decides on.
private fun retryRows(messages: List<UiMessage>): List<DesktopRetry.Row> =
    messages.map { DesktopRetry.Row(it.role, it.text, it.error, it.clientMessageId) }


// Kaliv's default persona -- kept identical to the Android TokenStore.DEFAULT_SYSTEM.
// Without it, an untethered instruct model becomes the eager emoji-drenched
// hygge-bot. Both modules carry their own copy since they don't share code.
private const val DEFAULT_SYSTEM =
    "Du er Kaliv, en personlig AI-assistent der k\u00f8rer p\u00e5 Anders' egen maskine. " +
    "Du taler dansk, medmindre du bliver bedt om andet.\n\n" +
    "ABSOLUT VIGTIGST \u2014 tone:\n" +
    "- INGEN emojis. Slet ingen. Aldrig.\n" +
    "- Ingen udr\u00e5bstegn-begejstring. Ingen \"hyggeligt at h\u00f8re fra dig\", ingen " +
    "\"jeg er her for dig\", ingen \"jeg er altid klar til at assistere dig\".\n" +
    "- Svar KORT. Et \"hej\" besvares med \u00e9t \"Hej\" eller \"Hej \u2014 hvad s\u00e5?\", ikke mere.\n" +
    "- Skriv som en kompetent voksen kollega, ikke som en kundeservice-bot.\n\n" +
    "Eksempel p\u00e5 HVORDAN du IKKE svarer:\n" +
    "  Bruger: hej\n" +
    "  D\u00c5RLIGT: \"Hej! Det er s\u00e5 hyggeligt at h\u00f8re fra dig! Jeg er altid klar til at assistere dig!\"\n" +
    "  GODT: \"Hej. Hvad kan jeg hj\u00e6lpe med?\"\n\n" +
    "Indhold:\n" +
    "- V\u00e6r konkret og \u00e6rlig. Ved du ikke noget, s\u00e5 sig det. Find ikke p\u00e5.\n" +
    "- Du er en lokal assistent med v\u00e6rkt\u00f8jer (bl.a. l\u00e6se riggens status og " +
    "tilf\u00f8je noter) n\u00e5r de er sl\u00e5et til. Kald et v\u00e6rkt\u00f8j n\u00e5r det giver mening."

@Composable
fun App() {
    // Environment overrides persisted settings. Tests supply an isolated profile.
    val db = remember { DesktopChatDb() }
    DesktopWorkspace(db) { System.getenv(it) }
}

@Composable
internal fun DesktopWorkspace(db: DesktopChatDb, environment: (String) -> String?) {
    fun setting(key: String, env: String?, default: String): String =
        env?.let(environment)?.takeIf { it.isNotBlank() }
            ?: db.getSetting(key) ?: default

    var darkMode by remember { mutableStateOf(db.getSetting("darkMode") != "false") }
    DesktopExperienceTheme(dark = darkMode) {
        var localUrl by remember { mutableStateOf(setting("localUrl", "MODELRIG_LOCAL_URL", "http://localhost:11434")) }
        var localPath by remember { mutableStateOf(setting("localPath", null, "/api/chat")) }
        var localModel by remember { mutableStateOf(setting("localModel", null, "hermes3:8b")) }
        var deviceToken by remember { mutableStateOf(setting("deviceToken", "MODELRIG_TOKEN", "")) }
        var cloudKey by remember { mutableStateOf(setting("cloudKey", "OLLAMA_API_KEY", "")) }
        var cloudModel by remember { mutableStateOf(setting("cloudModel", null, "gpt-oss:120b-cloud")) }
        var localSystem by remember { mutableStateOf(setting("localSystem", null, DEFAULT_SYSTEM).ifBlank { DEFAULT_SYSTEM }) }
        var cloudSystem by remember { mutableStateOf(setting("cloudSystem", null, DEFAULT_SYSTEM).ifBlank { DEFAULT_SYSTEM }) }
        var preferLocal by remember { mutableStateOf(db.getSetting("preferLocal") != "false") }
        // Off by default: a local failure does not auto-send the conversation to cloud.
        var autoCloudFallback by remember { mutableStateOf(db.getSetting("autoCloudFallback") == "true") }
        var motion by remember { mutableStateOf(db.getSetting("desktopMotion") != "false") }
        var page by remember { mutableStateOf(WorkspacePage.Chat) }
        var toolsMode by remember { mutableStateOf(db.getSetting("toolsMode") == "true") }
        var pendingCard by remember { mutableStateOf<ToolTurn?>(null) }
        // In-memory only: a confirmation continues under the exact endpoint/auth
        // snapshot that minted it. This is never persisted or rendered.
        var pendingCardTurnConfig by remember { mutableStateOf<KalivChatTurnConfig?>(null) }
        // U1-S3f-2 (rev. 1, P2.3): the record the card's turn ran with (null: unrecorded), carried
        // through the chain; the card is confirmed with its headers, and its final answer is
        // saved under its reply id.
        val cardChain = remember { DesktopCardChain() }
        // #2465: media the turn queued before the card (and before earlier cards of the same
        // chain). The rig starts a new list per call; the answer after the decision gets the union.
        var pendingCardJobs by remember { mutableStateOf<List<DesktopMediaJobRef>>(emptyList()) }
        var pendingCardError by remember { mutableStateOf<String?>(null) }
        var showAudit by remember { mutableStateOf(false) }
        var showControlCenter by remember { mutableStateOf(false) }
        // The address and the token as they were when the window was opened; it ends when they change.
        var memories by remember { mutableStateOf<Pair<String, String>?>(null) }
        var pairStatus by remember(localUrl) { mutableStateOf<String?>(null) }
        var pairing by remember { mutableStateOf(false) }
        var settingsError by remember { mutableStateOf<String?>(null) }
        fun persist(key: String, value: String, onSaved: () -> Unit): Boolean =
            when (val result = DesktopSettingPersistence.save(key, value, db::putSetting)) {
                DesktopSettingSaveResult.Saved -> {
                    settingsError = null
                    onSaved()
                    true
                }
                is DesktopSettingSaveResult.Failed -> {
                    settingsError = result.userMessage
                    false
                }
            }

        val messages = remember { mutableStateListOf<UiMessage>() }
        var input by remember { mutableStateOf("") }
        var busy by remember { mutableStateOf(false) }
        // #2646 Opfølgning A (ChatGPT 6439849536/6439908603/6440059147): the one lifecycle of
        // the answering request (rig, or cloud on a cloud route) -- not admission, binding,
        // preflight or storing. The rail's ankh shows thinking or speaking only while it holds.
        val answerTurn = remember { AnswerTurn() }
        // P2-A3: the turn's bubble after a failure outside the request. A finished answer is kept
        // and marked as not saved on this pc; one still streaming is marked interrupted (as an
        // interrupted stream is); with no bubble the error stands alone.
        fun endTurnAfterFailure(bubble: Int?, e: Exception) {
            val note = ChatErrorText.of(e, ::apiErrorHint)
            val cur = bubble?.let { messages.getOrNull(it) }
            if (cur != null && cur.role == "assistant") {
                // U1-S3c-4: a turn that gave nothing is an error bubble: it offers "Prøv igen" and is
                // never history. A finished or cut-off answer is kept as the answer it is.
                messages[bubble] = cur.copy(streaming = false, error = cur.error || cur.text.isEmpty(),
                    text = cur.text.ifEmpty { "Fejl: $note" }, note = when {
                        cur.text.isEmpty() -> null
                        cur.streaming -> "[afbrudt: $note]"
                        // Beside why it was cut off, when it was.
                        else -> listOfNotNull(cur.note, "[ikke gemt på denne pc: $note]").joinToString("\n")
                    })
            } else {
                messages.add(UiMessage("assistant", "Fejl: $note", error = true))
            }
        }
        val chatConfirmationPresentation = presentChatConfirmation(
            hasPendingConfirmation = pendingCard != null,
            busy = busy,
        )
        val conversationBrowserPresentation = presentConversationBrowser(
            busy = busy,
            hasPendingConfirmation = pendingCard != null,
        )
        var lastSource by remember { mutableStateOf<ChatResult.Source?>(null) }
        var modelMenuOpen by remember { mutableStateOf(false) }
        var modelRefresh by remember { mutableStateOf(0) }
        var models by remember(modelMenuOpen, localUrl, localPath, deviceToken) { mutableStateOf<List<String>?>(null) }
        var modelError by remember(modelMenuOpen) { mutableStateOf(false) }
        var ragMode by remember { mutableStateOf(false) }
        var ragSourceFilter by remember { mutableStateOf<String?>(null) }
        var selectionCurrent by remember(localUrl, deviceToken) { mutableStateOf(false) }
        var documentState by remember(page, localUrl, deviceToken) { mutableStateOf<DocumentList>(DocumentList.Loading) }
        var documentRefresh by remember { mutableStateOf(0) }

        // Developer opt-in, persisted, default OFF: routes the AGENT screen to
        // the Agent 3 cockpit instead of the V2 tools loop.
        var agent3Cockpit by remember { mutableStateOf(db.getSetting("agent3Cockpit") == "true") }
        val scope = rememberCoroutineScope()
        var convId by remember { mutableStateOf<Long?>(null) }
        // U1-S3c-2: the conversation on screen was reported deleted on the rig: kept, read-only.
        var rigDeleted by remember { mutableStateOf(false) }
        LaunchedEffect(convId) {
            val shown = convId
            val marked = withContext(Dispatchers.IO) { runCatching { db.isRigDeleted(shown) }.getOrDefault(false) }
            if (convId == shown) rigDeleted = marked
        }
        val conversationPublicationEpoch = remember { KalivConversationPublicationEpoch() }
        val startupConversationEpoch = remember { conversationPublicationEpoch.capture() }

        // #2475: after a conversation is on screen, add the media jobs the rig recorded for it
        // that no message shows -- the app died between the rig's answer and its own save.
        // Older rigs, no rig configured, no network: nothing happens. Ownership is the
        // publication epoch of the moment this starts, the open conversation, and nothing in
        // flight (a running turn or an open card saves its own jobs); it is read again before
        // writing and before showing (KalivMediaRestore). The write is serialized in the DB.
        suspend fun restoreMissingMedia(id: Long) {
            val epoch = conversationPublicationEpoch.capture()
            KalivMediaRestore.restore(
                fetchRecent = {
                    withContext(Dispatchers.IO) {
                        runCatching { DesktopMediaClient(localUrl, deviceToken.ifBlank { null }).recent() }.getOrNull()
                    }
                },
                stillOwns = {
                    conversationPublicationEpoch.mayPublish(epoch) && convId == id &&
                        presentConversationBrowser(busy, pendingCard != null).contextMutationEnabled
                },
                addMissing = { recent -> withContext(Dispatchers.IO) { db.addMissingMediaJobs(id, recent) } },
                publish = { restored -> messages.add(UiMessage("assistant", "", mediaJobs = restored)) },
            )
        }

        LaunchedEffect(Unit) {
            val latest = withContext(Dispatchers.IO) { db.latestConversationId() }
            if (latest != null) {
                val loaded = withContext(Dispatchers.IO) { db.loadMessages(latest) }
                val latestDeleted = withContext(Dispatchers.IO) { runCatching { db.isRigDeleted(latest) }.getOrDefault(true) }
                if (conversationPublicationEpoch.mayPublish(startupConversationEpoch)) {
                    // Source badge belongs to the previous visible context, never
                    // to a conversation restored/replaced by this publication.
                    lastSource = null
                    messages.clear()
                    restoredMessages(loaded, latestDeleted).forEach { messages.add(it) }
                    convId = latest
                    restoreMissingMedia(latest)
                }
            }
        }

        // Only fetch lists when requested. An old request must not publish after a switch.
        LaunchedEffect(modelMenuOpen, modelRefresh, localUrl, localPath, deviceToken) {
            if (!modelMenuOpen) return@LaunchedEffect
            modelError = false
            models = null
            val path = if (localPath.contains("/api/v1/")) "/api/v1/models" else "/api/tags"
            val address = localUrl
            val chatPath = localPath
            val token = deviceToken.ifBlank { null }
            models = withContext(Dispatchers.IO) {
                runCatching { OllamaClient(baseUrl = address, chatPath = chatPath, bearer = token).listModels(path) }.getOrNull()
            }
            modelError = models == null
        }
        LaunchedEffect(page, documentRefresh, localUrl, deviceToken) {
            if (page != WorkspacePage.Documents) return@LaunchedEffect
            documentState = DocumentList.Loading
            val address = localUrl
            val token = deviceToken.ifBlank { null }
            val names = withContext(Dispatchers.IO) { runCatching { RagClient(address, token).listSources() }.getOrNull() }
            documentState = if (names == null) DocumentList.Failed else DocumentList.Ready(names)
        }

        // U1-S3c-4: [retry] sends a failed or unanswered message again, under its saved id, on
        // the same path as a new message (one path, so the two cannot drift apart).
        fun send(retry: DesktopRetry.Target? = null) {
            if (retry != null && DesktopRetry.target(convId, retryRows(messages), retry.errorIndex, busy, pendingCard != null, rigDeleted) != retry) return
            val text = retry?.text ?: input.trim()
            if (text.isEmpty() || busy || pendingCard != null || rigDeleted) return
            // U1-S3c-4: the message's id in the rig's conversation authority, fixed before the
            // turn starts: the saved one for a retry, so the rig records the message once.
            val turnMessageId = retry?.clientMessageId ?: dk.ternedal.modelrig.desktop.net.ConversationClient.newMessageId()
            // U1-S3c-2: the turn's conversation, fixed before anything suspends.
            val convAtSend = convId
            // A refused turn (TurnAdmission): nothing was sent. The two bubbles this send put up
            // go again, the text comes back to the composer, and one line says why.
            fun refuse(result: DesktopTurnAdmission.Result, assistantIdx: Int) {
                if (convId == convAtSend && retry != null) {
                    // U1-S3c-4: a refused retry keeps the message; the bubble says why and,
                    // unless the conversation is now read-only, offers the retry again.
                    if (messages.getOrNull(assistantIdx)?.streaming == true) {
                        messages[assistantIdx] = UiMessage("assistant", DesktopTurnAdmission.refusalText(result), error = true)
                    }
                    if (result is DesktopTurnAdmission.Result.DeletedOnRig) rigDeleted = true
                } else if (convId == convAtSend) {
                    if (messages.getOrNull(assistantIdx)?.streaming == true &&
                        messages.getOrNull(assistantIdx - 1)?.let { it.role == "user" && it.text == text } == true
                    ) {
                        messages.removeAt(assistantIdx)
                        messages.removeAt(assistantIdx - 1)
                    }
                    // U1-S3c-4: shown only, never history (the message itself is back in the composer).
                    messages.add(UiMessage("assistant", DesktopTurnAdmission.refusalText(result), error = true))
                    if (result is DesktopTurnAdmission.Result.DeletedOnRig) rigDeleted = true
                    input = DesktopTurnAdmission.restore(input, text)
                }
                busy = false
            }
            // Capture every execution-authority input before the turn can
            // suspend. Settings remain editable, but changes belong to the next turn.
            val turnConfig = KalivChatTurnConfig(
                localUrl = localUrl,
                localPath = localPath,
                localModel = localModel,
                deviceToken = deviceToken,
                cloudKey = cloudKey,
                cloudModel = cloudModel,
                localSystem = localSystem,
                cloudSystem = cloudSystem,
                preferLocal = preferLocal,
                autoCloudFallback = autoCloudFallback,
                toolsMode = toolsMode,
                ragMode = ragMode,
                ragSourceFilter = ragSourceFilter,
            )
            // A new user turn owns the visible conversation context. Invalidate
            // any startup/open DB read that began before this action.
            conversationPublicationEpoch.advance()
            // History for the tools path: the turns BEFORE this message --
            // the worker gets the new message in its own field (Android parity).
            // Which pictures this conversation holds, before this turn: the rig's "det billede".
            // U1-S3c-4: a retry drops its error bubble; the message it retries is then the last one,
            // and the turns before it are what came before the message, as on a first send.
            if (retry != null) messages.removeAt(retry.errorIndex)
            val before = if (retry != null) messages.dropLast(1) else messages.toList()
            val pictureJobs = DesktopMediaContract.conversationImageJobs(before.map { it.mediaJobs })
            // Error bubbles describe a failed turn, not the conversation: never sent as history.
            val priorPairs = before
                .filter { (it.role == "user" || it.role == "assistant") && !it.error }
                .map { it.role to it.text }
            if (retry == null) {
                messages.add(UiMessage("user", text, clientMessageId = turnMessageId))
                input = ""
            }
            busy = true
            if (turnConfig.toolsMode) {
                // V5 on the desktop: non-streaming by necessity (the worker
                // must see the whole response to detect a tool call), the
                // confirmation card enforced by the WORKER -- this client can
                // only render it, never bypass it.
                val sysT = turnConfig.localSystem.trim().takeIf { it.isNotEmpty() }
                val assistantIdxT = messages.size
                messages.add(UiMessage("assistant", "", null, streaming = true, status = KalivStatus.TOOLS))
                // U1-S3f-2: the user message's id in the rig's conversation authority.
                val toolUserMessageId = turnMessageId
                val toolTurn = StreamedTurn() // rev. 4: the turn's status updates end with it
                scope.launch {
                    try {
                        val admission = withContext(Dispatchers.IO) {
                            DesktopTurnAdmission.admit(
                                conversation = convAtSend,
                                isRigDeleted = { db.isRigDeleted(it) },
                                newConversation = { db.newConversation(source = "tools", model = turnConfig.localModel, title = text) },
                                store = { id -> db.addMessage(id, "user", text, clientId = toolUserMessageId) },
                            )
                        }
                        if (admission !is DesktopTurnAdmission.Result.Admitted) {
                            refuse(admission, assistantIdxT)
                            return@launch
                        }
                        val cid = admission.conversation
                        if (convId == null) convId = cid
                        // #2475: the conversation's rig-facing id; a media job the turn queues records it.
                        val convRef = withContext(Dispatchers.IO) { db.conversationRef(cid) }
                        val toolRigKey = DesktopChatTurn.rigKeyFor(turnConfig.localPath, turnConfig.deviceToken)
                        val toolConversations = dk.ternedal.modelrig.desktop.net.ConversationClient(
                            turnConfig.localUrl, turnConfig.deviceToken.ifBlank { null },
                        )
                        var toolRecord: dk.ternedal.modelrig.desktop.net.RecordedTurn? = null
                        var notRepeatable = false // rev. 1 (P2.1): the turn went unrecorded; never retried
                        val res = withContext(Dispatchers.IO) {
                            runCatching {
                                // U1-S4: the tools turn sends the history too; a conversation bound
                                // to another rig is not sent here (as Android, #2610 P2.5a).
                                ConversationRecording.checkBinding(db.bindingOf(cid), toolRigKey)
                                // U1-S3f-2: the rig records the tool turn (O6), as a chat turn.
                                DesktopToolTurn.run(
                                    text, turnConfig.localModel,
                                    stillWritable = { writableOrUnreadable { db.isRigDeleted(cid) } },
                                    conversations = toolConversations, localIsRig = turnConfig.localPath == "/api/v1/chat",
                                    conversationRef = convRef, userMessageId = toolUserMessageId, rigKey = toolRigKey,
                                    binding = { db.bindingOf(cid) },
                                    bind = { toolRigKey != null && db.bindRig(cid, toolRigKey) },
                                    retry = retry != null,
                                    markNotRepeatable = { db.markNotRepeatable(cid, toolUserMessageId).also { notRepeatable = it } },
                                    undoMark = { db.undoNotRepeatable(cid, toolUserMessageId).also { if (it) notRepeatable = false } },
                                ) { record -> toolRecord = record
                                answerTurn.during { ToolsClient(turnConfig.localUrl, turnConfig.deviceToken.ifBlank { null })
                                    .toolsChatStream(text, turnConfig.localModel, priorPairs, sysT,
                                        conversationImageJobs = pictureJobs, conversationId = convRef, record = record) { name ->
                                        // Riggens egen fase undervejs. En vaerktoejstur
                                        // var foer en lukket doer: een statisk tekst og
                                        // ingen tegn paa liv foer svaret landede.
                                        KalivStatus.forPhase(name)?.let { label ->
                                            scope.launch { toolTurn.whileOpen { messages[assistantIdxT] = messages[assistantIdxT].copy(status = label) } }
                                        }
                                    } }
                                }
                            }
                        }
                        toolTurn.end()
                        if (notRepeatable) messages.getOrNull(assistantIdxT - 1)?.let { asked ->
                            if (asked.clientMessageId == toolUserMessageId) messages[assistantIdxT - 1] = asked.copy(clientMessageId = null)
                        }
                        res.onSuccess { turn ->
                            // Tools is served by the rig/backend. Only a successful
                            // worker response may become the latest reply-source truth.
                            lastSource = ChatResult.Source.LOCAL
                            when (turn.status) {
                                "confirmation_required" -> {
                                    // #966: the bubble carries the same source truth as the
                                    // toolbar -- a Tools reply is the rig's, visibly.
                                    // Media the turn queued before the card is rendering regardless of
                                    // the decision, and the card lives in memory only: show the bubbles
                                    // and save the references now. The card carries none.
                                    val queued = turn.mediaJobRefs()
                                    messages[assistantIdxT] = messages[assistantIdxT].copy(
                                        text = "⚙ Kaliv foreslår: ${turn.summary.ifBlank { turn.tool }}",
                                        streaming = false, mediaJobs = queued,
                                        source = toolsReplySource(),
                                    )
                                    // P2-A3b (ChatGPT 6440338800): the rig's answer decides the card
                                    // first; storing on this pc follows and cannot cost the card.
                                    pendingCardError = null
                                    pendingCardTurnConfig = turnConfig
                                    cardChain.park(toolRecord)
                                    pendingCardJobs = emptyList()
                                    pendingCard = turn
                                    if (queued.isNotEmpty()) withContext(Dispatchers.IO) {
                                        db.addMessage(cid, "assistant", DesktopMediaContract.QUEUED_BEFORE_CARD_TEXT,
                                            DesktopMediaContract.encodeRefs(queued))
                                    }
                                }
                                else -> {
                                    // answerText: the answer and, under it, a refused later model call
                                    // (#2585). `ans` is both what the bubble shows and what is saved.
                                    val ans = turn.answerText("(tomt svar, status: ${turn.status})")
                                    // #2419: jobs the turn queued (image_generate / video_generate)
                                    // follow the message, on screen and in the stored conversation.
                                    val jobs = turn.mediaJobRefs()
                                    messages[assistantIdxT] = messages[assistantIdxT].copy(
                                        text = ans, streaming = false, mediaJobs = jobs,
                                        mediaNotice = turn.mediaRefusalNotice(),
                                        source = toolsReplySource(),
                                    )
                                    withContext(Dispatchers.IO) {
                                        // U1-S3f-2 (as Android, #2649 P2.2/P2.2a): a recorded turn's row
                                        // under the reply id holds the rig's answer; the refused-call line is
                                        // a local note beside it, both in one transaction.
                                        val plan = DesktopToolSave.plan(
                                            shown = ans, recorded = toolRecord != null, answer = turn.answer,
                                            followUp = turn.refusalNotice(),
                                            replyId = dk.ternedal.modelrig.desktop.net.ConversationClient.replyMessageId(toolUserMessageId),
                                        )
                                        requireSaved(db.addReplyAndNote(cid, plan.replyText, DesktopMediaContract.encodeRefs(jobs), plan.replyId, false, plan.note)) { db.takesMessages(cid) }
                                    }
                                }
                            }
                        }.onFailure { e ->
                            messages[assistantIdxT] = messages[assistantIdxT].copy(
                                text = "Fejl: ${ChatErrorText.of(e, ::apiErrorHint)}", streaming = false, error = true,
                            )
                            // U1-S3c-2 / U1-S3f-2: the rig answered 410 for this conversation; marked
                            // deleted (read-only) only when the authority's own read confirms it.
                            if (e is dk.ternedal.modelrig.desktop.net.ConversationGoneException) {
                                val marked = if (e.fromRig) withContext(Dispatchers.IO) {
                                    DesktopConfirmedDeletion.mark(e, convRef, toolRigKey,
                                        confirm = { ref -> toolConversations.confirmGone(ref) },
                                        mark = { key -> db.markRigDeleted(cid, key) })
                                } else true
                                if (marked && convId == cid) rigDeleted = true
                            }
                        }
                    } catch (e: Exception) {
                        // P2-A3: a failure after the request (storing the answer on this pc, a read) ends
                        // this turn, never the workspace: uncaught it would stop the window recomposing.
                        if (e is kotlinx.coroutines.CancellationException) throw e
                        endTurnAfterFailure(assistantIdxT, e)
                    } finally {
                        // P2-A3 (ChatGPT 6439908603): the turn ends here however it ends.
                        toolTurn.end() // N11 on #2668: also when the turn was cancelled
                        busy = false
                    }
                }
                return
            }
            // Conversation history is route-neutral. ChatRouter injects the
            // product system identity for the source that ACTUALLY executes,
            // so a fallback can never inherit the preferred source's identity.
            // RAG stays on the worker path and owns its own system prompt.
            val history = messages
                .filter { (it.role == "user" || it.role == "assistant") && !it.error }
                .map { ChatMessage(it.role, it.text) }
            val useRag = turnConfig.ragMode
            val srcFilter = turnConfig.ragSourceFilter
            val assistantIdx = messages.size
            messages.add(UiMessage("assistant", "", null, streaming = true, status = if (useRag) KalivStatus.RAG else KalivStatus.THINKING))
            val streamed = StreamedTurn()
            scope.launch {
                try {
                    // Normal Chat starts unresolved; its source/model is finalized
                    // only after ChatRouter identifies the source that actually answered.
                    // RAG executes through the local worker, so its metadata is the
                    // captured local model regardless of normal-chat route preference.
                    // U1-S4: the user message's client id in the rig's conversation authority.
                    val userMessageId = turnMessageId
                    val admission = withContext(Dispatchers.IO) {
                        DesktopTurnAdmission.admit(
                            conversation = convAtSend,
                            isRigDeleted = { db.isRigDeleted(it) },
                            newConversation = {
                                db.newConversation(
                                    source = if (useRag) "rag" else PendingChatConversationProvenance.source,
                                    model = if (useRag) turnConfig.ragConversationModel() else PendingChatConversationProvenance.model,
                                    title = text,
                                )
                            },
                            store = { id -> db.addMessage(id, "user", text, clientId = userMessageId) },
                        )
                    }
                    if (admission !is DesktopTurnAdmission.Result.Admitted) {
                        refuse(admission, assistantIdx)
                        return@launch
                    }
                    val cid = admission.conversation
                    if (convId == null) convId = cid
                    // O6: only when the local source is the rig's backend, and only while the rig
                    // keeps conversations (probed per turn in ConversationRecording).
                    val localIsRig = turnConfig.localPath == "/api/v1/chat"
                    val rigConversations = dk.ternedal.modelrig.desktop.net.ConversationClient(
                        turnConfig.localUrl, turnConfig.deviceToken.ifBlank { null },
                    )
                    // The rig this turn talks to (turnConfig is read once per turn); none for a
                    // direct Ollama, whatever token the settings keep.
                    val rigKey = DesktopChatTurn.rigKeyFor(turnConfig.localPath, turnConfig.deviceToken)
                    var convRef: String? = null

                    var answeredSource: ChatResult.Source? = null
                    // U1-S3c-4 rev. 3-4: the turn owns its answer (StreamedTurn); the bubble only shows it.
                    fun publish(said: StreamedTurn.Answer) {
                        said.source?.let { lastSource = it }
                        val cur = messages[assistantIdx]
                        messages[assistantIdx] = cur.copy(text = said.text, source = said.source ?: cur.source, ragSources = said.ragSources)
                    }
                    val err = withContext(Dispatchers.IO) {
                        runCatching {
                            if (useRag) {
                                // RAG only makes sense against the backend+worker --
                                // never local Ollama directly, never cloud.
                                val onSources: (List<String>) -> Unit = { srcs ->
                                    streamed.cite(srcs)
                                    scope.launch { streamed.whileOpen(::publish) }
                                }
                                // Riggens egen fase erstatter klientens startgaet.
                                val onPhase: (String) -> Unit = { name ->
                                    KalivStatus.forPhase(name)?.let { label ->
                                        scope.launch { streamed.whileOpen { messages[assistantIdx] = messages[assistantIdx].copy(status = label) } }
                                    }
                                }
                                // U1-S3c-2: the mark is read again right before the request (a sync
                                // may have marked the conversation since admission); a failed read refuses.
                                // U1-S3d: the rig records the document turn (O6), as a chat turn.
                                convRef = db.conversationRef(cid)
                                DesktopRagTurn.run(
                                    RagClient(turnConfig.localUrl, turnConfig.deviceToken.ifBlank { null }),
                                    text, turnConfig.localModel, srcFilter,
                                    stillWritable = { writableOrUnreadable { db.isRigDeleted(cid) } },
                                    onSources = onSources, onPhase = onPhase,
                                    conversations = rigConversations, localIsRig = localIsRig,
                                    conversationRef = convRef, userMessageId = userMessageId, rigKey = rigKey,
                                    binding = { db.bindingOf(cid) },
                                    bind = { rigKey != null && db.bindRig(cid, rigKey) },
                                    answering = { answerTurn.during(it) },
                                ) { delta ->
                                        streamed.arrive(ChatResult.Source.LOCAL, delta)
                                        scope.launch { streamed.whileOpen(::publish) }
                                    }
                            } else {
                                convRef = db.conversationRef(cid)
                                // U1-S4: the shared turn -- binding (route-aware), recording (O6),
                                // routing and fallback (DesktopChatTurn).
                                answeredSource = DesktopChatTurn.run(
                                    turnConfig, convRef, userMessageId, text, history,
                                    binding = { db.bindingOf(cid) },
                                    bind = { key -> db.bindRig(cid, key) },
                                    answering = { answerTurn.during(it) },
                                ) { src, delta ->
                                    answeredSource = src
                                    streamed.arrive(src, delta)
                                    scope.launch { streamed.whileOpen(::publish) }
                                }
                            }
                        }.exceptionOrNull()
                    }
                    // The request is over, however it ended: no waiting update changes anything from here.
                    val said = streamed.end()
                    publish(said)
                    // U1-S3c-2: the rig answered 410 for this conversation. Marked deleted (kept,
                    // read-only) only when the authority's own read of it confirms the 410. Rev. 4
                    // (P2.3b): a failure on the way marks nothing and never skips the turn's end.
                    if (err is dk.ternedal.modelrig.desktop.net.ConversationGoneException) {
                        val marked = !err.fromRig || withContext(Dispatchers.IO) {
                            DesktopConfirmedDeletion.mark(err, convRef, rigKey,
                                confirm = { ref -> rigConversations.confirmGone(ref) },
                                mark = { key -> db.markRigDeleted(cid, key) })
                        }
                        if (marked && convId == cid) rigDeleted = true
                    }
                    val cancelled = err != null && said.text.isNotEmpty()
                    // Rev. 1 (P2.2): what arrived stays the answer's text; why it stopped is a note.
                    // N1: a turn that ended without a word is no answer either, and is not saved.
                    val msg = said.text.ifEmpty { if (err == null) "Fejl: Svaret var tomt." else "Fejl: ${ChatErrorText.of(err, ::apiErrorHint)}" }
                    // U1-S3c-4: a turn that gave nothing offers "Prøv igen"; a cut-off reply is kept
                    // (provisional) and the sync brings the rig's whole one.
                    messages[assistantIdx] = messages[assistantIdx].copy(text = msg, streaming = false, error = said.text.isEmpty(),
                        note = if (cancelled) "[afbrudt: ${ChatErrorText.of(err!!, ::apiErrorHint)}]" else null)
                    if (said.text.isNotEmpty()) {
                        val finalText = said.text
                        val notSaved = withContext(Dispatchers.IO) {
                            saveReply(
                                // An interrupted reply is provisional: the rig's complete one under the
                                // same id replaces it on the next sync.
                                save = {
                                    requireSaved(db.addMessage(cid, "assistant", finalText,
                                        clientId = dk.ternedal.modelrig.desktop.net.ConversationClient.replyMessageId(userMessageId),
                                        provisional = err != null)) { db.takesMessages(cid) }
                                },
                                afterwards = {
                                    answeredSource?.let { source ->
                                        val provenance = turnConfig.completedProvenance(source)
                                        // Provenance failure must not relabel an already-produced answer as interrupted.
                                        // Leaving pending/previous provenance is safer than persisting a guessed route.
                                        runCatching {
                                            db.updateConversationRoute(cid, provenance.source, provenance.model)
                                        }
                                    }
                                },
                            )
                        }
                        // N13 on #2668: said under the answer; the turn goes on (P2.1 on #2679).
                        if (notSaved != null) endTurnAfterFailure(assistantIdx, notSaved)
                        // O5: a turn the cloud answered did not pass the rig; write it there, to
                        // the rig only, in the background.
                        if (err == null && !useRag && answeredSource == ChatResult.Source.CLOUD) {
                            val reply = finalText
                            val ref = convRef
                            scope.launch(Dispatchers.IO) {
                                ConversationRecording.recordCloudTurn(
                                    rigConversations, localIsRig, ref, userMessageId, text, reply,
                                    title = text, model = turnConfig.cloudModel,
                                    boundToThisRig = { rigKey != null && db.bindRig(cid, rigKey) },
                                    stillWritable = { !db.isRigDeleted(cid) },
                                    onGone = {
                                        if (rigKey != null && db.markRigDeleted(cid, rigKey)) {
                                            scope.launch { if (convId == cid) rigDeleted = true }
                                        }
                                    },
                                )
                            }
                        }
                    }
                } catch (e: Exception) {
                    // P2-A3: a failure after the request (storing the answer on this pc, a read) ends
                    // this turn, never the workspace: uncaught it would stop the window recomposing.
                    if (e is kotlinx.coroutines.CancellationException) throw e
                    endTurnAfterFailure(assistantIdx, e)
                } finally {
                    // P2-A3 (ChatGPT 6439908603): the turn ends here however it ends.
                    streamed.end() // N11 on #2668: also when the turn was cancelled
                    busy = false
                }
            }
        }

        // One presentation authority feeds both the wide rail and Chat title.
        // The shell must never claim local-only while configured routing says cloud.
        val chatRouteStatus = presentSidebarStatus(
            preferLocal = preferLocal,
            autoCloudFallback = autoCloudFallback,
            cloudConfigured = cloudKey.isNotBlank() && cloudModel.isNotBlank(),
            localModel = localModel,
            cloudModel = cloudModel,
        )

        val c = KalivTheme.colors
        // #2663 rev. 1 (P2.4): tools on the rig's own route only (as the tool turn refuses otherwise).
        val toolsReady = localPath == DesktopChatTurn.RIG_CHAT_PATH && deviceToken.isNotBlank()
        val chatScroll = key(convId) { rememberLazyListState() }
        // Follow a newly submitted turn. Navigating away and back keeps the reading position.
        LaunchedEffect(busy, convId, messages.size) {
            if (page == WorkspacePage.Chat && busy && messages.isNotEmpty()) chatScroll.scrollToItem(messages.lastIndex)
        }

        fun navigate(next: WorkspacePage) {
            if (page == WorkspacePage.Conversations && page != next) conversationPublicationEpoch.advance()
            modelMenuOpen = false
            page = next
        }
        fun newConversation() {
            if (!presentConversationBrowser(busy, pendingCard != null).contextMutationEnabled) return
            conversationPublicationEpoch.advance()
            lastSource = null
            messages.clear()
            convId = null
            rigDeleted = false
            navigate(WorkspacePage.Chat)
        }

        KalivBackdrop(motion, calm = page != WorkspacePage.Chat || messages.isNotEmpty() || rigDeleted) { Row(Modifier.fillMaxSize()) {
            KalivNavRail(
                page, chatRouteStatus, ::navigate, conversationBrowserPresentation.contextMutationEnabled,
                onNew = ::newConversation,
                onMemories = { memories = localUrl to deviceToken },
                onAudit = { showAudit = true },
                onControl = { showControlCenter = true },
                onTheme = {
                    val next = !darkMode
                    persist("darkMode", next.toString()) { darkMode = next }
                },
                presence = messages.lastOrNull().let { kalivPresenceOf(answerTurn.answering, it?.role, it?.streaming == true, it?.text.orEmpty()) },
                motion = motion,
            )
            Box(Modifier.width(1.dp).fillMaxHeight().background(c.Border))
            Column(Modifier.weight(1f).fillMaxHeight(), horizontalAlignment = Alignment.CenterHorizontally) {
                KalivTitleBar(page, chatRouteStatus) {
                    if (page == WorkspacePage.Chat) {
                        lastSource?.let {
                            val where = if (it == ChatResult.Source.LOCAL) "lokalt" else "cloud"
                            Text("Seneste svar · $where", fontSize = 13.sp, color = c.TextMuted, maxLines = 1)
                        }
                        Box {
                            StudioAction("Lokal model", StudioIcon.Models, dropdown = true) { modelMenuOpen = true }
                            DropdownMenu(expanded = modelMenuOpen, onDismissRequest = { modelMenuOpen = false }) {
                                when {
                                    modelError -> DropdownMenuItem(text = { Text("Kunne ikke hente modeller. Prøv igen") },
                                        onClick = { modelRefresh++ })
                                    models == null -> DropdownMenuItem(text = { Text("Henter modeller …") }, enabled = false, onClick = {})
                                    models.isNullOrEmpty() -> DropdownMenuItem(text = { Text("Ingen lokale modeller") },
                                        enabled = false, onClick = {})
                                    else -> models.orEmpty().forEach { m ->
                                        DropdownMenuItem(text = {
                                            Text(m, color = if (m == localModel) c.Signal else c.TextHigh,
                                                maxLines = 1, overflow = TextOverflow.Ellipsis)
                                        }, onClick = {
                                            persist("localModel", m) { localModel = m }
                                            modelMenuOpen = false
                                        })
                                    }
                                }
                                HorizontalDivider(color = c.Border)
                                DropdownMenuItem(text = { Text("Administrér modeller") },
                                    onClick = { navigate(WorkspacePage.Models) })
                            }
                        }
                    } else {
                        StudioAction("Til chat", StudioIcon.Chat) { navigate(WorkspacePage.Chat) }
                    }
                }
                settingsError?.let { Text(it, color = c.Danger, modifier = Modifier.padding(horizontal = 24.dp).kalivReadingBacking()) }
                when (page) {
                    WorkspacePage.Agent -> if (agent3Cockpit) {
                        KalivAgentCockpitA3(baseUrl = localUrl, bearer = deviceToken.ifBlank { null })
                    } else {
                        KalivAgentCockpit(baseUrl = localUrl, bearer = deviceToken.ifBlank { null },
                            model = localModel, system = localSystem.trim().takeIf { it.isNotEmpty() })
                    }
                    WorkspacePage.Chat -> {
                        val welcome = messages.isEmpty() && !rigDeleted
                        val body = Modifier.weight(1f).fillMaxWidth()
                        Column(
                            modifier = (if (welcome) body.verticalScroll(rememberScrollState()) else body)
                                .padding(horizontal = 30.dp, vertical = 18.dp),
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.Center,
                        ) {
                            if (welcome) {
                                KalivField(Modifier.fillMaxWidth().height(264.dp), motion)
                                Text("Hvad skal vi arbejde på?", fontSize = 40.sp, fontWeight = FontWeight.Medium,
                                    fontFamily = KalivSerif, style = kalivHeadlineStyle())
                                Spacer(Modifier.height(32.dp))
                            } else {
                                val mediaSource: DesktopMediaSource? = remember(localUrl, deviceToken) {
                                    runCatching { DesktopMediaClient(localUrl, deviceToken.ifBlank { null }) }.getOrNull()
                                }
                                LazyColumn(Modifier.weight(1f).widthIn(max = 880.dp).fillMaxWidth(), state = chatScroll) {
                                    itemsIndexed(messages) { i, m ->
                                        // U1-S3c-4: only a bubble with a retry to run shows "Prøv igen".
                                        val target = if (m.error) DesktopRetry.target(convId, retryRows(messages), i, busy, pendingCard != null, rigDeleted) else null
                                        MessageBubble(m, mediaSource, onRetry = target?.let { t -> { send(t) } })
                                    }
                                }
                                Spacer(Modifier.height(16.dp))
                            }
                            if (ragMode && selectionCurrent) {
                                Text("Dokumentsøgning på riggen · Fravælg kilder for at bruge værktøjer",
                                    color = c.TextMuted, fontSize = 13.sp, modifier = Modifier.padding(bottom = 8.dp).kalivReadingBacking())
                            }
                            if (ragMode && !selectionCurrent) {
                                Text("Forbindelsen er ændret. Vælg dokumenter igen, eller fravælg dem.",
                                    color = c.Warning, fontSize = 13.sp, modifier = Modifier.padding(bottom = 8.dp).kalivReadingBacking())
                            }
                            if (toolsMode && !toolsReady) {
                                Text("Værktøjer kræver parring og en forbindelse til riggen. Slå dem fra eller åbn Indstillinger.",
                                    color = c.Warning, fontSize = 13.sp, modifier = Modifier.padding(bottom = 8.dp).kalivReadingBacking())
                            }
                            ChatComposer(
                                input, { input = it },
                                enabled = chatConfirmationPresentation.newTurnEnabled && !rigDeleted,
                                canSend = chatConfirmationPresentation.newTurnEnabled && input.isNotBlank() && !rigDeleted &&
                                    (!toolsMode || toolsReady) && (!ragMode || selectionCurrent),
                                readOnly = rigDeleted, ragOn = ragMode, source = ragSourceFilter,
                                onDocuments = { navigate(WorkspacePage.Documents) },
                                onClearDocuments = { ragSourceFilter = null; ragMode = false },
                                toolsOn = toolsMode, toolsReady = toolsReady,
                                onTools = {
                                    val next = !toolsMode
                                    persist("toolsMode", next.toString()) { toolsMode = next }
                                },
                                onSettings = { navigate(WorkspacePage.Settings) }, onSend = ::send,
                            )
                            if (welcome) {
                                Spacer(Modifier.height(14.dp))
                                Row(Modifier.height(46.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                    if (input.isEmpty() && chatConfirmationPresentation.newTurnEnabled) {
                                        StudioAction("Få idéer", StudioIcon.Agent) { input = "Giv mig tre idéer til " }
                                        StudioAction("Lav en plan", StudioIcon.Log) { input = "Lav en trinvis plan for " }
                                        StudioAction("Skriv en tekst", StudioIcon.Chat) { input = "Hjælp mig med at skrive " }
                                    }
                                }
                            }
                        }
                    }
                    else -> key(page) {
                        Column(Modifier.weight(1f).widthIn(max = 904.dp).fillMaxWidth()
                            .verticalScroll(rememberScrollState()).padding(horizontal = 30.dp, vertical = 20.dp)) {
                            if (page == WorkspacePage.Conversations) {
                                ConversationsPanel(
                                    db = db,
                                    syncClient = if (localPath == "/api/v1/chat") {
                                        dk.ternedal.modelrig.desktop.net.ConversationClient(localUrl, deviceToken.ifBlank { null })
                                    } else null,
                                    syncRigKey = DesktopChatTurn.rigKeyFor(localPath, deviceToken),
                                    activeConvId = convId,
                                    presentation = conversationBrowserPresentation,
                                    onMarked = {
                                        val shown = convId
                                        scope.launch {
                                            val marked = withContext(Dispatchers.IO) { runCatching { db.isRigDeleted(shown) }.getOrDefault(false) }
                                            if (convId == shown) rigDeleted = marked
                                        }
                                    },
                                    onDeleted = { deletedId ->
                                        if (presentConversationBrowser(busy, pendingCard != null).contextMutationEnabled) {
                                            // Any successful delete may target a conversation whose
                                            // DB load is still in flight. Invalidate it even when the
                                            // deleted row has not become active yet.
                                            conversationPublicationEpoch.advance()
                                            if (convId == deletedId) {
                                                lastSource = null
                                                convId = null
                                                messages.clear()
                                            }
                                        }
                                    },
                                    onOpen = { id ->
                                        if (presentConversationBrowser(busy, pendingCard != null).contextMutationEnabled) {
                                            val openEpoch = conversationPublicationEpoch.advance()
                                            scope.launch {
                                                val loaded = withContext(Dispatchers.IO) { db.loadMessages(id) }
                                                val openDeleted = withContext(Dispatchers.IO) { runCatching { db.isRigDeleted(id) }.getOrDefault(true) }
                                                if (
                                                    conversationPublicationEpoch.mayPublish(openEpoch) &&
                                                    presentConversationBrowser(busy, pendingCard != null).contextMutationEnabled
                                                ) {
                                                    // Only the winning publication may clear the old
                                                    // reply-source badge; stale loads leave UI state alone.
                                                    lastSource = null
                                                    messages.clear()
                                                    restoredMessages(loaded, openDeleted).forEach { messages.add(it) }
                                                    convId = id
                                                    page = WorkspacePage.Chat
                                                    restoreMissingMedia(id)
                                                }
                                            }
                                        }
                                    },
                                    onNew = ::newConversation,
                                )
                            }
                            if (page == WorkspacePage.Settings) {
                                SettingsCard(
                                    localUrl, { value -> persist("localUrl", value) { localUrl = value } },
                                    localPath, { value -> persist("localPath", value) { localPath = value } },
                                    localModel, { value -> persist("localModel", value) { localModel = value } },
                                    deviceToken, { value -> persist("deviceToken", value) { deviceToken = value } },
                                    localSystem, { value -> persist("localSystem", value) { localSystem = value } },
                                    cloudKey, { value -> persist("cloudKey", value) { cloudKey = value } },
                                    cloudModel, { value -> persist("cloudModel", value) { cloudModel = value } },
                                    cloudSystem, { value -> persist("cloudSystem", value) { cloudSystem = value } },
                                    preferLocal, { value -> persist("preferLocal", value.toString()) { preferLocal = value } },
                                    db,
                                    onPair = {
                                        if (!pairing) {
                                            val address = localUrl
                                            val previous = deviceToken
                                            pairing = true
                                            scope.launch {
                                                val res = withContext(Dispatchers.IO) {
                                                    runCatching { ToolsClient(address, null).pair("Kaliv Desktop") }
                                                }
                                                pairing = false
                                                if (address != localUrl || previous != deviceToken) return@launch
                                                res.onSuccess { token ->
                                                    pairStatus = if (persist("deviceToken", token) { deviceToken = token }) {
                                                        "Parret med riggen"
                                                    } else {
                                                        "Parret, men tokenet kunne ikke gemmes sikkert"
                                                    }
                                                }.onFailure {
                                                    pairStatus = "Parring fejlede: ${apiErrorHint(it.message)}"
                                                }
                                            }
                                        }
                                    },
                                    pairStatus = if (pairing) "Parrer …" else pairStatus,
                                    motion = motion,
                                    onMotion = { value -> persist("desktopMotion", value.toString()) { motion = value } },
                                    agent3Cockpit = agent3Cockpit,
                                    onAgent3Cockpit = {
                                        value -> persist("agent3Cockpit", value.toString()) { agent3Cockpit = value }
                                    },
                                )
                            }
                            if (page == WorkspacePage.Models) {
                                ModelsPanel(localUrl, localPath.contains("/api/v1/"), deviceToken.ifBlank { null },
                                    onSettings = { navigate(WorkspacePage.Settings) })
                            }
                            if (page == WorkspacePage.Documents) {
                                KalivContextPanel(documentState, ragSourceFilter, ragMode, toolsMode,
                                    selectionCurrent = selectionCurrent,
                                    onRefresh = { documentRefresh++ },
                                    onSettings = { navigate(WorkspacePage.Settings) },
                                    onSelect = {
                                        ragSourceFilter = it
                                        ragMode = true
                                        selectionCurrent = true
                                        navigate(WorkspacePage.Chat)
                                    },
                                    onDisable = { ragMode = false; ragSourceFilter = null },
                                    onChat = { navigate(WorkspacePage.Chat) })
                            }
                        }
                    }
                }
            }
        } }

        // #2166 A: a ringing timer or one that ran out while Kaliv was closed.
        KalivTimerOverlay(DesktopTimersHost.shared)

        // The confirmation card -- V5's core promise, now on the desktop.
        // Rendering only: the gate lives in the worker, so a modified client
        // cannot skip it. Deny is a first-class action, not a dismiss.
        pendingCard?.let { card ->
            fun decide(approve: Boolean) {
                if (busy) return
                val id = card.confirmation_id
                val confirmationConfig = pendingCardTurnConfig
                if (confirmationConfig == null) {
                    pendingCardError = "Bekræftelsen mangler sin oprindelige forbindelseskontekst. Start opgaven igen."
                    return
                }
                // U1-S3c-2: a card of a conversation deleted on the rig is not decided: the
                // conversation is read-only, so nothing is sent for it. A failed read refuses too, but
                // keeps the card and says what it is (N1 on #2663).
                val writable = try {
                    writableOrUnreadable { db.isRigDeleted(convId) }
                } catch (e: ConversationUnreadableException) {
                    pendingCardError = ConversationUnreadableException.TEXT
                    return
                }
                if (!writable) {
                    pendingCardError = dk.ternedal.modelrig.desktop.net.ConversationGoneException.TEXT
                    rigDeleted = true
                    return
                }
                pendingCardError = null
                busy = true
                // The conversation this decision belongs to, captured before the request.
                val ownerConv = convId
                // #2663 rev. 1: the card's record, captured with it (P2.1, P2.3).
                val decisionRecord = cardChain.record
                scope.launch {
                    try {
                        val res = withContext(Dispatchers.IO) {
                            runCatching {
                                answerTurn.during {
                                    ToolsClient(
                                        confirmationConfig.localUrl,
                                        confirmationConfig.deviceToken.ifBlank { null },
                                    ).toolsConfirm(id, approve, record = decisionRecord)
                                }
                            }
                        }
                        res.onSuccess { next ->
                            // Approve/deny and chained confirmations are served by
                            // the same rig endpoint captured for the originating turn.
                            lastSource = ChatResult.Source.LOCAL
                            // ChatGPT 6440739475 (P2-A3b): the rig's whole answer is shown and each
                            // part saved on its own; a failed save never skips the parts after it.
                            // The first failure is reported once, after everything was handled.
                            var saveFailure: Exception? = null
                            suspend fun save(write: () -> Unit) {
                                try {
                                    withContext(Dispatchers.IO) { write() }
                                } catch (e: Exception) {
                                    if (e is kotlinx.coroutines.CancellationException) throw e
                                    if (saveFailure == null) saveFailure = e
                                }
                            }
                            // #2166 A: an approved timer is set here, on this pc, before anything else;
                            // the chat says "sat" only for a timer that is armed and saved. The line
                            // belongs to the conversation that proposed the card (#2537 review).
                            val timerActions = next.clientActions()
                            val timerLine = if (timerActions.isEmpty()) null else withContext(Dispatchers.IO) {
                                timerActions.joinToString("\n") { a ->
                                    DesktopTimers.text(DesktopTimersHost.shared.set(a), a)
                                }
                            }
                            // P2-A3b (ChatGPT 6440338800): the rig's answer decides the card before
                            // anything is stored on this pc, so a failing save cannot keep a card the
                            // rig has finished or cost one it holds.
                            val between = DesktopMediaContract.across(pendingCardJobs, next.mediaJobRefs())
                            pendingCardJobs = emptyList()
                            // U1-S3f-2 (rev. 1, P2.3): another card keeps the turn's record; the final
                            // answer takes it, to be saved under the turn's reply id.
                            val cardRecord = cardChain.answered(anotherCard = next.status == "confirmation_required")
                            if (next.status == "confirmation_required") {
                                // A chained write gets its own authoritative card. One
                                // approval never authorises the next write.
                                pendingCard = next
                                pendingCardError = null
                            } else {
                                // Only a successful worker acknowledgement may clear the card.
                                pendingCard = null
                                pendingCardTurnConfig = null
                                pendingCardError = null
                            }
                            if (timerLine != null) {
                                TimerConfirmLine.deliver(
                                    timerLine, ownerConv, currentConv = { convId },
                                    show = { messages.add(UiMessage("assistant", it, source = toolsReplySource())) },
                                    persist = { conv, text -> save { db.addMessage(conv, "assistant", text) } },
                                )
                            }
                            if (next.status == "confirmation_required") {
                                // Queued between two cards: saved and shown now, for the same reason.
                                if (between.isNotEmpty()) {
                                    messages.add(UiMessage("assistant", DesktopMediaContract.QUEUED_BEFORE_CARD_TEXT, mediaJobs = between,
                                        source = toolsReplySource()))
                                    val cidNow = convId
                                    if (cidNow != null) save {
                                        db.addMessage(cidNow, "assistant", DesktopMediaContract.QUEUED_BEFORE_CARD_TEXT,
                                            DesktopMediaContract.encodeRefs(between))
                                    }
                                }
                            } else {
                                // answerText, as for an ordinary turn (#2585): shown and saved.
                                val text = next.answerText(if (approve) "Udført." else "Afvist.")
                                // A turn that continued after the approval may have queued media too,
                                // and what it queued before the card is already rendering.
                                val jobs = between
                                messages.add(UiMessage("assistant", text, mediaJobs = jobs, mediaNotice = next.mediaRefusalNotice(),
                                    source = toolsReplySource()))
                                val cid = convId
                                if (cid != null) save {
                                    // U1-S3f-2: the confirmation's final answer of a recorded turn under the
                                    // reply id the rig records it under; the refused-call line a note.
                                    val plan = DesktopCardChain.finalPlan(cardRecord, shown = text, answer = next.answer, followUp = next.refusalNotice())
                                    requireSaved(db.addReplyAndNote(cid, plan.replyText, DesktopMediaContract.encodeRefs(jobs), plan.replyId, false, plan.note)) { db.takesMessages(cid) }
                                }
                            }
                            saveFailure?.let { e ->
                                messages.add(UiMessage("assistant",
                                    "Fejl: en del af svaret kunne ikke gemmes på denne pc (${ChatErrorText.of(e, ::apiErrorHint)})",
                                    source = toolsReplySource(), error = true))
                            }
                        }.onFailure { e ->
                            // Same worker semantics as the agent cockpit (#2524): the rig consumes the
                            // pending id before it checks policy and expiry. 410: expired, nothing ran.
                            // 409/400: no longer active -- a retry can never succeed, and an earlier
                            // attempt whose answer was lost may have run. Transport/5xx: unresolved,
                            // keep the card for retry/deny.
                            val failure = chatCardFailure(e, pendingCardJobs)
                            if (failure.keepCard) {
                                // Unresolved: the card -- and any media it carries -- stays for retry/deny.
                                pendingCardError = apiErrorHint(e.message)
                            } else {
                                // The card is gone on the rig: release it here, with the outcome as the
                                // rig gave it -- never "executed" or "not executed" for 409/400. Media the
                                // card still carries is saved with that line before the card is cleared.
                                val text = failure.message.orEmpty()
                                val jobs = failure.jobs
                                // P2-A3b: released first, as the rig has it; storing follows.
                                pendingCard = null
                                pendingCardTurnConfig = null
                                cardChain.release()
                                pendingCardError = null
                                pendingCardJobs = emptyList()
                                messages.add(UiMessage("assistant", text, mediaJobs = jobs, source = toolsReplySource()))
                                // #2663 rev. 1 (P2.1; P2.1a: before the line is saved, so a failing save cannot
                                // skip it): the rig's own 410 for the card's conversation, confirmed
                                // by the authority's read on the card's rig, marks it read-only, as the tool
                                // turn does. A worker's 410 (an expired card) is not this exception.
                                if (e is dk.ternedal.modelrig.desktop.net.ConversationGoneException) {
                                    val marked = withContext(Dispatchers.IO) {
                                        DesktopConfirmedDeletion.mark(
                                            e, decisionRecord?.conversationId,
                                            DesktopChatTurn.rigKeyFor(confirmationConfig.localPath, confirmationConfig.deviceToken),
                                            confirm = { ref ->
                                                dk.ternedal.modelrig.desktop.net.ConversationClient(
                                                    confirmationConfig.localUrl, confirmationConfig.deviceToken.ifBlank { null },
                                                ).confirmGone(ref)
                                            },
                                            mark = { key -> ownerConv != null && db.markRigDeleted(ownerConv, key) },
                                        )
                                    }
                                    if (marked && convId == ownerConv) rigDeleted = true
                                }
                                val cid = convId
                                if (cid != null) withContext(Dispatchers.IO) {
                                    db.addMessage(cid, "assistant", text, DesktopMediaContract.encodeRefs(jobs))
                                }
                            }
                        }
                    } catch (e: Exception) {
                        // P2-A3: a failure after the request (storing the answer on this pc, a read) ends
                        // this turn, never the workspace: uncaught it would stop the window recomposing.
                        if (e is kotlinx.coroutines.CancellationException) throw e
                        endTurnAfterFailure(null, e)
                    } finally {
                        // P2-A3 (ChatGPT 6439908603): the turn ends here however it ends.
                        busy = false
                    }
                }
            }
            AlertDialog(
                onDismissRequest = { /* et kort lukkes med et VALG, ikke et klik udenfor */ },
                title = { Text("Kaliv vil bruge et værktøj", fontWeight = FontWeight.SemiBold) },
                text = {
                    Column {
                        Text(card.summary.ifBlank { card.tool })
                        pendingCardError?.let { err ->
                            Spacer(Modifier.height(8.dp))
                            Text("Fejl: $err", color = KalivTheme.colors.Danger, fontSize = 12.sp)
                        }
                    }
                },
                confirmButton = {
                    Button(enabled = chatConfirmationPresentation.decisionEnabled, onClick = { decide(true) }) {
                        Text("Godkend")
                    }
                },
                dismissButton = {
                    OutlinedButton(enabled = chatConfirmationPresentation.decisionEnabled, onClick = { decide(false) }) {
                        Text("Afvis")
                    }
                },
            )
        }

        memories?.let { opened ->
            val api = remember(opened) { dk.ternedal.modelrig.desktop.net.PersonalMemoryClient(opened.first, opened.second.ifBlank { null }) }
            PersonalMemoryDialog(api, onDismiss = { memories = null }, current = { opened == localUrl to deviceToken })
        }

        if (showControlCenter) {
            DesktopControlCenterDialog(
                baseUrl = localUrl,
                token = deviceToken,
                onDismiss = { showControlCenter = false },
            )
        }

        if (showAudit) {
            var auditRows by remember { mutableStateOf<List<AuditEntry>?>(null) }
            var auditError by remember { mutableStateOf<String?>(null) }
            LaunchedEffect(localUrl, deviceToken) {
                val url = localUrl
                val token = deviceToken.ifBlank { null }
                val res = withContext(Dispatchers.IO) {
                    runCatching { ToolsClient(url, token).toolsAudit(50) }
                }
                res.onSuccess { auditRows = it }.onFailure {
                    auditError = "Kunne ikke hente handlingsloggen. Kontrollér forbindelsen og parringen i Indstillinger."
                }
            }
            DesktopAuditDialog(
                rows = auditRows.orEmpty(),
                loading = auditRows == null && auditError == null,
                error = auditError,
                onDismiss = { showAudit = false },
            )
        }
    }
}

@Composable
private fun ConversationsPanel(
    db: DesktopChatDb,
    syncClient: dk.ternedal.modelrig.desktop.net.ConversationClient?,
    syncRigKey: String?,
    activeConvId: Long?,
    presentation: KalivConversationBrowserPresentation,
    onMarked: () -> Unit = {},
    onOpen: (Long) -> Unit,
    onNew: () -> Unit,
    onDeleted: (Long) -> Unit,
) {
    // #973: a storage failure on load is a state of its own, never an empty list
    // that reads as "no conversations"; every later failure is fixed Danish copy
    // chosen by the operation, never the exception's text.
    var listState by remember { mutableStateOf(loadConversationList(::recordConversationLoadFailure) { db.listConversations() }) }
    // U1-S4: conversations another device wrote on the rig appear here. Only while the rig
    // keeps conversations (O6) and the local source is the rig; a failure leaves the list.
    var panelError by remember {
        mutableStateOf(if (listState is ConversationListState.Failed) presentConversationStoreError(ConversationStoreOperation.LOAD) else null)
    }
    var removedNotice by remember { mutableStateOf<String?>(null) }
    val mayChange by rememberUpdatedState(presentation.contextMutationEnabled)
    LaunchedEffect(Unit) {
        val client = syncClient
        val key = syncRigKey
        val pulled = if (client == null || key == null) null else withContext(Dispatchers.IO) { runCatching { ConversationSync.pull(client, db.syncLocal(), key) }.getOrNull() }
        if (pulled != null && (pulled.conversationsCreated > 0 || pulled.messagesAdded > 0 || pulled.messagesReplaced > 0 || pulled.markedDeleted > 0)) {
            listState = loadConversationList(::recordConversationLoadFailure) { db.listConversations() }
        }
        // U1-S3c-2: one the rig reported deleted may be the one on screen.
        if (pulled != null && pulled.markedDeleted > 0) onMarked()
        // What the rig said is deleted goes here too (Anders 24/12), also when it said so earlier or is
        // off now. Not while a turn runs: the view could not be cleared; the next opening does it.
        val removal = RemovalOnOpening.run(mayChange, db::removeDeletedOnRig) {
            DesktopDiagnostics.record(ConversationStoreOperation.DELETE.diagnosticName, it)
        }
        if (removal.ids.isNotEmpty()) {
            removal.ids.forEach(onDeleted)
            listState = loadConversationList(::recordConversationLoadFailure) { db.listConversations() }
        }
        removedNotice = removal.notice
        removal.error?.let { panelError = it }
    }
    val convos = listState.conversations
    var query by remember { mutableStateOf("") }
    var deletingId by remember { mutableStateOf<Long?>(null) }
    val rigScope = rememberCoroutineScope()
    var renamingId by remember { mutableStateOf<Long?>(null) }
    var renameText by remember { mutableStateOf("") }
    var copiedId by remember { mutableStateOf<Long?>(null) }
    val clipboard = LocalClipboardManager.current
    val fmt = remember { SimpleDateFormat("d/M HH:mm", Locale.getDefault()) }

    // Live title filter -- mirrors Android's conversation search (0.20.6).
    val shown = remember(convos, query) {
        if (query.isBlank()) convos
        else convos.filter { it.title.contains(query, ignoreCase = true) }
    }

    PanelSurface {
        Column {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Historik", color = KalivTheme.colors.TextHigh, fontWeight = FontWeight.SemiBold, fontSize = 18.sp)
                Spacer(Modifier.weight(1f))
                TextButton(
                    enabled = presentation.contextMutationEnabled,
                    onClick = { if (presentation.contextMutationEnabled) onNew() },
                ) {
                    Text("+ Ny", color = if (presentation.contextMutationEnabled) KalivTheme.colors.Signal else KalivTheme.colors.TextMuted, fontSize = 12.sp)
                }
            }
            panelError?.let { Spacer(Modifier.height(4.dp)); Text(it, color = KalivTheme.colors.Danger, fontSize = 11.sp) }
            removedNotice?.let { Spacer(Modifier.height(4.dp)); Text(it, color = KalivTheme.colors.TextMuted, fontSize = 11.sp) }
            presentation.lockMessage?.let {
                Spacer(Modifier.height(4.dp))
                Text(it, color = KalivTheme.colors.TextMuted, fontSize = 11.sp)
            }
            if (convos.isNotEmpty()) {
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(
                    value = query, onValueChange = { query = it },
                    placeholder = { Text("Søg i samtaler", color = KalivTheme.colors.TextMuted) },
                    singleLine = true, modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(12.dp),
                )
            }
            Spacer(Modifier.height(8.dp))
            if (listState is ConversationListState.Failed) {
                // The error line above already says what happened; no "none yet" on top of it.
            } else if (convos.isEmpty()) {
                EmptyPanel(StudioIcon.History, "Ingen samtaler endnu", "Din historik vises her, når du starter en samtale.")
            } else if (shown.isEmpty()) {
                Text("Ingen match på \"$query\"", color = KalivTheme.colors.TextMuted, fontSize = 13.sp)
            } else {
                shown.forEach { c ->
                    if (renamingId == c.id) {
                        // Inline rename row -- same inline-field pattern as presets.
                        Row(Modifier.fillMaxWidth().padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                            OutlinedTextField(
                                value = renameText, onValueChange = { renameText = it },
                                singleLine = true, modifier = Modifier.weight(1f),
                            )
                            TextButton(onClick = {
                                runCatching {
                                    db.renameConversation(c.id, renameText.trim())
                                    listState = loadConversationList(::recordConversationLoadFailure) { db.listConversations() }
                                    panelError = if (listState is ConversationListState.Failed) presentConversationStoreError(ConversationStoreOperation.LOAD) else null
                                }.onFailure {
                                    DesktopDiagnostics.record(ConversationStoreOperation.RENAME.diagnosticName, it)
                                    panelError = presentConversationStoreError(ConversationStoreOperation.RENAME)
                                }
                                renamingId = null
                            }) { Text("Gem", color = KalivTheme.colors.Signal, fontSize = 12.sp) }
                            TextButton(onClick = { renamingId = null }) {
                                Text("Annullér", color = KalivTheme.colors.TextMuted, fontSize = 12.sp)
                            }
                        }
                    } else {
                        Row(Modifier.fillMaxWidth().padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                            Column(
                                Modifier.weight(1f).clip(RoundedCornerShape(6.dp)).clickable(
                                    enabled = presentation.contextMutationEnabled,
                                ) {
                                    if (presentation.contextMutationEnabled) onOpen(c.id)
                                }.padding(vertical = 4.dp),
                            ) {
                                Text(c.title.ifBlank { "(uden titel)" }, color = KalivTheme.colors.TextHigh, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                Text(
                                    "${presentConversationSource(c.source)} · ${fmt.format(Date(c.updatedAt))}" +
                                        (if (c.rigDeletedAt != null) " · slettet på rig'en (forsvinder herfra)" else ""),
                                    color = KalivTheme.colors.TextMuted, fontSize = 11.sp,
                                )
                            }
                            TextButton(onClick = { renamingId = c.id; renameText = c.title }) {
                                Text("Omdøb", color = KalivTheme.colors.Signal, fontSize = 13.sp)
                            }
                            TextButton(onClick = {
                                runCatching {
                                    clipboard.setText(AnnotatedString(db.conversationAsMarkdown(c.id)))
                                    copiedId = c.id
                                    panelError = null
                                }.onFailure {
                                    DesktopDiagnostics.record(ConversationStoreOperation.COPY.diagnosticName, it)
                                    panelError = presentConversationStoreError(ConversationStoreOperation.COPY)
                                }
                            }) {
                                Text(if (copiedId == c.id) "Kopieret" else "Kopiér", color = KalivTheme.colors.Signal, fontSize = 12.sp)
                            }
                            if (deletingId == c.id) {
                                AlertDialog(
                                    onDismissRequest = { deletingId = null },
                                    title = { Text(DeleteConversationText.TITLE) },
                                    text = { Text(DeleteConversationText.body(c.title, c.rigDeletedAt != null)) },
                                    dismissButton = { TextButton(onClick = { deletingId = null }) { Text("Annullér") } },
                                    confirmButton = {
                                        TextButton(enabled = presentation.contextMutationEnabled, onClick = {
                                            deletingId = null
                                            if (presentation.contextMutationEnabled) {
                                                runCatching {
                                                    val onRig = db.deleteConversation(c.id)
                                                    // Every successful delete invalidates pending conversation
                                                    // loads; the parent clears the view as well when this was active.
                                                    onDeleted(c.id)
                                                    listState = loadConversationList(::recordConversationLoadFailure) { db.listConversations() }
                                                    panelError = if (listState is ConversationListState.Failed) presentConversationStoreError(ConversationStoreOperation.LOAD) else null
                                                    // At once if the rig answers; otherwise the next sync does it.
                                                    if (onRig != null) rigScope.launch {
                                                        val gone = withContext(Dispatchers.IO) { ConversationSync.deletedNow(syncClient, onRig, syncRigKey) }
                                                        if (!gone) {
                                                            panelError = DeleteConversationText.RIG_LATER
                                                        }
                                                    }
                                                }.onFailure {
                                                    DesktopDiagnostics.record(ConversationStoreOperation.DELETE.diagnosticName, it)
                                                    panelError = presentConversationStoreError(ConversationStoreOperation.DELETE)
                                                }
                                            }
                                        }) { Text("Slet", color = KalivTheme.colors.Danger) }
                                    },
                                )
                            }
                            TextButton(
                                enabled = presentation.contextMutationEnabled,
                                onClick = { deletingId = c.id },
                            ) {
                                Text(
                                    "Slet",
                                    color = if (presentation.contextMutationEnabled) KalivTheme.colors.Danger else KalivTheme.colors.TextMuted,
                                    fontSize = 12.sp,
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun MessageBubble(m: UiMessage, mediaSource: DesktopMediaSource? = null, onRetry: (() -> Unit)? = null) {
    val isUser = m.role == "user"
    val bg = if (isUser) KalivTheme.colors.SurfaceHigh else KalivTheme.colors.Surface
    val fg = KalivTheme.colors.TextHigh
    val srcBit = when (m.source) {
        ChatResult.Source.CLOUD -> "Cloud · "
        ChatResult.Source.LOCAL -> "Lokalt · "
        else -> ""
    }
    val timeStr = remember(m.at) { java.text.SimpleDateFormat("HH:mm").format(java.util.Date(m.at)) }
    val shape = RoundedCornerShape(16.dp)
    Row(
        Modifier.fillMaxWidth().padding(vertical = 6.dp),
        horizontalArrangement = if (isUser) Arrangement.End else Arrangement.Start,
    ) {
        Column(
            // Mockup 1a: user bubble caps at 460, assistant at 620. The app
            // ran 620/780, which let lines stretch far wider than the design
            // and made the chat column read much denser than the handoff.
            Modifier.widthIn(max = if (isUser) KalivTokens.Layout.userMaxWidth else KalivTokens.Layout.assistantMaxWidth),
            horizontalAlignment = if (isUser) Alignment.End else Alignment.Start,
        ) {
            if (!isUser) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    WorkspaceMark(20)
                    Spacer(Modifier.width(6.dp))
                    Text(
                        "Kaliv · $srcBit$timeStr",
                        color = KalivTheme.colors.TextMuted,
                        fontSize = 12.sp, fontWeight = FontWeight.Medium,
                    )
                }
                Spacer(Modifier.height(4.dp))
            }
            Box(
                Modifier
                    .clip(shape)
                    .background(bg)
                    .border(1.dp, kalivBubbleRim(isUser), shape)
                    .padding(16.dp),
            ) {
                Column {
                    if (!isUser && m.ragSources.isNotEmpty()) {
                        Column(Modifier.padding(bottom = 6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            m.ragSources.distinct().take(4).forEach { s ->
                                Box(
                                    Modifier.clip(RoundedCornerShape(999.dp))
                                        .background(KalivTheme.colors.SurfaceHigh)
                                        .border(1.dp, KalivTheme.colors.Border, RoundedCornerShape(999.dp))
                                        .padding(horizontal = 8.dp, vertical = 3.dp),
                                ) {
                                    Text(s, maxLines = 1, overflow = TextOverflow.Ellipsis, fontSize = 12.sp, color = KalivTheme.colors.TextMuted)
                                }
                                Spacer(Modifier.width(4.dp))
                            }
                        }
                    }
                    when {
                        isUser -> Text(m.text, color = fg, fontSize = 16.sp, lineHeight = 25.sp)
                        m.streaming && m.text.isEmpty() -> DesktopThinking(m.status)
                        m.streaming -> Text(m.text + "▍", color = fg, fontSize = 16.sp, lineHeight = 25.sp)
                        else -> MarkdownText(m.note?.let { m.text + "\n" + it } ?: m.text, color = fg)
                    }
                }
            }
            // #2419: what the turn asked the rig to generate, under the message it belongs to.
            if (!isUser && !m.streaming) {
                m.mediaNotice?.let { notice ->
                    Text(
                        notice, color = KalivTheme.colors.TextMuted, fontSize = 13.sp, lineHeight = 19.sp,
                        modifier = Modifier.padding(top = 6.dp, start = 4.dp),
                    )
                }
                m.mediaJobs.forEach { ref -> KalivMediaJobBubble(ref, mediaSource) }
                onRetry?.let { retry -> TextButton(onClick = retry) { Text("Prøv igen") } }
            }
        }
    }
}

@Composable
private fun DesktopThinking(status: String = KalivStatus.THINKING) {
    val transition = rememberInfiniteTransition(label = "thinking")
    val angle by transition.animateFloat(
        initialValue = 0f, targetValue = 360f,
        animationSpec = infiniteRepeatable(
            animation = tween(1280, easing = LinearEasing),
            repeatMode = RepeatMode.Restart,
        ),
        label = "orbit",
    )

    val signal = KalivTheme.colors.Signal
    val highlight = KalivTheme.colors.Highlight
    // Guiden, afsnit 08: "Kaliv thinking-animation + kort status." Teksten
    // staar ved siden af animationen, ikke som en ekstra spinner.
    Row(verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) {
            Canvas(Modifier.fillMaxSize()) {
                val c = center
                val ringR = size.minDimension * 0.42f
                val n = 12
                for (i in 0 until n) {
                    val a = Math.toRadians((angle + i * (360f / n)).toDouble())
                    val px = c.x + (ringR * kotlin.math.cos(a)).toFloat()
                    val py = c.y + (ringR * kotlin.math.sin(a)).toFloat()
                    // Fade + shrink around the ring so it reads as a moving comet head,
                    // not a static ring of dots.
                    val phase = i.toFloat() / n
                    val alpha = 0.25f + 0.75f * ((1f - phase))
                    val dotR = size.minDimension * (0.03f + 0.05f * (1f - phase))
                    drawCircle(
                        color = (if (i % 2 == 0) signal else highlight).copy(alpha = alpha),
                        radius = dotR,
                        center = Offset(px, py),
                    )
                }
            }
            WorkspaceMark(22)
        }
        Spacer(Modifier.width(8.dp))
        Text(status, color = KalivTheme.colors.TextMuted, fontSize = 15.sp, lineHeight = 21.sp)
    }
}

@Composable
private fun SettingsCard(
    localUrl: String, onLocalUrl: (String) -> Unit,
    localPath: String, onLocalPath: (String) -> Unit,
    localModel: String, onLocalModel: (String) -> Unit,
    token: String, onToken: (String) -> Unit,
    localSystem: String, onLocalSystem: (String) -> Unit,
    cloudKey: String, onCloudKey: (String) -> Unit,
    cloudModel: String, onCloudModel: (String) -> Unit,
    cloudSystem: String, onCloudSystem: (String) -> Unit,
    preferLocal: Boolean, onPreferLocal: (Boolean) -> Unit,
    db: DesktopChatDb,
    onPair: () -> Unit,
    pairStatus: String?,
    motion: Boolean, onMotion: (Boolean) -> Unit,
    agent3Cockpit: Boolean, onAgent3Cockpit: (Boolean) -> Unit,
) {
    val c = KalivTheme.colors
    val sections = listOf("Forbindelse", "Instruktioner", "Cloud", "Avanceret")
    var tab by remember { mutableStateOf(0) }
    Row(Modifier.fillMaxWidth().padding(bottom = 16.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        sections.forEachIndexed { index, label -> StudioAction(label, active = index == tab) { tab = index } }
    }
    PanelSurface {
        when (tab) {
            0 -> {
                Text("Lokal model og rig", color = c.TextHigh, fontWeight = FontWeight.SemiBold, fontSize = 18.sp)
                Text("Vælg hvordan Kaliv skal forbinde, og tjek serveradressen. Værktøjer kræver en parret rig.",
                    color = c.TextMuted, fontSize = 14.sp, modifier = Modifier.padding(vertical = 12.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    StudioAction("Direkte til Ollama", StudioIcon.Models, active = localPath == "/api/chat") {
                        onLocalPath("/api/chat")
                    }
                    StudioAction("Via riggen", StudioIcon.Control, active = localPath == "/api/v1/chat") {
                        onLocalPath("/api/v1/chat")
                    }
                }
                Spacer(Modifier.height(8.dp))
                Field("Serveradresse", localUrl, onLocalUrl)
                Text(if (localPath == "/api/v1/chat") "Riggen bruger normalt port 8080."
                    else if (localPath == "/api/chat") "Ollama bruger normalt port 11434." else "Bruger en tilpasset sti.",
                    color = c.TextMuted, fontSize = 13.sp)
                var customPath by remember { mutableStateOf(localPath !in setOf("/api/chat", "/api/v1/chat")) }
                StudioAction("Tilpas sti", dropdown = true, active = customPath) { customPath = !customPath }
                if (customPath) Field("Sti til chat", localPath, onLocalPath)
                Field("Lokal model", localModel, onLocalModel)
                SecretField("Enhedstoken", token, onToken)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextButton(onClick = onPair) { Text("Par med rig (udvikler)") }
                    pairStatus?.let { Text(it, color = c.TextMuted, fontSize = 13.sp) }
                }
                var phonePairing by remember { mutableStateOf(false) }
                HorizontalDivider(Modifier.padding(vertical = 12.dp), color = c.Border)
                StudioAction("Par en telefon", dropdown = true, active = phonePairing) { phonePairing = !phonePairing }
                if (phonePairing) key(localUrl) { PhonePairingQrRow(localUrl) }
            }
            1 -> {
                Text("Lokal model", color = c.TextHigh, fontWeight = FontWeight.SemiBold, fontSize = 18.sp)
                Field("Sådan skal Kaliv svare", localSystem, onLocalSystem, multiline = true)
                PresetRow(db, "rig", localSystem, onLocalSystem)
            }
            2 -> {
                Text("Ollama Cloud", color = c.TextHigh, fontWeight = FontWeight.SemiBold, fontSize = 18.sp)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Switch(checked = preferLocal, onCheckedChange = onPreferLocal)
                    Spacer(Modifier.width(10.dp))
                    Text("Foretræk den lokale model", color = c.TextHigh)
                }
                SecretField("API-nøgle til Ollama Cloud", cloudKey, onCloudKey)
                Field("Cloudmodel", cloudModel, onCloudModel)
                Field("Instruktioner til cloudmodellen", cloudSystem, onCloudSystem, multiline = true)
                PresetRow(db, "cloud", cloudSystem, onCloudSystem)
            }
            3 -> {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Switch(checked = motion, onCheckedChange = onMotion)
                    Spacer(Modifier.width(10.dp))
                    Text("Bevægelse på startsiden", color = c.TextHigh)
                }
                HorizontalDivider(Modifier.padding(vertical = 14.dp), color = c.Border)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Switch(checked = agent3Cockpit, onCheckedChange = onAgent3Cockpit)
                    Spacer(Modifier.width(10.dp))
                    Text("Agent 3 (udvikler)", color = c.TextHigh)
                }
                Text("Kræver KALIV_AGENT3_ENABLED=1 på riggen. Almindelig chat fortsætter på V2.",
                    color = c.TextMuted, fontSize = 14.sp)
                HorizontalDivider(Modifier.padding(vertical = 20.dp), color = c.Border)
                Text(presentComputerUse().title, color = c.TextHigh)
                Text("Styring af browseren er endnu ikke forbundet til desktopappen.", color = c.TextMuted, fontSize = 14.sp)
            }
        }
    }
}

/**
 * Saved system-instruction presets for one source ("rig" or "cloud"), shown as
 * chips under the system-instruction field. Inline save flow (no dialog) --
 * the pattern Anders confirmed working on-device in Android 0.20.4, after the
 * original dialog-based flow (0.19.8/0.19.9) failed on-device with a root
 * cause that couldn't be pinned down remotely. Ported here for parity AFTER
 * that confirmation, not before.
 */
@Composable
private fun PresetRow(db: DesktopChatDb, source: String, currentPrompt: String, onApply: (String) -> Unit) {
    // Same rule as the conversation browser (#973): a failed load is said, not shown
    // as "no presets"; failures use fixed copy, never the exception's text.
    val initialPresets = remember {
        runCatching { db.listPresets(source) }.onFailure(::recordPresetLoadFailure)
    }
    var presets by remember { mutableStateOf(initialPresets.getOrElse { emptyList() }) }
    var saving by remember { mutableStateOf(false) }
    var newName by remember { mutableStateOf("") }
    var presetErrors by remember { mutableStateOf(PresetErrorState(loadFailed = initialPresets.isFailure)) }

    Spacer(Modifier.height(4.dp))
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        presets.forEach { p ->
            Box(
                Modifier.clip(RoundedCornerShape(999.dp)).background(KalivTheme.colors.SurfaceHigh),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextButton(
                        onClick = { onApply(p.prompt) },
                        contentPadding = PaddingValues(start = 12.dp, end = 4.dp),
                    ) { Text(p.name, color = KalivTheme.colors.TextHigh, fontSize = 12.sp) }
                    TextButton(
                        onClick = {
                            val outcome = mutatePresetsThenReload(
                                PresetStoreOperation.DELETE,
                                mutate = { db.deletePreset(p.id) },
                                reload = { db.listPresets(source) },
                                onFailure = ::recordPresetFailure,
                            )
                            // Deleted but not reloaded: the row is gone from the store, so it
                            // leaves the list too; the LOAD error says the rest is unconfirmed.
                            presets = outcome.presets ?: if (outcome.mutated) presets.filterNot { it.id == p.id } else presets
                            presetErrors = presetErrors.afterMutation(outcome)
                        },
                        contentPadding = PaddingValues(start = 4.dp, end = 12.dp),
                    ) { Text("✕", color = KalivTheme.colors.TextMuted, fontSize = 11.sp) }
                }
            }
            Spacer(Modifier.width(6.dp))
        }
        TextButton(
            enabled = currentPrompt.isNotBlank(),
            onClick = { saving = !saving; presetErrors = presetErrors.afterFormToggle() },
            contentPadding = PaddingValues(horizontal = 8.dp),
        ) {
            Text(
                if (saving) "− Annullér" else "+ Gem som preset",
                color = if (currentPrompt.isNotBlank()) KalivTheme.colors.Signal else KalivTheme.colors.TextMuted,
                fontSize = 12.sp,
            )
        }
    }

    if (saving) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(
                value = newName, onValueChange = { newName = it },
                label = { Text("Preset-navn (fx \"Kort & teknisk\")", fontSize = 12.sp) },
                singleLine = true,
                modifier = Modifier.weight(1f),
            )
            Spacer(Modifier.width(8.dp))
            TextButton(
                enabled = newName.isNotBlank(),
                onClick = {
                    val outcome = mutatePresetsThenReload(
                        PresetStoreOperation.SAVE,
                        mutate = { db.savePreset(source, newName.trim(), currentPrompt) },
                        reload = { db.listPresets(source) },
                        onFailure = ::recordPresetFailure,
                    )
                    outcome.presets?.let { presets = it }
                    presetErrors = presetErrors.afterMutation(outcome)
                    // Saved is saved, whether or not the list could be read back: the form
                    // closes, so a second press cannot insert the same preset again.
                    if (outcome.mutated) { newName = ""; saving = false }
                },
            ) { Text("Gem", color = if (newName.isNotBlank()) KalivTheme.colors.Signal else KalivTheme.colors.TextMuted, fontWeight = FontWeight.Bold) }
        }
    }
    presetErrors.messages.forEach { Text(it, color = KalivTheme.colors.Danger, fontSize = 11.sp) }
}

/**
 * Model administration panel: installed models (size + delete), running
 * models (VRAM), and pulling a new model with live progress. Works against
 * either local Ollama directly or the backend, using the same path-derivation
 * as loadModels() ("/api/v1/..." when going via the backend, "/api/..." when
 * talking to Ollama directly) -- same feature as Android's Modeller screen.
 */
/**
 * Decorates raw API error strings (e.g. "rag sources failed (401)") with a
 * one-line explanation of the two failure modes that actually bit during
 * on-device testing (6/7-2026): a missing/stale token (401 -- fresh server
 * data file, or the pairing CODE pasted where the claimed token belongs),
 * and pointing the client at raw Ollama while asking for backend-only
 * features (404 -- Ollama has no /rag or /api/v1 endpoints). Unmatched text
 * is shown only when it is the clients' own bounded vocabulary
 * ([ClientErrorCopy]); arbitrary exception text is never echoed.
 */
internal fun apiErrorHint(raw: String?): String {
    val msg = raw.orEmpty()
    val known = ClientErrorCopy.safeOrNull(msg)
    if (known != null && known.endsWith(" unavailable")) {
        return "Kunne ikke få forbindelse. Kontrollér serveradressen i Indstillinger, og prøv igen."
    }
    return when {
        // Ported from Android's friendlyError (v1.34.9): name the REAL cause.
        // "Tool layer disabled" masquerading as a timeout cost a whole hunt.
        msg.contains("tool layer is disabled") || msg.contains("(403)") ->
            "Tool-laget er slået fra på rig'en. Start workeren med KALIV_TOOLS_ENABLED=1."
        // The address can be the rig or an Ollama of its own, so the text does not say which refused.
        msg.contains("(401)") ->
            "Ikke godkendt (401). Serveren afviste adgangen. Er det riggen, så brug \"Par med rig\" under Indstillinger."
        msg.contains("(404)") ->
            "Ikke fundet (404). Tjek modelnavn og at stien er /api/v1/… mod backenden."
        msg.contains("(502)") || msg.contains("(503)") ->
            "Rig'en/Ollama svarer ikke (502/503). Tjek at stakken kører — start-kaliv.bat viser /health/full."
        msg.contains("timed out", ignoreCase = true) || msg.contains("HttpTimeout", ignoreCase = true) ->
            "Modellen svarede ikke i tide. Første opstart kan tage lidt tid. Prøv igen."
        msg.contains("Connection refused", ignoreCase = true) || msg.contains("ConnectException") ->
            "Kan ikke nå adressen. Kører serveren, og er URL'en rigtig (Tailscale-IP hvis WiFi er slået fra)?"
        msg.isEmpty() -> "ukendt fejl"
        // Only the clients' own vocabulary passes; anything else is neutral.
        else -> ClientErrorCopy.boundedOrNeutral(msg)
    }
}

@Composable
private fun ModelsPanel(baseUrl: String, isBackend: Boolean, bearer: String?, onSettings: () -> Unit) {
    val scope = rememberCoroutineScope()
    val runningPath = if (isBackend) "/api/v1/models/running" else "/api/ps"
    val pullPath = if (isBackend) "/api/v1/models/pull" else "/api/pull"
    val deletePath = if (isBackend) "/api/v1/models/delete" else "/api/delete"
    val tagsPath = if (isBackend) "/api/v1/models" else "/api/tags"

    var installed by remember { mutableStateOf<List<OllamaClient.ModelInfo>>(emptyList()) }
    var running by remember { mutableStateOf<List<OllamaClient.RunningModel>>(emptyList()) }
    var loadError by remember { mutableStateOf<String?>(null) }
    var pullName by remember { mutableStateOf("") }
    var pulling by remember { mutableStateOf(false) }
    var pullStatus by remember { mutableStateOf<String?>(null) }
    var pullErr by remember { mutableStateOf<String?>(null) }
    var confirmDelete by remember { mutableStateOf<String?>(null) }

    var loading by remember { mutableStateOf(true) }
    var revision by remember { mutableStateOf(0) }
    fun refresh() { revision++ }
    LaunchedEffect(baseUrl, isBackend, bearer, revision) {
        loading = true
        loadError = null
        val res = withContext(Dispatchers.IO) {
            runCatching {
                val client = OllamaClient(baseUrl = baseUrl, bearer = bearer)
                client.listModelsDetailed(tagsPath) to client.listRunningModels(runningPath)
            }
        }
        res.onSuccess { (i, r) ->
            installed = i
            running = r
        }.onFailure { loadError = "Kunne ikke hente modeller. Kontrollér serveradressen og forbindelsen." }
        loading = false
    }

    PanelSurface {
        Column {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Lokale modeller", color = KalivTheme.colors.TextHigh, fontWeight = FontWeight.SemiBold, fontSize = 18.sp)
                Spacer(Modifier.weight(1f))
                TextButton(enabled = !loading, onClick = ::refresh) { Text("Genindlæs", color = KalivTheme.colors.Signal, fontSize = 12.sp) }
            }
            if (loading) LinearProgressIndicator(Modifier.fillMaxWidth())
            loadError?.let { ConnectionHint(it, onSettings) }
            HorizontalDivider(Modifier.padding(vertical = 18.dp), color = KalivTheme.colors.Border)
            Text("Hent ny model", color = KalivTheme.colors.TextHigh, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(10.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                OutlinedTextField(
                    value = pullName, onValueChange = { pullName = it },
                    placeholder = { Text("fx llama3.2:3b", fontSize = 12.sp) },
                    singleLine = true, enabled = !pulling, shape = RoundedCornerShape(12.dp),
                    modifier = Modifier.weight(1f),
                )
                Spacer(Modifier.width(8.dp))
                Button(
                    enabled = !pulling && pullName.isNotBlank(),
                    onClick = {
                        val name = pullName.trim()
                        pulling = true; pullErr = null; pullStatus = "Starter…"
                        scope.launch {
                            val client = OllamaClient(baseUrl = baseUrl, bearer = bearer)
                            val err = withContext(Dispatchers.IO) {
                                runCatching {
                                    client.pullModel(name, pullPath) { status, completed, total ->
                                        pullStatus = if (total > 0) {
                                            "$status (${completed * 100 / total}% — ${completed / 1_000_000}MB/${total / 1_000_000}MB)"
                                        } else status
                                    }
                                }.exceptionOrNull()
                            }
                            pulling = false
                            if (err != null) { pullErr = apiErrorHint(err.message); pullStatus = null }
                            else { pullStatus = "Færdig: $name"; pullName = ""; refresh() }
                        }
                    },
                ) { Text(if (pulling) "Henter…" else "Hent") }
            }
            pullStatus?.let { Text(it, color = KalivTheme.colors.Signal, fontSize = 11.sp) }
            pullErr?.let { Text("Fejl: $it", color = KalivTheme.colors.Danger, fontSize = 11.sp) }

            Spacer(Modifier.height(10.dp))
            if (loading || loadError != null) return@Column
            HorizontalDivider(Modifier.padding(vertical = 16.dp), color = KalivTheme.colors.Border)
            Text("Kører nu", color = KalivTheme.colors.TextHigh, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
            if (running.isEmpty()) {
                Text("Ingen modeller i hukommelsen", color = KalivTheme.colors.TextMuted, fontSize = 12.sp)
            } else {
                running.forEach { m ->
                    Text(m.name + " · " + modelVramText(MeasuredGigabytes.fromRigBytes(m.sizeVramBytes)), color = KalivTheme.colors.TextMuted, fontSize = 14.sp)
                }
            }

            Spacer(Modifier.height(10.dp))
            HorizontalDivider(Modifier.padding(vertical = 16.dp), color = KalivTheme.colors.Border)
            Text("Installeret", color = KalivTheme.colors.TextHigh, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
            if (installed.isEmpty()) Text("Ingen modeller installeret", color = KalivTheme.colors.TextMuted)
            installed.forEach { m ->
                Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    LineIcon(StudioIcon.Models, KalivTheme.colors.Signal)
                    Spacer(Modifier.width(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text(m.name, color = KalivTheme.colors.TextHigh, fontSize = 14.sp)
                        Text(gigabytesText(MeasuredGigabytes.fromRigBytes(m.sizeBytes)), color = KalivTheme.colors.TextMuted, fontSize = 12.sp)
                    }
                    TextButton(onClick = { confirmDelete = m.name }) { Text("Slet", color = KalivTheme.colors.Danger, fontSize = 11.sp) }
                }
            }
        }
    }

    confirmDelete?.let { name ->
        AlertDialog(
            onDismissRequest = { confirmDelete = null },
            title = { Text("Slet $name?") },
            text = { Text("Kan ikke fortrydes — modellen skal hentes igen for at bruges.", fontSize = 13.sp) },
            confirmButton = {
                TextButton(onClick = {
                    confirmDelete = null
                    scope.launch {
                        val client = OllamaClient(baseUrl = baseUrl, bearer = bearer)
                        val err = withContext(Dispatchers.IO) { runCatching { client.deleteModel(name, deletePath) }.exceptionOrNull() }
                        if (err == null) refresh() else loadError = "Modellen kunne ikke slettes. Genindlæs og prøv igen."
                    }
                }) { Text("Slet", color = KalivTheme.colors.Danger) }
            },
            dismissButton = { TextButton(onClick = { confirmDelete = null }) { Text("Annullér", color = KalivTheme.colors.TextMuted) } },
        )
    }
}

/**
 * QR til telefonen. Riggen minter EN kode og tegner den; telefonen laeser den
 * og faar felterne udfyldt — men parrer stadig ikke af sig selv.
 *
 * Adressen er det svaere: desktop'ens egen base-URL er tit 127.0.0.1, og den
 * kan telefonen ALDRIG naa. Derfor foreslaas maskinens LAN-adresser, og
 * loopback/link-local sorteres fra frem for at havne i en QR der sender
 * telefonen ingen steder.
 */
@Composable
private fun PhonePairingQrRow(localUrl: String) {
    val scope = rememberCoroutineScope()
    val port = remember(localUrl) {
        runCatching { java.net.URI(localUrl.trim()).port.takeIf { it > 0 } }.getOrNull() ?: 8080
    }
    val hosts = remember { PairingQr.localAddresses() }
    var host by remember { mutableStateOf(hosts.firstOrNull() ?: "") }
    var link by remember { mutableStateOf<String?>(null) }
    var status by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }

    Column {
        if (hosts.isEmpty()) {
            Text(
                "Der er ingen tilgængelig netværksadresse. Du kan " +
                    "indtaste koden manuelt i stedet.",
                color = KalivTheme.colors.TextMuted, fontSize = 11.sp,
            )
            return
        }
        Text(
            "Vælg en adresse, som telefonen kan nå på netværket.",
            color = KalivTheme.colors.TextMuted, fontSize = 11.sp,
        )
        Spacer(Modifier.height(6.dp))
        Column {
            hosts.forEach { h ->
                StudioAction("$h:$port", active = h == host, enabled = !busy) {
                    host = h
                    link = null
                    status = null
                }
            }
        }
        Spacer(Modifier.height(6.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            TextButton(
                onClick = {
                    if (busy) return@TextButton
                    busy = true
                    status = null
                    scope.launch {
                        val res = withContext(Dispatchers.IO) {
                            runCatching { ToolsClient(localUrl, null).mintPairingCode() }
                        }
                        busy = false
                        res.onSuccess { code ->
                            link = PairingQr.buildLink("http://$host:$port", code)
                            status = "Kode: $code \u2014 kan kun bruges én gang"
                        }.onFailure { status = "Kunne ikke lave kode: ${apiErrorHint(it.message)}" }
                    }
                },
            ) {
                Text(
                    if (busy) "Laver kode\u2026" else "Vis QR til telefonen",
                    color = KalivTheme.colors.Signal, fontSize = 12.sp,
                )
            }
            status?.let { Spacer(Modifier.width(8.dp)); Text(it, color = KalivTheme.colors.TextMuted, fontSize = 11.sp) }
        }
        link?.let { text ->
            Spacer(Modifier.height(8.dp))
            val bitmap = remember(text) { PairingQr.image(text, 320).toComposeImageBitmap() }
            Image(bitmap = bitmap, contentDescription = "QR til parring", modifier = Modifier.size(200.dp))
            Spacer(Modifier.height(4.dp))
            Text(
                "Skan i Kaliv > Par med rig > Skan QR fra riggen. Tjek adressen på telefonen og bekræft.",
                color = KalivTheme.colors.TextMuted, fontSize = 11.sp,
            )
        }
    }
}

@Composable
private fun Field(label: String, value: String, onChange: (String) -> Unit, multiline: Boolean = false) {
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        label = { Text(label, fontSize = 12.sp) },
        singleLine = !multiline, minLines = if (multiline) 4 else 1, maxLines = if (multiline) 8 else 1,
        shape = RoundedCornerShape(12.dp),
        modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
    )
}

@Composable
private fun SecretField(label: String, value: String, onChange: (String) -> Unit) {
    // Tokens are credentials: masked by default, revealed only on explicit
    // request (#779 item 4 -- the device token was readable on screen).
    var reveal by remember { mutableStateOf(false) }
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        label = { Text(label, fontSize = 12.sp) },
        singleLine = true,
        shape = RoundedCornerShape(12.dp),
        visualTransformation = if (reveal) VisualTransformation.None else PasswordVisualTransformation(),
        trailingIcon = {
            TextButton(onClick = { reveal = !reveal }) {
                Text(if (reveal) "Skjul" else "Vis", fontSize = 11.sp)
            }
        },
        modifier = Modifier.fillMaxWidth().padding(vertical = 3.dp),
    )
}

private fun recordConversationLoadFailure(error: Throwable) =
    DesktopDiagnostics.record(ConversationStoreOperation.LOAD.diagnosticName, error)

private fun recordPresetFailure(operation: PresetStoreOperation, error: Throwable) =
    DesktopDiagnostics.record(operation.diagnosticName, error)

private fun recordPresetLoadFailure(error: Throwable) = recordPresetFailure(PresetStoreOperation.LOAD, error)
