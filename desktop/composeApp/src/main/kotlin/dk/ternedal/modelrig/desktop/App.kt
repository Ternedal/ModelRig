package dk.ternedal.modelrig.desktop

import androidx.compose.foundation.background
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.semantics.Role
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.border
import androidx.compose.ui.graphics.Path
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
import androidx.compose.ui.res.painterResource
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.MaterialTheme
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
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.graphics.Color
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
import kotlinx.coroutines.delay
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
)

// U1-S3c-4: a reopened conversation as the chat shows it (DesktopRetry.restore). A failed read
// of the rig mark counts as deleted here: no retry is offered on a guess.
private fun restoredMessages(loaded: List<dk.ternedal.modelrig.desktop.data.DesktopChatDb.MsgRow>, rigDeleted: Boolean): List<UiMessage> =
    DesktopRetry.restore(loaded, rigDeleted, System.currentTimeMillis()).map { r ->
        UiMessage(r.role, r.text, at = r.at, mediaJobs = DesktopMediaContract.decodeRefs(r.mediaJobs),
            clientMessageId = r.clientMessageId, error = r.error)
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
    // The DB comes FIRST now: settings persist across launches (v1.35.0).
    // Before this, the desktop forgot everything -- URL, token, systems --
    // unless supplied via env vars every start. Env still wins as an
    // explicit override; the DB remembers what you typed.
    val db = remember { DesktopChatDb() }
    fun setting(key: String, env: String?, default: String): String =
        System.getenv(env ?: "")?.takeIf { it.isNotBlank() }
            ?: db.getSetting(key) ?: default

    var darkMode by remember { mutableStateOf(db.getSetting("darkMode") != "false") }
    KalivTheme(dark = darkMode) {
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
        var showSettings by remember { mutableStateOf(true) }
        var toolsMode by remember { mutableStateOf(db.getSetting("toolsMode") == "true") }
        var pendingCard by remember { mutableStateOf<ToolTurn?>(null) }
        // In-memory only: a confirmation continues under the exact endpoint/auth
        // snapshot that minted it. This is never persisted or rendered.
        var pendingCardTurnConfig by remember { mutableStateOf<KalivChatTurnConfig?>(null) }
        // U1-S3f-2: the record the card's turn ran with (null: unrecorded); the card is
        // confirmed with its headers, and its final answer is saved under its reply id.
        var pendingCardRecord by remember { mutableStateOf<dk.ternedal.modelrig.desktop.net.RecordedTurn?>(null) }
        // #2465: media the turn queued before the card (and before earlier cards of the same
        // chain). The rig starts a new list per call; the answer after the decision gets the union.
        var pendingCardJobs by remember { mutableStateOf<List<DesktopMediaJobRef>>(emptyList()) }
        var pendingCardError by remember { mutableStateOf<String?>(null) }
        var showAudit by remember { mutableStateOf(false) }
        var showControlCenter by remember { mutableStateOf(false) }
        var auditRows by remember { mutableStateOf(listOf<AuditEntry>()) }
        var auditError by remember { mutableStateOf<String?>(null) }
        var pairStatus by remember { mutableStateOf<String?>(null) }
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
        val chatConfirmationPresentation = presentChatConfirmation(
            hasPendingConfirmation = pendingCard != null,
            busy = busy,
        )
        val conversationBrowserPresentation = presentConversationBrowser(
            busy = busy,
            hasPendingConfirmation = pendingCard != null,
        )
        var lastSource by remember { mutableStateOf<ChatResult.Source?>(null) }
        var models by remember { mutableStateOf(listOf<String>()) }
        var modelMenuOpen by remember { mutableStateOf(false) }
        var modelError by remember { mutableStateOf<String?>(null) }
        var ragMode by remember { mutableStateOf(false) }
        var ragSources by remember { mutableStateOf(listOf<String>()) }
        var ragSourceFilter by remember { mutableStateOf<String?>(null) }
        var ragSourceMenuOpen by remember { mutableStateOf(false) }
        var ragError by remember { mutableStateOf<String?>(null) }
        var showModels by remember { mutableStateOf(false) }
        var showConvos by remember { mutableStateOf(false) }
        // Which of the three design directions (1a/1b/1c) is showing. CHAT is
        // the evolved App(); AGENT/COMPUTER are the new cockpit/computer-use
        // screens; MODELS/DOCS/SETTINGS route to the existing panels.
        var activeScreen by remember { mutableStateOf(KalivScreen.CHAT) }
        // Lifted so the title bar can show the mockup's live badge (1c).
        var computerRunning by remember { mutableStateOf(false) }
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

        fun loadModels() {
            scope.launch {
                val res = withContext(Dispatchers.IO) {
                    runCatching {
                        val path = if (localPath.contains("/api/v1/")) "/api/v1/models" else "/api/tags"
                        OllamaClient(baseUrl = localUrl, chatPath = localPath, bearer = deviceToken.ifBlank { null })
                            .listModels(path)
                    }
                }
                res.onSuccess { models = it; modelError = null }.onFailure { modelError = apiErrorHint(it.message) }
            }
        }

        fun loadRagSources() {
            scope.launch {
                val res = withContext(Dispatchers.IO) {
                    runCatching { RagClient(localUrl, deviceToken.ifBlank { null }).listSources() }
                }
                res.onSuccess { ragSources = it; ragError = null }.onFailure { ragError = apiErrorHint(it.message) }
            }
        }

        // U1-S3c-4: [retry] sends a failed or unanswered message again, under its saved id, on
        // the same path as a new message (one path, so the two cannot drift apart).
        fun send(retry: DesktopRetry.Target? = null) {
            if (retry != null && DesktopRetry.target(retryRows(messages), retry.errorIndex, busy, pendingCard != null, rigDeleted) != retry) return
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
                    messages.add(UiMessage("assistant", DesktopTurnAdmission.refusalText(result)))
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
                scope.launch {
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
                    val res = withContext(Dispatchers.IO) {
                        runCatching {
                            // U1-S4: the tools turn sends the history too; a conversation bound
                            // to another rig is not sent here (as Android, #2610 P2.5a).
                            ConversationRecording.checkBinding(db.bindingOf(cid), toolRigKey)
                            // U1-S3f-2: the rig records the tool turn (O6), as a chat turn.
                            DesktopToolTurn.run(
                                text, turnConfig.localModel,
                                stillWritable = { runCatching { !db.isRigDeleted(cid) }.getOrDefault(false) },
                                conversations = toolConversations, localIsRig = turnConfig.localPath == "/api/v1/chat",
                                conversationRef = convRef, userMessageId = toolUserMessageId, rigKey = toolRigKey,
                                binding = { db.bindingOf(cid) },
                                bind = { toolRigKey != null && db.bindRig(cid, toolRigKey) },
                            ) { record -> toolRecord = record
                            ToolsClient(turnConfig.localUrl, turnConfig.deviceToken.ifBlank { null })
                                .toolsChatStream(text, turnConfig.localModel, priorPairs, sysT,
                                    conversationImageJobs = pictureJobs, conversationId = convRef, record = record) { name ->
                                    // Riggens egen fase undervejs. En vaerktoejstur
                                    // var foer en lukket doer: een statisk tekst og
                                    // ingen tegn paa liv foer svaret landede.
                                    KalivStatus.forPhase(name)?.let { label ->
                                        scope.launch {
                                            val cur = messages[assistantIdxT]
                                            if (cur.streaming) {
                                                messages[assistantIdxT] = cur.copy(status = label)
                                            }
                                        }
                                    }
                                }
                            }
                        }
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
                                if (queued.isNotEmpty()) withContext(Dispatchers.IO) {
                                    db.addMessage(cid, "assistant", DesktopMediaContract.QUEUED_BEFORE_CARD_TEXT,
                                        DesktopMediaContract.encodeRefs(queued))
                                }
                                pendingCardError = null
                                pendingCardTurnConfig = turnConfig
                                pendingCardRecord = toolRecord
                                pendingCardJobs = emptyList()
                                pendingCard = turn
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
                                    db.addReplyAndNote(cid, plan.replyText, DesktopMediaContract.encodeRefs(jobs), plan.replyId, false, plan.note)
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
                            val ref = convRef
                            val marked = if (e.fromRig && toolRigKey != null && ref != null) {
                                withContext(Dispatchers.IO) { toolConversations.confirmGone(ref) && db.markRigDeleted(cid, toolRigKey) }
                            } else !e.fromRig
                            if (marked && convId == cid) rigDeleted = true
                        }
                    }
                    busy = false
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
            scope.launch {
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
                val err = withContext(Dispatchers.IO) {
                    runCatching {
                        if (useRag) {
                            // RAG only makes sense against the backend+worker --
                            // never local Ollama directly, never cloud.
                            val onSources: (List<String>) -> Unit = { srcs ->
                                scope.launch {
                                    val cur = messages[assistantIdx]
                                    messages[assistantIdx] = cur.copy(ragSources = srcs)
                                }
                            }
                            // Riggens egen fase erstatter klientens startgaet.
                            val onPhase: (String) -> Unit = { name ->
                                KalivStatus.forPhase(name)?.let { label ->
                                    scope.launch {
                                        val cur = messages[assistantIdx]
                                        if (cur.streaming) {
                                            messages[assistantIdx] = cur.copy(status = label)
                                        }
                                    }
                                }
                            }
                            // U1-S3c-2: the mark is read again right before the request (a sync
                            // may have marked the conversation since admission); a failed read refuses.
                            // U1-S3d: the rig records the document turn (O6), as a chat turn.
                            convRef = db.conversationRef(cid)
                            DesktopRagTurn.run(
                                RagClient(turnConfig.localUrl, turnConfig.deviceToken.ifBlank { null }),
                                text, turnConfig.localModel, srcFilter,
                                stillWritable = { runCatching { !db.isRigDeleted(cid) }.getOrDefault(false) },
                                onSources = onSources, onPhase = onPhase,
                                conversations = rigConversations, localIsRig = localIsRig,
                                conversationRef = convRef, userMessageId = userMessageId, rigKey = rigKey,
                                binding = { db.bindingOf(cid) },
                                bind = { rigKey != null && db.bindRig(cid, rigKey) },
                            ) { delta ->
                                    scope.launch {
                                        lastSource = ChatResult.Source.LOCAL
                                        val cur = messages[assistantIdx]
                                        messages[assistantIdx] = cur.copy(text = cur.text + delta, source = ChatResult.Source.LOCAL)
                                    }
                                }
                        } else {
                            convRef = db.conversationRef(cid)
                            // U1-S4: the shared turn -- binding (route-aware), recording (O6),
                            // routing and fallback (DesktopChatTurn).
                            answeredSource = DesktopChatTurn.run(
                                turnConfig, convRef, userMessageId, text, history,
                                binding = { db.bindingOf(cid) },
                                bind = { key -> db.bindRig(cid, key) },
                            ) { src, delta ->
                                answeredSource = src
                                scope.launch {
                                    lastSource = src
                                    val cur = messages[assistantIdx]
                                    messages[assistantIdx] = cur.copy(text = cur.text + delta, source = src)
                                }
                            }
                        }
                    }.exceptionOrNull()
                }
                // U1-S3c-2: the rig answered 410 for this conversation. Marked deleted (kept,
                // read-only) only when the authority's own read of it confirms the 410.
                if (err is dk.ternedal.modelrig.desktop.net.ConversationGoneException) {
                    val ref = convRef
                    val marked = if (err.fromRig && rigKey != null && ref != null) {
                        withContext(Dispatchers.IO) { rigConversations.confirmGone(ref) && db.markRigDeleted(cid, rigKey) }
                    } else !err.fromRig
                    if (marked && convId == cid) rigDeleted = true
                }
                val cur = messages[assistantIdx]
                val cancelled = err != null && cur.text.isNotEmpty()
                val msg = if (err == null) cur.text
                    else if (cur.text.isEmpty()) "Fejl: ${ChatErrorText.of(err, ::apiErrorHint)}"
                    else cur.text + "\n[afbrudt: ${ChatErrorText.of(err, ::apiErrorHint)}]"
                // U1-S3c-4: a turn that gave nothing offers "Prøv igen"; a cut-off reply is kept
                // (provisional) and the sync brings the rig's whole one.
                messages[assistantIdx] = cur.copy(text = msg, streaming = false, error = err != null && cur.text.isEmpty())
                if (err == null || cancelled) {
                    val finalText = messages[assistantIdx].text
                    withContext(Dispatchers.IO) {
                        // An interrupted reply is provisional: the rig's complete one under the
                        // same id replaces it on the next sync.
                        db.addMessage(cid, "assistant", finalText,
                            clientId = dk.ternedal.modelrig.desktop.net.ConversationClient.replyMessageId(userMessageId),
                            provisional = err != null)
                        answeredSource?.let { source ->
                            val provenance = turnConfig.completedProvenance(source)
                            // Provenance failure must not relabel an already-produced answer as interrupted.
                            // Leaving pending/previous provenance is safer than persisting a guessed route.
                            runCatching {
                                db.updateConversationRoute(cid, provenance.source, provenance.model)
                            }
                        }
                    }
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
                busy = false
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

        // Shell from the mockup: a 40dp custom title bar spans the FULL width,
        // and the three columns live below it. Each direction carries its own
        // chrome -- 1a a 246dp labelled rail, 1b/1c the 70dp icon rail -- and
        // App.kt's old tall Header is gone (it duplicated the KALIV wordmark
        // and was the reason none of the three screens read like the design).
        Column(Modifier.fillMaxSize().background(KalivTheme.colors.Graphite)) {
        KalivTitleBar(
            subtitle = when (activeScreen) {
                KalivScreen.AGENT -> "\u2014 agent"
                KalivScreen.COMPUTER -> "\u2014 computer-use"
                else -> chatRouteStatus.titleSubtitle
            },
            // Mockup 1c: an amber "Kaliv styrer skærmen" badge sits next to the
            // subtitle while a computer-use task is actually running.
            live = if (activeScreen == KalivScreen.COMPUTER && computerRunning) {
                "Kaliv styrer sk\u00e6rmen"
            } else {
                null
            },
        )
        Row(Modifier.fillMaxWidth().weight(1f)) {
            if (activeScreen == KalivScreen.CHAT) {
            KalivNavRail(
                active = desktopNavigationSelection(activeScreen, showSettings, showModels),
                onSelect = { screen ->
                    activeScreen = screen
                    // MODELS/DOCS/SETTINGS reuse the existing panels rather than
                    // being separate screens; toggle them and stay on CHAT so the
                    // chat surface (and its panel area) remains the host.
                    when (screen) {
                        KalivScreen.MODELS -> { showModels = true; showConvos = false; showSettings = false; activeScreen = KalivScreen.CHAT }
                        KalivScreen.DOCS -> { ragMode = true; loadRagSources(); activeScreen = KalivScreen.CHAT }
                        KalivScreen.SETTINGS -> { showSettings = true; showModels = false; showConvos = false; activeScreen = KalivScreen.CHAT }
                        // Chat must always be reachable: close every panel. Without
                        // this case the panels never closed and the chat surface was
                        // unreachable from the sidebar (#779 item 1).
                        KalivScreen.CHAT -> { showSettings = false; showModels = false; showConvos = false }
                        else -> {}
                    }
                },
                status = chatRouteStatus,
                // No live VRAM authority is wired into the desktop shell yet.
                // Missing measurement stays explicit instead of using reference data.
                vram = KalivVramTelemetry.Unavailable,
            )
            } else {
                KalivIconRail(
                    active = desktopNavigationSelection(activeScreen, showSettings, showModels),
                    onSelect = { screen ->
                        activeScreen = screen
                        when (screen) {
                            KalivScreen.MODELS -> { showModels = true; activeScreen = KalivScreen.CHAT }
                            KalivScreen.SETTINGS -> { showSettings = true; activeScreen = KalivScreen.CHAT }
                            KalivScreen.CHAT -> { showSettings = false; showModels = false; showConvos = false }
                            else -> {}
                        }
                    },
                )
            }
        // 1b/1c run their columns flush against the rail (each column carries
        // its own inner padding in the mockup). Only the 1a chat surface gets
        // the outer gutter.
        val flush = activeScreen == KalivScreen.AGENT || activeScreen == KalivScreen.COMPUTER
        Column(
            Modifier.weight(1f).fillMaxHeight().background(KalivTheme.colors.Graphite)
                .padding(
                    horizontal = if (flush) 0.dp else 24.dp,
                    vertical = if (flush) 0.dp else 16.dp,
                ),
        ) {
            // The tall Header is gone: the 40dp KalivTitleBar above now owns
            // the brand, and the rail owns navigation. Keeping both put the
            // wordmark on screen twice.

            // The AGENT (1b) and COMPUTER (1c) screens replace the chat surface
            // entirely; they carry their own composers and lifecycle. The chat
            // screen (1a) keeps the existing toolbar + message list + composer.
            if (activeScreen == KalivScreen.AGENT) {
                // Two cockpits, one screen. The Agent 3 one is the surface the
                // design actually describes -- it is the only one that can know
                // a plan's total up front -- but Agent 3 is still served behind
                // KALIV_AGENT3_ENABLED, sits under /experimental/, and the
                // readiness page refuses activation without a physical report.
                // So it is opt-in per Sol's line: build 1b against Agent 3 now,
                // as a developer cockpit; do not move normal chat off V2 until
                // the rig has validated it and Anders activates it explicitly.
                if (agent3Cockpit) {
                    KalivAgentCockpitA3(
                        baseUrl = localUrl,
                        bearer = deviceToken.ifBlank { null },
                    )
                } else {
                    KalivAgentCockpit(
                        baseUrl = localUrl,
                        bearer = deviceToken.ifBlank { null },
                        model = localModel,
                        system = localSystem.trim().takeIf { it.isNotEmpty() },
                    )
                }
            } else if (activeScreen == KalivScreen.COMPUTER) {
                KalivComputerUse(
                    onRunningChange = { computerRunning = it },
                )
            } else {
            // Panel toggles live ABOVE the panels and are never pushed out of
            // view. The original layout put the settings card first and its
            // close-button below it -- once the card grew taller than the
            // window (no scrolling existed), the close-button and everything
            // else became unreachable. Found by Anders on Windows (v0.20.9
            // jar, 980x720 default window): a genuine soft-lock this
            // session's headless smoke tests could never catch.
            // Compact toolbar: same state and behavior as the four old rows
            // (nav links, model row, RAG switch, tools switch) -- only the chrome
            // changed, mirroring the Android header's chips.
            val toolsReady = localPath.contains("/api/v1/") && deviceToken.isNotBlank()
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                ToolbarChip(CONVERSATION_BROWSER_LABEL, active = showConvos, filled = false) {
                    showConvos = true
                    showSettings = false
                    showModels = false
                }
                Spacer(Modifier.width(6.dp))
                Box {
                    ToolbarChip(presentLocalModelSelectorLabel(localModel), filled = false) { modelMenuOpen = true }
                    DropdownMenu(expanded = modelMenuOpen, onDismissRequest = { modelMenuOpen = false }) {
                        DropdownMenuItem(
                            text = { Text("\u21bb Genindl\u00e6s modeller", color = KalivTheme.colors.Signal, fontSize = 13.sp) },
                            onClick = { loadModels() },
                        )
                        if (models.isNotEmpty()) HorizontalDivider()
                        models.forEach { m ->
                            DropdownMenuItem(
                                text = {
                                    Text(
                                        (if (m == localModel) "\u25c8  " else "     ") + m,
                                        color = if (m == localModel) KalivTheme.colors.Signal else KalivTheme.colors.TextHigh,
                                    )
                                },
                                onClick = { persist("localModel", m) { localModel = m }; modelMenuOpen = false },
                            )
                        }
                    }
                }
                Spacer(Modifier.width(6.dp))
                ToolbarChip(if (ragMode) "RAG: Til" else "RAG: Fra", active = ragMode, filled = false) { ragMode = !ragMode; if (ragMode) loadRagSources() }
                if (ragMode) {
                    Spacer(Modifier.width(6.dp))
                    Box {
                        ToolbarChip(ragSourceFilter?.let { "Kilde: $it \u25be" } ?: "Alle kilder \u25be") { ragSourceMenuOpen = true }
                        DropdownMenu(expanded = ragSourceMenuOpen, onDismissRequest = { ragSourceMenuOpen = false }) {
                            DropdownMenuItem(text = { Text("\u21bb Genindl\u00e6s kilder", color = KalivTheme.colors.Signal, fontSize = 13.sp) }, onClick = { loadRagSources() })
                            HorizontalDivider()
                            DropdownMenuItem(text = { Text("Alle kilder") }, onClick = { ragSourceFilter = null; ragSourceMenuOpen = false })
                            if (ragSources.isNotEmpty()) {
                                ragSources.forEach { src ->
                                    DropdownMenuItem(text = { Text(src) }, onClick = { ragSourceFilter = src; ragSourceMenuOpen = false })
                                }
                            } else {
                                DropdownMenuItem(text = { Text("(ingen kilder ingesteret endnu)") }, onClick = { ragSourceMenuOpen = false })
                            }
                        }
                    }
                }
                Spacer(Modifier.width(6.dp))
                ToolbarChip(
                    if (toolsMode && toolsReady) "Tools: Til" else "Tools: Fra",
                    active = toolsMode && toolsReady, enabled = toolsReady, filled = false,
                ) {
                    val next = !toolsMode; persist("toolsMode", next.toString()) { toolsMode = next }
                }
                Spacer(Modifier.weight(1f))
                // Mockup 1a puts a status readout at the right end of the
                // toolbar ("● RIG · 512 tok/s"). The dot + backend is a real
                // signal (which side served the last reply), so it is shown;
                // the throughput figure is NOT -- the app does not measure it
                // yet, and printing the mockup's 512 would be a made-up number
                // sitting where a live one belongs.
                lastSource?.let { src ->
                    val onRig = src == ChatResult.Source.LOCAL
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Box(
                            Modifier.size(7.dp).clip(CircleShape)
                                .background(if (onRig) KalivTheme.colors.Success else KalivTheme.colors.Amber),
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(
                            if (onRig) "RIG" else "CLOUD",
                            color = KalivTheme.colors.TextMuted,
                            fontSize = 11.5.sp,
                        )
                    }
                    Spacer(Modifier.width(12.dp))
                }
                ToolbarChip(
                    "Control Center",
                    enabled = deviceToken.isNotBlank(),
                    filled = false,
                ) { showControlCenter = true }
                Spacer(Modifier.width(8.dp))
                ToolbarChip("Handlingslog", filled = false) { showAudit = true }
                Spacer(Modifier.width(8.dp))
                ToolbarChip(if (darkMode) "Lys tilstand" else "M\u00f8rk tilstand", filled = false) {
                    val next = !darkMode; persist("darkMode", next.toString()) { darkMode = next }
                }
            }
            modelError?.let { Text("Modeller: $it", color = KalivTheme.colors.Danger, fontSize = 11.sp) }
            ragError?.let { Text("RAG-kilder: $it", color = KalivTheme.colors.Danger, fontSize = 11.sp) }
            settingsError?.let { Text("Indstillinger: $it", color = KalivTheme.colors.Danger, fontSize = 11.sp) }
            if (!toolsReady) {
                Text(
                    "Tools kr\u00e6ver backend-sti (/api/v1/\u2026) og parring \u2014 se \u2699 Indstillinger",
                    color = KalivTheme.colors.TextMuted, fontSize = 11.sp,
                )
            }
            Spacer(Modifier.height(8.dp))

            // Exactly one weighted child at a time: either the (scrollable)
            // panel area or the chat list. Panels can grow to any height at
            // any window size without pushing the input row or their own
            // close-buttons out of reach; verticalScroll never wraps the
            // LazyColumn, so there's no same-direction nested-scroll conflict.
            val panelsOpen = showSettings || showConvos || showModels
            if (panelsOpen) {
                Column(Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState())) {
                    if (showConvos) {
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
                                            showConvos = false
                                            restoreMissingMedia(id)
                                        }
                                    }
                                }
                            },
                            onNew = {
                                if (presentConversationBrowser(busy, pendingCard != null).contextMutationEnabled) {
                                    conversationPublicationEpoch.advance()
                                    lastSource = null
                                    messages.clear()
                                    convId = null
                                    showConvos = false
                                }
                            },
                        )
                        Spacer(Modifier.height(8.dp))
                    }
                    if (showSettings) {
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
                                pairStatus = "parrer…"
                                scope.launch {
                                    val res = withContext(Dispatchers.IO) {
                                        runCatching { ToolsClient(localUrl, null).pair("Kaliv Desktop") }
                                    }
                                    res.onSuccess { token ->
                                        pairStatus = if (persist("deviceToken", token) { deviceToken = token }) {
                                            "Parret ✓ — token gemt"
                                        } else {
                                            "Parret, men tokenet kunne ikke gemmes sikkert"
                                        }
                                    }.onFailure {
                                        pairStatus = "Parring fejlede: ${apiErrorHint(it.message)}"
                                    }
                                }
                            },
                            pairStatus = pairStatus,
                            agent3Cockpit = agent3Cockpit,
                            onAgent3Cockpit = {
                                agent3Cockpit = it
                                db.putSetting("agent3Cockpit", it.toString())
                            },
                        )
                        Spacer(Modifier.height(8.dp))
                    }
                    if (showModels) {
                        ModelsPanel(
                            baseUrl = localUrl,
                            isBackend = localPath.contains("/api/v1/"),
                            bearer = deviceToken.ifBlank { null },
                            onModelsChanged = { models = it },
                        )
                    }
                }
            } else {
                // Center the conversation in wide windows instead of letting it
                // sprawl edge-to-edge -- the single biggest "designed vs form"
                // signal at desktop sizes.
                // #2419: the media bubbles ask the same rig, with the same device token, as
                // the tools turn that queued the job. No usable address -> no client; the
                // bubble says so instead of guessing.
                val mediaSource: DesktopMediaSource? = remember(localUrl, deviceToken) {
                    runCatching { DesktopMediaClient(localUrl, deviceToken.ifBlank { null }) }.getOrNull()
                }
                Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.TopCenter) {
                    LazyColumn(Modifier.fillMaxHeight().widthIn(max = 920.dp).fillMaxWidth()) {
                        itemsIndexed(messages) { i, m ->
                            // U1-S3c-4: only a bubble with a retry to run shows "Prøv igen".
                            val target = if (m.error) DesktopRetry.target(retryRows(messages), i, busy, pendingCard != null, rigDeleted) else null
                            MessageBubble(m, mediaSource, onRetry = target?.let { t -> { send(t) } })
                        }
                    }
                }
            }

            Spacer(Modifier.height(8.dp))
            // Composer per the design guide: min-88dp, radius 20, 1dp border via
            // the field shape, multi-line, placeholder "Skriv til Kaliv …"
            // (checklist requirement), 44dp send control (radius 16). NOTE:
            // v1.57.0's release notes claimed a pill input, but that patch
            // silently failed to apply (escape-vs-real-char mismatch in the
            // search anchor) -- THIS is the first shipped composer redesign.
            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                Row(
                    verticalAlignment = Alignment.Bottom,
                    modifier = Modifier.widthIn(max = 920.dp).fillMaxWidth(),
                ) {
                    OutlinedTextField(
                        value = input,
                        onValueChange = { input = it },
                        modifier = Modifier.weight(1f).heightIn(min = 88.dp),
                        placeholder = {
                            Text(
                                if (rigDeleted) "Samtalen er slettet på rig'en. Den kan læses her, men ikke skrives i."
                                else "Skriv til Kaliv …",
                                color = KalivTheme.colors.TextMuted,
                            )
                        },
                        enabled = chatConfirmationPresentation.newTurnEnabled && !rigDeleted,
                        maxLines = 5,
                        shape = RoundedCornerShape(20.dp),
                    )
                    Spacer(Modifier.width(10.dp))
                    val canSend = chatConfirmationPresentation.newTurnEnabled && input.isNotBlank() && !rigDeleted
                    Box(
                        Modifier.size(44.dp)
                            .clip(RoundedCornerShape(16.dp))
                            .background(if (canSend) KalivTheme.colors.Signal else KalivTheme.colors.SurfaceHigh)
                            .border(1.dp, if (canSend) KalivTheme.colors.Signal else KalivTheme.colors.Border, RoundedCornerShape(16.dp))
                            .clickable(
                                enabled = canSend,
                                onClickLabel = if (busy) "Sender" else "Send",
                                role = Role.Button,
                            ) { send() },
                        contentAlignment = Alignment.Center,
                    ) {
                        if (busy) Text("…", color = KalivTheme.colors.TextMuted)
                        else SendGlyphDesktop(if (canSend) Color(0xFFF3EFE6) else KalivTheme.colors.TextMuted)
                    }
                }
            }
            } // end else (chat screen 1a)
        }
            // 1a right-hand context panel: only on the chat screen, and only
            // when no full-width panel (settings/models/convos) is open, so it
            // never fights the scrollable panel area for width.
            if (activeScreen == KalivScreen.CHAT && !(showSettings || showConvos || showModels)) {
                KalivContextPanel(
                    ragOn = ragMode,
                    onToggleRag = { ragMode = !ragMode; if (ragMode) loadRagSources() },
                    docs = ragSources.map { s ->
                        val kind = s.substringAfterLast('.', "").uppercase().take(3).ifBlank { "DOC" }
                        RagDocRow(kind = kind, name = s, size = "")
                    },
                    onAddDocument = { ragMode = true; loadRagSources() },
                    // There is no response-performance measurement pipeline yet.
                    // Missing evidence is an explicit state, never demo telemetry.
                    performance = KalivPerformanceTelemetry.Unavailable,
                )
            }
        } // end Row (three columns)
        } // end Column (title bar + columns)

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
                // conversation is read-only, so nothing is sent for it. A failed read refuses too.
                if (runCatching { db.isRigDeleted(convId) }.getOrDefault(true)) {
                    pendingCardError = dk.ternedal.modelrig.desktop.net.ConversationGoneException.TEXT
                    rigDeleted = true
                    return
                }
                pendingCardError = null
                busy = true
                // The conversation this decision belongs to, captured before the request.
                val ownerConv = convId
                scope.launch {
                    val res = withContext(Dispatchers.IO) {
                        runCatching {
                            ToolsClient(
                                confirmationConfig.localUrl,
                                confirmationConfig.deviceToken.ifBlank { null },
                            ).toolsConfirm(id, approve, record = pendingCardRecord)
                        }
                    }
                    res.onSuccess { next ->
                        // Approve/deny and chained confirmations are served by
                        // the same rig endpoint captured for the originating turn.
                        lastSource = ChatResult.Source.LOCAL
                        // #2166 A: an approved timer is set here, on this pc, before anything else;
                        // the chat says "sat" only for a timer that is armed and saved. The line
                        // belongs to the conversation that proposed the card (#2537 review).
                        val timerActions = next.clientActions()
                        if (timerActions.isNotEmpty()) {
                            val line = withContext(Dispatchers.IO) {
                                timerActions.joinToString("\n") { a ->
                                    DesktopTimers.text(DesktopTimersHost.shared.set(a), a)
                                }
                            }
                            TimerConfirmLine.deliver(
                                line, ownerConv, currentConv = { convId },
                                show = { messages.add(UiMessage("assistant", it, source = toolsReplySource())) },
                                persist = { conv, text -> withContext(Dispatchers.IO) { db.addMessage(conv, "assistant", text) } },
                            )
                        }
                        if (next.status == "confirmation_required") {
                            // A chained write gets its own authoritative card. One
                            // approval never authorises the next write.
                            pendingCard = next
                            // Queued between two cards: saved and shown now, for the same reason.
                            val between = DesktopMediaContract.across(pendingCardJobs, next.mediaJobRefs())
                            pendingCardJobs = emptyList()
                            if (between.isNotEmpty()) {
                                messages.add(UiMessage("assistant", DesktopMediaContract.QUEUED_BEFORE_CARD_TEXT, mediaJobs = between,
                                    source = toolsReplySource()))
                                val cidNow = convId
                                if (cidNow != null) withContext(Dispatchers.IO) {
                                    db.addMessage(cidNow, "assistant", DesktopMediaContract.QUEUED_BEFORE_CARD_TEXT,
                                        DesktopMediaContract.encodeRefs(between))
                                }
                            }
                            pendingCardError = null
                        } else {
                            // Only a successful worker acknowledgement may clear the card.
                            val cardRecord = pendingCardRecord
                            pendingCard = null
                            pendingCardTurnConfig = null
                            pendingCardRecord = null
                            pendingCardError = null
                            // answerText, as for an ordinary turn (#2585): shown and saved.
                            val text = next.answerText(if (approve) "Udført." else "Afvist.")
                            // A turn that continued after the approval may have queued media too,
                            // and what it queued before the card is already rendering.
                            val jobs = DesktopMediaContract.across(pendingCardJobs, next.mediaJobRefs())
                            pendingCardJobs = emptyList()
                            messages.add(UiMessage("assistant", text, mediaJobs = jobs, mediaNotice = next.mediaRefusalNotice(),
                                source = toolsReplySource()))
                            val cid = convId
                            if (cid != null) withContext(Dispatchers.IO) {
                                // U1-S3f-2: the confirmation's final answer of a recorded turn under the
                                // reply id the rig records it under; the refused-call line a note.
                                val plan = DesktopToolSave.plan(
                                    shown = text, recorded = cardRecord != null, answer = next.answer,
                                    followUp = next.refusalNotice(),
                                    replyId = cardRecord?.let {
                                        dk.ternedal.modelrig.desktop.net.ConversationClient.replyMessageId(it.clientMessageId)
                                    }.orEmpty(),
                                )
                                db.addReplyAndNote(cid, plan.replyText, DesktopMediaContract.encodeRefs(jobs), plan.replyId, false, plan.note)
                            }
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
                            messages.add(UiMessage("assistant", text, mediaJobs = jobs, source = toolsReplySource()))
                            val cid = convId
                            if (cid != null) withContext(Dispatchers.IO) {
                                db.addMessage(cid, "assistant", text, DesktopMediaContract.encodeRefs(jobs))
                            }
                            pendingCard = null
                            pendingCardTurnConfig = null
                            pendingCardRecord = null
                            pendingCardError = null
                            pendingCardJobs = emptyList()
                        }
                    }
                    busy = false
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

        if (showControlCenter) {
            DesktopControlCenterDialog(
                baseUrl = localUrl,
                token = deviceToken,
                onDismiss = { showControlCenter = false },
            )
        }

        if (showAudit) {
            LaunchedEffect(Unit) {
                val res = withContext(Dispatchers.IO) {
                    runCatching { ToolsClient(localUrl, deviceToken.ifBlank { null }).toolsAudit(50) }
                }
                res.onSuccess { auditRows = it; auditError = null }
                    .onFailure { auditError = apiErrorHint(it.message) }
            }
            DesktopAuditDialog(
                rows = auditRows,
                error = auditError,
                onDismiss = { showAudit = false },
            )
        }
    }
}

/**
 * Conversation browser: list, open, start new, delete. Deliberately scoped to
 * ONLY this confirmed-safe feature set (matches Android's original 0.16.0
 * conversation list, not the newer 0.20.6 search/rename/share) -- that newer
 * feature hasn't been on-device confirmed yet, and copying an unconfirmed UI
 * pattern to a second client is exactly the mistake the preset saga taught
 * to avoid. Closes desktop's only remaining gap versus Android: previously
 * this client only silently resumed the latest conversation with no way to
 * browse, switch, or clean up older ones.
 */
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
    LaunchedEffect(Unit) {
        val client = syncClient ?: return@LaunchedEffect
        val key = syncRigKey ?: return@LaunchedEffect
        val pulled = withContext(Dispatchers.IO) { runCatching { ConversationSync.pull(client, db.syncLocal(), key) }.getOrNull() }
        if (pulled != null && (pulled.conversationsCreated > 0 || pulled.messagesAdded > 0 || pulled.messagesReplaced > 0 || pulled.markedDeleted > 0)) {
            listState = loadConversationList(::recordConversationLoadFailure) { db.listConversations() }
        }
        // U1-S3c-2: one the rig reported deleted may be the one on screen.
        if (pulled != null && pulled.markedDeleted > 0) onMarked()
    }
    val convos = listState.conversations
    var panelError by remember {
        mutableStateOf(if (listState is ConversationListState.Failed) presentConversationStoreError(ConversationStoreOperation.LOAD) else null)
    }
    var query by remember { mutableStateOf("") }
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

    Box(Modifier.clip(RoundedCornerShape(12.dp)).background(KalivTheme.colors.Surface).fillMaxWidth().padding(14.dp)) {
        Column {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Samtaler", color = KalivTheme.colors.TextHigh, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.weight(1f))
                TextButton(
                    enabled = presentation.contextMutationEnabled,
                    onClick = { if (presentation.contextMutationEnabled) onNew() },
                ) {
                    Text("+ Ny", color = if (presentation.contextMutationEnabled) KalivTheme.colors.Signal else KalivTheme.colors.TextMuted, fontSize = 12.sp)
                }
            }
            panelError?.let { Spacer(Modifier.height(4.dp)); Text(it, color = KalivTheme.colors.Danger, fontSize = 11.sp) }
            presentation.lockMessage?.let {
                Spacer(Modifier.height(4.dp))
                Text(it, color = KalivTheme.colors.TextMuted, fontSize = 11.sp)
            }
            Spacer(Modifier.height(8.dp))
            OutlinedTextField(
                value = query, onValueChange = { query = it },
                placeholder = { Text("Søg i titler…", fontSize = 12.sp, color = KalivTheme.colors.TextMuted) },
                singleLine = true, modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(8.dp))
            if (listState is ConversationListState.Failed) {
                // The error line above already says what happened; no "none yet" on top of it.
            } else if (convos.isEmpty()) {
                Text("Ingen samtaler endnu", color = KalivTheme.colors.TextMuted, fontSize = 13.sp)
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
                                Text(c.title.ifBlank { "(uden titel)" }, color = KalivTheme.colors.TextHigh, fontSize = 13.sp, maxLines = 1)
                                Text(
                                    "${presentConversationSource(c.source)} · ${fmt.format(Date(c.updatedAt))}" +
                                        (if (c.rigDeletedAt != null) " · slettet på rig'en (kun læsning)" else ""),
                                    color = KalivTheme.colors.TextMuted, fontSize = 11.sp,
                                )
                            }
                            TextButton(onClick = { renamingId = c.id; renameText = c.title }) {
                                Text("✎", color = KalivTheme.colors.Signal, fontSize = 13.sp)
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
                            TextButton(
                                enabled = presentation.contextMutationEnabled,
                                onClick = {
                                    if (presentation.contextMutationEnabled) {
                                        runCatching {
                                            db.deleteConversation(c.id)
                                            // Every successful delete invalidates pending conversation
                                            // loads; the parent clears the view as well when this was active.
                                            onDeleted(c.id)
                                            listState = loadConversationList(::recordConversationLoadFailure) { db.listConversations() }
                                            panelError = if (listState is ConversationListState.Failed) presentConversationStoreError(ConversationStoreOperation.LOAD) else null
                                        }.onFailure {
                                            DesktopDiagnostics.record(ConversationStoreOperation.DELETE.diagnosticName, it)
                                            panelError = presentConversationStoreError(ConversationStoreOperation.DELETE)
                                        }
                                    }
                                },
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
private fun Header(
    dark: Boolean,
    showConvos: Boolean, onConvos: () -> Unit,
    showModels: Boolean, onModels: () -> Unit,
    showSettings: Boolean, onSettings: () -> Unit,
) {
    // Brand row per the design guide: ankh in a bordered 40dp chip + the serif
    // letter-spaced KALIV wordmark (EB Garamond isn't shipped as a file, so
    // platform serif approximates it) left; primary navigation as pills right.
    // Handlingslog/dark-mode moved DOWN to the context bar (guide's row 2).
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
        Box(
            Modifier.size(40.dp)
                .clip(RoundedCornerShape(14.dp))
                .background(KalivTheme.colors.SurfaceHigh)
                .border(1.dp, KalivTheme.colors.Border, RoundedCornerShape(14.dp)),
            contentAlignment = Alignment.Center,
        ) {
            kalivSymbolPainter(dark)?.let {
                Image(painter = it, contentDescription = null, modifier = Modifier.size(24.dp))
            }
        }
        Spacer(Modifier.width(12.dp))
        Text(
            "KALIV",
            color = KalivTheme.colors.TextHigh,
            fontSize = 28.sp,
            fontFamily = FontFamily.Serif,
            fontWeight = FontWeight.Medium,
            letterSpacing = 6.sp,
        )
        Spacer(Modifier.weight(1f))
        ToolbarChip("Samtaler", active = showConvos, onClick = onConvos)
        Spacer(Modifier.width(8.dp))
        ToolbarChip("Modelstyring", active = showModels, onClick = onModels)
        Spacer(Modifier.width(8.dp))
        ToolbarChip("Indstillinger", active = showSettings, onClick = onSettings)
    }
}


// A compact pill chip -- the desktop counterpart of the Android header chips.
// One row of these replaces the four stacked rows of raw switches and text
// links that made the window read as a 2005 settings form.
@Composable
private fun ToolbarChip(
    label: String,
    active: Boolean = false,
    enabled: Boolean = true,
    // Guide distinction: primary nav fills bronze when active; context chips
    // (Model/RAG/Tools/utilities) stay outlined and mark "on" with bronze text.
    filled: Boolean = true,
    onClick: () -> Unit,
) {
    val shape = RoundedCornerShape(14.dp)
    val bg = if (active && filled) KalivTheme.colors.Signal else KalivTheme.colors.SurfaceHigh
    Box(
        Modifier.clip(shape)
            .background(bg)
            .border(1.dp, if (active && filled) KalivTheme.colors.Signal else KalivTheme.colors.Border, shape)
            .clickable(enabled = enabled, onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 10.dp),
    ) {
        Text(
            label,
            color = when {
                active && filled -> Color(0xFFF3EFE6)
                active -> KalivTheme.colors.Signal
                enabled -> KalivTheme.colors.TextHigh
                else -> KalivTheme.colors.TextMuted
            },
            fontSize = 14.sp,
            fontWeight = FontWeight.Medium,
        )
    }
}

@Composable
private fun SendGlyphDesktop(color: Color) {
    Canvas(Modifier.size(18.dp)) {
        val path = Path().apply {
            moveTo(0f, 0f)
            lineTo(size.width, size.height / 2f)
            lineTo(0f, size.height)
            lineTo(size.width * 0.22f, size.height / 2f)
            close()
        }
        drawPath(path, color = color)
    }
}

@Composable
private fun MessageBubble(m: UiMessage, mediaSource: DesktopMediaSource? = null, onRetry: (() -> Unit)? = null) {
    val isUser = m.role == "user"
    // Design guide (assets/design/kaliv-ui-guide): assistant messages carry an
    // identity row ("ankh Kaliv · 14:32", meta 12sp muted) above a SURFACE
    // bubble with a 1dp border, uniform radius 16, max 780dp; the user's is
    // bronze with ivory ink, max 620dp, right-aligned, no identity row. Body
    // is 16sp at 1.55 line-height (25sp). The old ankh-tail corner and the
    // 640dp shared cap are replaced by the guide's values.
    val bg = if (isUser) KalivTheme.colors.Signal else KalivTheme.colors.Surface
    val fg = if (isUser) Color(0xFFF3EFE6) else KalivTheme.colors.TextHigh
    val srcBit = when (m.source) {
        ChatResult.Source.CLOUD -> "☁ cloud · "
        ChatResult.Source.LOCAL -> "◈ rig · "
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
            Modifier.widthIn(max = if (isUser) 460.dp else 620.dp),
            horizontalAlignment = if (isUser) Alignment.End else Alignment.Start,
        ) {
            if (!isUser) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    kalivSymbolPainter(KalivTheme.colors.isDark)?.let {
                        Image(painter = it, contentDescription = null, modifier = Modifier.size(14.dp))
                        Spacer(Modifier.width(5.dp))
                    }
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
                    .border(1.dp, if (isUser) KalivTheme.colors.Signal else KalivTheme.colors.Border, shape)
                    .padding(16.dp),
            ) {
                Column {
                    if (!isUser && m.ragSources.isNotEmpty()) {
                        Row(Modifier.padding(bottom = 6.dp)) {
                            m.ragSources.distinct().take(4).forEach { s ->
                                Box(
                                    Modifier.clip(RoundedCornerShape(999.dp))
                                        .background(KalivTheme.colors.SurfaceHigh)
                                        .border(1.dp, KalivTheme.colors.Border, RoundedCornerShape(999.dp))
                                        .padding(horizontal = 8.dp, vertical = 3.dp),
                                ) {
                                    Text(s, fontSize = 10.sp, color = KalivTheme.colors.TextMuted)
                                }
                                Spacer(Modifier.width(4.dp))
                            }
                        }
                    }
                    when {
                        isUser -> Text(m.text, color = fg, fontSize = 16.sp, lineHeight = 25.sp)
                        m.streaming && m.text.isEmpty() -> DesktopThinking(m.status)
                        m.streaming -> Text(m.text + "▍", color = fg, fontSize = 16.sp, lineHeight = 25.sp)
                        else -> MarkdownText(m.text, color = fg)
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

// The Kaliv thinking animation in the assistant bubble while the reply is still
// empty -- the desktop counterpart of the mobile ThinkingIndicator. The asset is
// an animated WebP; painterResource draws only the first frame, so on desktop we
// decode the frames and drive them with a small timer.
@Composable
private fun DesktopThinking(status: String = KalivStatus.THINKING) {
    // Compose Desktop's painterResource only draws the FIRST frame of an animated
    // WebP, so the old version sat frozen. Instead of fighting the image decoder,
    // draw the animation natively: the still Kaliv ankh with 12 bronze/gold
    // particles orbiting as a loading ring (the source design), on a 1.28s loop.
    // This is guaranteed to animate on the JVM and is crisp at any size.
    val ankh = kalivSymbolPainter(KalivTheme.colors.isDark)

    val transition = rememberInfiniteTransition(label = "thinking")
    val angle by transition.animateFloat(
        initialValue = 0f, targetValue = 360f,
        animationSpec = infiniteRepeatable(
            animation = tween(1280, easing = LinearEasing),
            repeatMode = RepeatMode.Restart,
        ),
        label = "orbit",
    )

    val bronze = KalivTheme.colors.Signal
    val gold = KalivTheme.colors.Amber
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
                        color = (if (i % 2 == 0) bronze else gold).copy(alpha = alpha),
                        radius = dotR,
                        center = Offset(px, py),
                    )
                }
            }
            if (ankh != null) {
                Image(ankh, contentDescription = "tænker", modifier = Modifier.size(22.dp))
            }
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
    agent3Cockpit: Boolean, onAgent3Cockpit: (Boolean) -> Unit,
) {
    Box(Modifier.clip(RoundedCornerShape(12.dp)).background(KalivTheme.colors.Surface).fillMaxWidth().padding(14.dp)) {
        Column {
            Text("Forbindelse", color = KalivTheme.colors.TextHigh, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(6.dp))
            Field("Base-URL (Ollama direkte, eller rig'ens backend :8080)", localUrl, onLocalUrl)
            Field("Lokal chat-sti (/api/chat direkte · /api/v1/chat via backend)", localPath, onLocalPath)
            Field("Lokal model", localModel, onLocalModel)
            SecretField("Enhedstoken (kun ved brug af backenden)", token, onToken)
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = onPair) { Text("Par med rig (dev-mode)", color = KalivTheme.colors.Signal, fontSize = 12.sp) }
                pairStatus?.let { Spacer(Modifier.width(8.dp)); Text(it, color = KalivTheme.colors.TextMuted, fontSize = 11.sp) }
            }
            Spacer(Modifier.height(8.dp))
            PhonePairingQrRow(localUrl)
            Field("System-instruktion, lokal (valgfri)", localSystem, onLocalSystem)
            PresetRow(db, "rig", localSystem, onLocalSystem)
            Spacer(Modifier.height(8.dp))
            Spacer(Modifier.height(10.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                PillToggle(agent3Cockpit, label = "Agent 3-cockpit") { onAgent3Cockpit(!agent3Cockpit) }
                Spacer(Modifier.width(10.dp))
                Column {
                    Text("Agent-skaerm bruger Agent 3 (udvikler)", color = KalivTheme.colors.TextHigh, fontSize = 13.sp)
                    Text(
                        "Agent 3 kender hele planen paa forhaand. Kraever KALIV_AGENT3_ENABLED=1 " +
                            "paa riggen; normal chat bliver paa V2 uanset.",
                        color = KalivTheme.colors.TextMuted, fontSize = 11.sp,
                    )
                }
            }
            Spacer(Modifier.height(10.dp))
            Text("Ollama Cloud-fallback", color = KalivTheme.colors.Amber, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(6.dp))
            Field("OLLAMA_API_KEY", cloudKey, onCloudKey)
            Field("Cloud-model (fx gpt-oss:120b-cloud)", cloudModel, onCloudModel)
            Field("System-instruktion, cloud (valgfri)", cloudSystem, onCloudSystem)
            PresetRow(db, "cloud", cloudSystem, onCloudSystem)
            Spacer(Modifier.height(4.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Switch(checked = preferLocal, onCheckedChange = onPreferLocal)
                Spacer(Modifier.width(8.dp))
                Text("Foretræk lokal, brug cloud som fallback", color = KalivTheme.colors.TextMuted, fontSize = 13.sp)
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
private fun apiErrorHint(raw: String?): String {
    val msg = raw.orEmpty()
    return when {
        // Ported from Android's friendlyError (v1.34.9): name the REAL cause.
        // "Tool layer disabled" masquerading as a timeout cost a whole hunt.
        msg.contains("tool layer is disabled") || msg.contains("(403)") ->
            "Tool-laget er slået fra på rig'en. Start workeren med KALIV_TOOLS_ENABLED=1."
        msg.contains("(401)") || msg.contains("401") ->
            "Ikke godkendt (401). Parringen mangler eller er udløbet — brug \"Par med rig\" under Indstillinger."
        msg.contains("(404)") ->
            "Ikke fundet (404). Tjek modelnavn og at stien er /api/v1/… mod backenden."
        msg.contains("(502)") || msg.contains("(503)") ->
            "Rig'en/Ollama svarer ikke (502/503). Tjek at stakken kører — start-kaliv.bat viser /health/full."
        msg.contains("timed out", ignoreCase = true) || msg.contains("HttpTimeout", ignoreCase = true) ->
            "Tidsudløb — modellen svarede ikke i tide. Første kolde load kan tage tid; prøv igen."
        msg.contains("Connection refused", ignoreCase = true) || msg.contains("ConnectException") ->
            "Kan ikke nå adressen. Kører serveren, og er URL'en rigtig (Tailscale-IP hvis WiFi er slået fra)?"
        msg.isEmpty() -> "ukendt fejl"
        // Only the clients' own vocabulary passes; anything else is neutral.
        else -> ClientErrorCopy.boundedOrNeutral(msg)
    }
}

@Composable
private fun ModelsPanel(baseUrl: String, isBackend: Boolean, bearer: String?, onModelsChanged: (List<String>) -> Unit) {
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

    fun refresh() {
        scope.launch {
            val client = OllamaClient(baseUrl = baseUrl, bearer = bearer)
            val res = withContext(Dispatchers.IO) {
                runCatching { client.listModelsDetailed(tagsPath) to client.listRunningModels(runningPath) }
            }
            res.onSuccess { (i, r) ->
                installed = i; running = r; loadError = null
                onModelsChanged(i.map { it.name })
            }.onFailure { loadError = apiErrorHint(it.message) }
        }
    }
    // Re-fetch when the connection settings change -- keyed on the actual
    // inputs instead of Unit, so a token pasted AFTER the panel was opened
    // clears the stale 401 by itself (bit Anders live 6/7-2026: the panel
    // kept showing its first, pre-token failure until a manual refresh).
    // The 400 ms delay is a debounce: these params change per KEYSTROKE
    // while typing in settings, and LaunchedEffect cancels the previous
    // block on every key change, so only the settled value fires a request.
    LaunchedEffect(baseUrl, isBackend, bearer) {
        delay(400)
        refresh()
    }

    Box(Modifier.clip(RoundedCornerShape(12.dp)).background(KalivTheme.colors.Surface).fillMaxWidth().padding(14.dp)) {
        Column {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Modelstyring", color = KalivTheme.colors.TextHigh, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.weight(1f))
                TextButton(onClick = { refresh() }) { Text("Genindlæs", color = KalivTheme.colors.Signal, fontSize = 12.sp) }
            }
            loadError?.let { Spacer(Modifier.height(4.dp)); Text("Fejl: $it", color = KalivTheme.colors.Danger, fontSize = 11.sp) }
            Spacer(Modifier.height(10.dp))

            Text("Hent ny model", color = KalivTheme.colors.TextMuted, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
            Row(verticalAlignment = Alignment.CenterVertically) {
                OutlinedTextField(
                    value = pullName, onValueChange = { pullName = it },
                    placeholder = { Text("fx llama3.2:3b", fontSize = 12.sp) },
                    singleLine = true, enabled = !pulling,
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
            Text("Kører nu", color = KalivTheme.colors.TextMuted, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
            if (running.isEmpty()) {
                Text("Ingen modeller i hukommelsen", color = KalivTheme.colors.TextMuted, fontSize = 12.sp)
            } else {
                running.forEach { m ->
                    Text("${m.name} — ${m.sizeVramBytes / 1_000_000_000.0} GB VRAM", color = KalivTheme.colors.TextHigh, fontSize = 12.sp)
                }
            }

            Spacer(Modifier.height(10.dp))
            Text("Installeret", color = KalivTheme.colors.TextMuted, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
            installed.forEach { m ->
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text("${m.name} — ${m.sizeBytes / 1_000_000_000.0} GB", color = KalivTheme.colors.TextHigh, fontSize = 12.sp, modifier = Modifier.weight(1f))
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
                        if (err == null) refresh() else loadError = apiErrorHint(err.message)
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
        Text("Par en telefon", color = KalivTheme.colors.TextHigh, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
        if (hosts.isEmpty()) {
            Text(
                "Fandt ingen netvaerksadresse telefonen kan naa. Kun loopback er tilgaengelig \u2014 " +
                    "indtast koden i haanden i stedet.",
                color = KalivTheme.colors.TextMuted, fontSize = 11.sp,
            )
            return
        }
        Text(
            "Telefonen skal bruge en adresse den kan naa \u2014 ikke 127.0.0.1.",
            color = KalivTheme.colors.TextMuted, fontSize = 11.sp,
        )
        Spacer(Modifier.height(6.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            hosts.forEach { h ->
                // PillToggle's label is accessibility-only; without visible
                // text the address choices were three blank pills (#779 item 3).
                PillToggle(h == host, label = "$h:$port") { host = h; link = null }
                Spacer(Modifier.width(5.dp))
                Text(
                    "$h:$port",
                    color = if (h == host) KalivTheme.colors.TextHigh else KalivTheme.colors.TextMuted,
                    fontSize = 11.sp,
                    modifier = Modifier.clickable { host = h; link = null },
                )
                Spacer(Modifier.width(6.dp))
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
                            status = "Kode: $code \u2014 engangsbrug, udloeber af sig selv"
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
                "Skan i Kaliv > Par med rig > Skan QR fra riggen. Telefonen viser vaerten og venter paa dit tryk.",
                color = KalivTheme.colors.TextMuted, fontSize = 11.sp,
            )
        }
    }
}

@Composable
private fun Field(label: String, value: String, onChange: (String) -> Unit) {
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        label = { Text(label, fontSize = 12.sp) },
        singleLine = true,
        modifier = Modifier.fillMaxWidth().padding(vertical = 3.dp),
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
