package dk.ternedal.modelrig.ui


import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import android.os.Build
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.painterResource
import android.content.Intent
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dk.ternedal.modelrig.R
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.net.CloudClient
import dk.ternedal.modelrig.logic.CloudFallbackPolicy
import dk.ternedal.modelrig.logic.TurnInput
import dk.ternedal.modelrig.logic.TurnRouter
import dk.ternedal.modelrig.logic.TurnStatus
import dk.ternedal.modelrig.logic.mayPersistCompletedVoiceTurn
import dk.ternedal.modelrig.net.VoiceCapability
import dk.ternedal.modelrig.net.WorkerCapabilities
import dk.ternedal.modelrig.net.IngestCapability
import dk.ternedal.modelrig.net.ModelRigClient
import dk.ternedal.modelrig.net.ModelRigException
import dk.ternedal.modelrig.net.RigRefusalText
import dk.ternedal.modelrig.net.RigRefusedException
import dk.ternedal.modelrig.ui.theme.*
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import dk.ternedal.modelrig.ui.chat.ChatComposer
import dk.ternedal.modelrig.ui.chat.ChatContextChip
import dk.ternedal.modelrig.ui.chat.ChatEmptyState
import dk.ternedal.modelrig.ui.chat.ChatTopBar
import dk.ternedal.modelrig.ui.chat.readingColumn
import dk.ternedal.modelrig.ui.components.ChipRow
import dk.ternedal.modelrig.ui.theme.KalivType
import dk.ternedal.modelrig.ui.chat.AssistantMessage
import dk.ternedal.modelrig.ui.chat.ChatConversationTopBar
import dk.ternedal.modelrig.ui.chat.ChatMessageUi
import dk.ternedal.modelrig.ui.chat.UserMessage
import dk.ternedal.modelrig.ui.chat.SourceModelSheet
import dk.ternedal.modelrig.ui.chat.ModelRowUi
import dk.ternedal.modelrig.ui.chat.paramsLabelFor
import dk.ternedal.modelrig.ui.chat.CapabilitiesSheet
import androidx.compose.foundation.border
import androidx.compose.ui.graphics.graphicsLayer
import dk.ternedal.modelrig.ui.components.kalivScreenInsets

@Composable
fun AppUi(
    pairingLink: dk.ternedal.modelrig.net.PairingLink? = null,
    shared: dk.ternedal.modelrig.net.SharedPayload? = null,
    sharedTruncated: Boolean = false,
) {
    val context = LocalContext.current
    val store = remember { TokenStore(context) }
    val db = remember { ChatDb(context) }
    // The chosen mode lives here, above the theme, so the in-app toggle can flip
    // it and the whole tree recomposes into the other palette live -- no restart.
    var darkMode by remember { mutableStateOf(store.darkMode) }
    ModelRigTheme(dark = darkMode) {
        // Launch on the textured splash (design guide: texture in hero/splash/
        // icon). The OS SplashScreen API only allows a solid colour + centred
        // icon, so the TEXTURE has to be an in-app splash drawn by Compose.
        var screen by remember { mutableStateOf(Screen.Splash) }
        // conversation to open in ChatScreen; null = start fresh / latest
        var openConvId by remember { mutableStateOf(db.latestConversationId()) }
        // Et scannet link lever her, så det overlever navigationen tilbage
        // fra skanneren til parringskortet.
        var scannedLink by remember { mutableStateOf<dk.ternedal.modelrig.net.PairingLink?>(null) }
        // bumped when the cloud model is changed elsewhere (picker), so
        // ChatScreen re-reads store.cloudModel when it comes back into view.
        var cloudModelTick by remember { mutableStateOf(0) }

        // The arrow on a picker does the same two things (see the voice picker below).
        val leavePicker = {
            if (screen == Screen.VoiceCloudPicker) store.chatMode = "rig"
            cloudModelTick++
            screen = Screen.Chat
        }
        // Registered before the screens, so what a screen handles itself comes first.
        // What is stored is not state, so whoever changes it says so (P2.1 on #2734). Only Setup
        // asks: reading it decrypts the keys.
        var accessChanged by remember { mutableStateOf(0) }
        val access = remember(screen == Screen.Setup, accessChanged) {
            if (screen == Screen.Setup) SourceAccess(rig = store.hasRig, cloud = store.hasCloud) else SourceAccess()
        }
        val back = backFrom(screen, hasSource = access.any)
        androidx.activity.compose.BackHandler(enabled = back != null) {
            if (screen == Screen.CloudPicker || screen == Screen.VoiceCloudPicker) leavePicker()
            else back?.let { screen = it }
        }

        Surface(color = KalivTheme.colors.background, modifier = Modifier.fillMaxSize()) {
            when (screen) {
                Screen.Splash -> SplashScreen(onDone = {
                    // Velkomsten vises KUN første gang og kun når der hverken
                    // er rig eller cloud. Har man allerede en kilde, er den
                    // en forhindring frem for en introduktion.
                    screen = when {
                        store.hasRig || store.hasCloud -> Screen.Chat
                        !store.onboardingSeen -> Screen.Onboarding
                        else -> Screen.Setup
                    }
                })
                Screen.Onboarding -> Column(
                    Modifier
                        .fillMaxSize()
                        .background(KalivTheme.colors.background)
                        .kalivScreenInsets()
                        .padding(horizontal = 24.dp, vertical = 32.dp),
                ) {
                    dk.ternedal.modelrig.ui.chat.OnboardingCard(
                        onScanQr = { store.onboardingSeen = true; screen = Screen.QrScan },
                        onEnterCode = { store.onboardingSeen = true; screen = Screen.Setup },
                        onSkip = { store.onboardingSeen = true; screen = Screen.Setup },
                    )
                }
                Screen.QrScan -> QrScanScreen(
                    onBack = { screen = Screen.Setup },
                    onLink = { link -> scannedLink = link; screen = Screen.Setup },
                )
                Screen.Setup -> SetupScreen(
                    store,
                    db,
                    access = access,
                    onAccessChanged = { accessChanged++ },
                    pairingLink = scannedLink ?: pairingLink,
                    onScanQr = { screen = Screen.QrScan },
                    onDone = { screen = Screen.Chat },
                    onOpenControlCenter = { screen = Screen.ControlCenter },
                )
                Screen.Chat -> ChatScreen(
                    store, db, openConvId,
                    shared = shared,
                    sharedTruncated = sharedTruncated,
                    cloudModelTick = cloudModelTick,
                    darkMode = darkMode,
                    onToggleDark = { store.darkMode = it; darkMode = it },
                    onOpenSettings = { screen = Screen.Setup },
                    onOpenConversations = { screen = Screen.Convos },
                    onOpenModels = { screen = Screen.Models },
                    onOpenRigStatus = { screen = Screen.RigStatus },
                    onOpenDevices = { screen = Screen.Devices },
                    onOpenMemories = { screen = Screen.Memories },
                    onOpenKnowledge = { screen = Screen.Knowledge },
                    onOpenAudit = { screen = Screen.Audit },
                    onOpenSchedules = { screen = Screen.Schedules },
                    onOpenCloudPicker = { screen = Screen.CloudPicker },
                    onOpenVoiceCloudPicker = { screen = Screen.VoiceCloudPicker },
                    onConvChanged = { openConvId = it },
                )
                Screen.Convos -> ConversationsScreen(
                    db,
                    store = store,
                    activeConvId = openConvId,
                    onOpen = { openConvId = it; screen = Screen.Chat },
                    onNew = { openConvId = null; screen = Screen.Chat },
                    onActiveDeleted = { openConvId = null },
                    onBack = { screen = Screen.Chat },
                )
                Screen.Models -> ModelsScreen(store, onBack = { screen = Screen.Chat })
                Screen.RigStatus -> RigStatusScreen(store, onBack = { screen = Screen.Chat })
                Screen.Memories -> PersonalMemoryScreen(store, onBack = { screen = Screen.Chat })
                Screen.Devices -> DevicesScreen(
                    store,
                    onBack = { screen = Screen.Chat },
                    onSelfRevoked = {
                        // Denne telefons adgang er væk — tilbage til parring.
                        store.clearRig()
                        store.deviceId = null
                        screen = Screen.Setup
                    },
                )
                Screen.Knowledge -> KnowledgeScreen(store, onBack = { screen = Screen.Chat })
                Screen.Audit -> AuditScreen(store, onBack = { screen = Screen.Chat })
                Screen.Schedules -> ScheduleScreen(store = store, onClose = { screen = Screen.Chat })
                Screen.ControlCenter -> ControlCenterScreen(
                    store = store,
                    onClose = { screen = Screen.Setup },
                )
                Screen.VoiceCloudPicker -> CloudModelPickerScreen(
                    store,
                    forVoice = true,
                    // The voice cloud picker is only reachable from rig mode (voice
                    // keeps ASR/TTS local). Force chatMode back to rig on return so
                    // ChatScreen -- which re-reads store.chatMode when it recomposes
                    // -- lands back on rig, not cloud. Without this it sprang to the
                    // cloud chat, which is not where the user came from.
                    onPicked = { store.chatMode = "rig"; cloudModelTick++; screen = Screen.Chat },
                    onBack = leavePicker,
                )
                Screen.CloudPicker -> CloudModelPickerScreen(
                    store,
                    onPicked = { cloudModelTick++; screen = Screen.Chat },
                    onBack = leavePicker,
                )
            }
        }
    }
}

// ---- setup: cloud and/or rig ----
@Composable
private fun SetupScreen(
    store: TokenStore,
    db: ChatDb,
    access: SourceAccess,
    onAccessChanged: () -> Unit,
    onDone: () -> Unit,
    onOpenControlCenter: () -> Unit,
    pairingLink: dk.ternedal.modelrig.net.PairingLink? = null,
    onScanQr: (() -> Unit)? = null,
) {
    Column(
        Modifier
            .fillMaxSize()
            .windowInsetsPadding(WindowInsets.safeDrawing)
            .padding(20.dp)
            .verticalScroll(rememberScrollState()),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            dk.ternedal.modelrig.ui.chat.PairingHeader(
                subtitle = "Vælg mindst én kilde for at starte",
                modifier = Modifier.weight(1f),
            )
            if (access.any) TextButton(onClick = onDone) { Text("Til chat →", color = KalivTheme.colors.signal) }
        }
        Spacer(Modifier.height(22.dp))
        RigCard(store, db, onConnected = { onAccessChanged(); onDone() }, onAccessChanged = onAccessChanged, pairingLink = pairingLink, onScanQr = onScanQr)
        Spacer(Modifier.height(13.dp))
        CloudCard(store, db, onAccessChanged) { onAccessChanged(); onDone() }
        if (access.rig) {
            Spacer(Modifier.height(13.dp))
            dk.ternedal.modelrig.ui.chat.KalivOutlineActionCard("Åbn Control Center", onOpenControlCenter)
            Text(
                "Read-only drift, routing og freshness fra riggen.",
                color = KalivTheme.colors.textMuted,
                fontSize = 12.sp,
                modifier = Modifier.padding(top = 6.dp, start = 4.dp),
            )
        }
        Spacer(Modifier.height(24.dp))
    }
}

@Composable
private fun CloudCard(store: TokenStore, db: ChatDb, onAccessChanged: () -> Unit, onSaved: () -> Unit) {
    var key by remember { mutableStateOf("") }
    var model by remember { mutableStateOf(store.cloudModel) }
    var system by remember { mutableStateOf(store.cloudSystem) }
    var configured by remember { mutableStateOf(store.hasCloud) }
    var msg by remember { mutableStateOf<String?>(null) }

    var expanded by remember { mutableStateOf(false) }
    Surface(
        color = KalivTheme.colors.surface,
        shape = RoundedCornerShape(17.dp),
        border = androidx.compose.foundation.BorderStroke(KalivTokens.Layout.hairline, KalivTheme.colors.hairline),
    ) {
        Column(Modifier.fillMaxWidth().padding(18.dp)) {
            // Kollapset som mockuppen: hoved m. status-sub; indholdet foldes ud.
            Box(Modifier.clickable(onClickLabel = if (expanded) "Fold sammen" else "Fold ud") { expanded = !expanded }) {
                dk.ternedal.modelrig.ui.chat.PairingCardHeader(
                    icon = R.drawable.ic_kaliv_cloud,
                    iconTint = KalivTheme.colors.textMuted,
                    title = "Ollama Cloud",
                    subtitle = if (configured) "${store.cloudModel} · ingen rig påkrævet"
                               else "Chat uden rig · kræver API-nøgle",
                    trailing = {
                        Icon(
                            painterResource(if (expanded) R.drawable.ic_kaliv_chevron_down else R.drawable.ic_kaliv_chevron_right),
                            contentDescription = null,
                            tint = KalivTheme.colors.faint,
                            modifier = Modifier.size(18.dp),
                        )
                    },
                )
            }
            if (expanded) {
            Spacer(Modifier.height(12.dp))
            if (configured) { Text("✓ konfigureret", color = KalivTheme.colors.signal, fontSize = 13.sp); Spacer(Modifier.height(4.dp)) }
            Spacer(Modifier.height(8.dp))
            OutlinedTextField(
                value = key, onValueChange = { key = it },
                label = { Text(if (configured) "Ny API-nøgle (valgfri)" else "API-nøgle", fontSize = 12.sp) },
                singleLine = true, visualTransformation = PasswordVisualTransformation(),
                modifier = Modifier.fillMaxWidth(),
            )
            Text("Hentes på ollama.com/settings/keys", fontSize = 11.sp, color = KalivTheme.colors.textMuted)
            Spacer(Modifier.height(8.dp))
            OutlinedTextField(
                value = model, onValueChange = { model = it },
                label = { Text("Standardmodel (fx gpt-oss:120b)", fontSize = 12.sp) },
                singleLine = true, modifier = Modifier.fillMaxWidth(),
            )
            Text("Modellen der bruges som standard. Du kan også vælge fra din cloud-kontos liste via ☁-menuen øverst i chatten.",
                fontSize = 11.sp, color = KalivTheme.colors.textMuted, lineHeight = 15.sp)
            Spacer(Modifier.height(8.dp))
            OutlinedTextField(
                value = system, onValueChange = { system = it; store.cloudSystem = it },
                label = { Text("System-instruktion (valgfri)", fontSize = 12.sp) },
                minLines = 2, maxLines = 5, modifier = Modifier.fillMaxWidth(),
            )
            Text("Rolle/baggrund modellen altid får. Fx: Du er en skarp dansk backend-udvikler. Svar kort.",
                fontSize = 11.sp, color = KalivTheme.colors.textMuted, lineHeight = 15.sp)
            PresetRow(db, "cloud", system) { system = it; store.cloudSystem = it }
            Spacer(Modifier.height(12.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Button(
                    enabled = configured || key.isNotBlank(),
                    onClick = {
                        val saved = store.saveCloudConfiguration(
                            key = key.trim().takeIf { it.isNotBlank() },
                            model = model,
                        )
                        if (saved) {
                            key = ""
                            configured = true
                            msg = null
                            onSaved()
                        } else {
                            msg = "Kunne ikke gemme cloud-adgangen sikkert. Prøv igen."
                        }
                    },
                ) { Text("Gem & brug cloud") }
                if (configured) {
                    Spacer(Modifier.width(8.dp))
                    TextButton(
                        onClick = {
                            if (store.clearCloud()) {
                                onAccessChanged()
                                configured = false
                                key = ""
                                msg = null
                            } else {
                                msg = "Cloud-adgangen kunne ikke ryddes sikkert."
                            }
                        },
                    ) { Text("Ryd", color = KalivTheme.colors.danger) }
                }
            }
            msg?.let { Spacer(Modifier.height(6.dp)); Text(it, color = KalivTheme.colors.danger, fontSize = 12.sp) }
            }
        }
    }
}

@Composable
private fun RigCard(
    store: TokenStore,
    db: ChatDb,
    onConnected: () -> Unit,
    onAccessChanged: () -> Unit,
    pairingLink: dk.ternedal.modelrig.net.PairingLink? = null,
    onScanQr: (() -> Unit)? = null,
) {
    // Et parringslink UDFYLDER felterne — det parrer ikke. Kortet nedenfor
    // viser værten, og først et tryk bruger koden.
    var baseUrl by remember { mutableStateOf(pairingLink?.baseUrl ?: store.baseUrl ?: "http://192.168.1.10:8080") }
    var code by remember { mutableStateOf(pairingLink?.code ?: "") }
    var linkNotice by remember { mutableStateOf(pairingLink) }
    var deviceName by remember { mutableStateOf(android.os.Build.MODEL ?: "android") }
    // "connected" = a pairing is stored. That is NOT the same as the rig being
    // reachable -- Anders' rig changed IP and the app still claimed "forbundet"
    // while every message fell back to cloud. So we also ping the rig and show
    // its real state. null = not checked yet.
    var connected by remember { mutableStateOf(store.hasRig) }
    var reachable by remember { mutableStateOf<Boolean?>(null) }
    var busy by remember { mutableStateOf(false) }
    var system by remember { mutableStateOf(store.rigSystem) }
    var msg by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()

    // Check reachability whenever we have a stored pairing (on entry, and after
    // the URL changes), so the status line tells the truth.
    LaunchedEffect(store.hasRig, baseUrl) {
        if (!store.hasRig || baseUrl.isBlank()) { reachable = null; return@LaunchedEffect }
        reachable = null
        reachable = withContext(Dispatchers.IO) {
            runCatching { ModelRigClient(baseUrl.trim(), store.token).ping() }.getOrDefault(false)
        }
    }

    Surface(
        color = KalivTheme.colors.surface,
        shape = RoundedCornerShape(17.dp),
        border = androidx.compose.foundation.BorderStroke(2.dp, KalivTheme.colors.hairline),
    ) {
        Column(Modifier.fillMaxWidth().padding(18.dp)) {
            dk.ternedal.modelrig.ui.chat.PairingCardHeader(
                icon = R.drawable.ic_kaliv_rig,
                iconTint = KalivTheme.colors.accent,
                title = "Din rig",
                subtitle = "Lokale modeller + Viden (RAG)",
                modifier = Modifier.padding(bottom = 14.dp),
            )
            if (connected) {
                Spacer(Modifier.height(4.dp))
                when (reachable) {
                    true -> Text("✓ forbundet", color = KalivTheme.colors.signal, fontSize = 13.sp)
                    false -> Text(
                        "⚠ parret, men rig'en svarer ikke — tjek IP og at serveren kører",
                        color = KalivTheme.colors.danger, fontSize = 13.sp,
                    )
                    null -> Text("… tjekker forbindelsen", color = KalivTheme.colors.textMuted, fontSize = 13.sp)
                }
            }
            RigProfileRow(
                db = db,
                canSaveCurrent = connected,
                currentUrl = baseUrl,
                currentToken = store.token,
                onApply = { profile ->
                    if (store.saveRigConnection(profile.serverUrl, profile.deviceToken)) {
                        baseUrl = profile.serverUrl
                        connected = true
                        msg = null
                        onConnected()
                    } else {
                        msg = "Kunne ikke gemme den valgte rig sikkert."
                    }
                },
            )
            Spacer(Modifier.height(8.dp))
            linkNotice?.let { link ->
                dk.ternedal.modelrig.ui.chat.PairingLinkNotice(
                    host = link.host,
                    onDismiss = { linkNotice = null; code = "" },
                    modifier = Modifier.padding(bottom = 9.dp),
                )
            }
            dk.ternedal.modelrig.ui.chat.PairingField("Server-URL", baseUrl, { baseUrl = it })
            dk.ternedal.modelrig.ui.chat.PairingField(
                "Parringskode", code, { code = it },
                letterSpacingEm = 0.16f, placeholder = "XXXX-XXXX",
            )
            dk.ternedal.modelrig.ui.chat.PairingField("Enhedsnavn", deviceName, { deviceName = it })
            onScanQr?.let { scan ->
                Spacer(Modifier.height(9.dp))
                dk.ternedal.modelrig.ui.chat.KalivOutlineActionCard("Skan QR fra riggen", scan)
            }
            dk.ternedal.modelrig.ui.chat.PairingBindNote()
            OutlinedTextField(
                value = system, onValueChange = { system = it; store.rigSystem = it },
                label = { Text("System-instruktion (valgfri)", fontSize = 12.sp) },
                minLines = 2, maxLines = 5, modifier = Modifier.fillMaxWidth(),
            )
            PresetRow(db, "rig", system) { system = it; store.rigSystem = it }
            Spacer(Modifier.height(10.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                // A pairing code is only needed for a FIRST pairing. If a token
                // is already stored (e.g. the rig just changed IP), the user
                // should be able to update the URL and reconnect without
                // re-pairing -- the token isn't tied to the address. Anders hit
                // this on 2026-07-09: the button stayed disabled with an empty
                // code, forcing an unnecessary re-pair.
                val hasToken = store.token != null
                dk.ternedal.modelrig.ui.components.KalivPrimaryButton(
                    text = if (busy) "Forbinder\u2026" else "Forbind",
                    // Not fillMaxWidth: that left "Afbryd" beside it with no width at all.
                    modifier = Modifier.weight(1f),
                    enabled = !busy && baseUrl.isNotBlank() && (code.isNotBlank() || hasToken),
                    onClick = {
                        busy = true; msg = null
                        val url = baseUrl.trim(); val c = code.trim(); val n = deviceName.trim()
                        scope.launch {
                            if (c.isBlank() && hasToken) {
                                // Reconnect with the existing token: save the new
                                // URL, then verify the rig actually answers there.
                                val ok = withContext(Dispatchers.IO) {
                                    runCatching { ModelRigClient(url, store.token).ping() }.getOrDefault(false)
                                }
                                busy = false
                                if (ok) {
                                    val saved = store.saveRigConnection(url)
                                    if (saved) {
                                        connected = true; reachable = true; onConnected()
                                    } else {
                                        reachable = true
                                        msg = "Rig'en svarer, men den nye adresse kunne ikke gemmes sikkert."
                                    }
                                } else {
                                    reachable = false
                                    msg = "Rig'en svarer ikke på $url. Tjek IP'en og at serveren kører."
                                }
                            } else {
                                val res = withContext(Dispatchers.IO) { runCatching { ModelRigClient(url).claimPairing(n, c) } }
                                res.onSuccess { pairing ->
                                    val claimedToken = pairing.token
                                    // Enhedens id gemmes, så enhedslisten kan markere DENNE enhed.
                                    store.deviceId = pairing.deviceId
                                    val saved = store.saveRigConnection(url, claimedToken)
                                    busy = false
                                    if (saved) {
                                        connected = true; reachable = true; onConnected()
                                    } else {
                                        reachable = true
                                        msg = "Parringen lykkedes, men credential kunne ikke gemmes sikkert. Par igen."
                                    }
                                }.onFailure {
                                    val said = safeErrorText(it, "Kunne ikke forbinde")
                                    msg = dk.ternedal.modelrig.logic.PairingFailureText.of(said) ?: said
                                    busy = false }
                            }
                        }
                    },
                )
                if (connected) {
                    Spacer(Modifier.width(8.dp))
                    TextButton(
                        onClick = {
                            if (store.clearRig()) {
                                onAccessChanged()
                                connected = false
                                reachable = null
                                msg = null
                            } else {
                                msg = "Rig-adgangen kunne ikke ryddes sikkert."
                            }
                        },
                    ) { Text("Afbryd", color = KalivTheme.colors.danger) }
                }
            }
            msg?.let { Spacer(Modifier.height(6.dp)); Text(it, color = KalivTheme.colors.danger, fontSize = 12.sp) }
        }
    }
}

/**
 * Saved rig connection profiles (name + server-url + already-obtained device
 * token), for quick-switching between e.g. "Hjemme" and "Arbejde" without
 * re-pairing each time. A profile can only be saved once actually connected
 * (a valid token exists) -- the pairing code itself is single-use and never
 * stored. Tapping a chip applies the profile directly (bypasses pairing).
 * Same confirmed-safe inline pattern as PresetRow: no AlertDialog.
 */
@Composable
private fun RigProfileRow(
    db: ChatDb,
    canSaveCurrent: Boolean,
    currentUrl: String,
    currentToken: String?,
    onApply: (ChatDb.RigProfile) -> Unit,
) {
    var profiles by remember { mutableStateOf(runCatching { db.listRigProfiles() }.getOrElse { emptyList() }) }
    var saving by remember { mutableStateOf(false) }
    var newName by remember { mutableStateOf("") }
    var profileError by remember { mutableStateOf<String?>(null) }

    Spacer(Modifier.height(4.dp))
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        profiles.forEach { p ->
            Surface(
                shape = RoundedCornerShape(999.dp),
                color = KalivTheme.colors.surfaceHigh,
                modifier = Modifier.padding(end = 6.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextButton(
                        onClick = { onApply(p) },
                        contentPadding = PaddingValues(start = 12.dp, end = 4.dp),
                    ) { Text(p.name, color = KalivTheme.colors.textHigh, fontSize = 12.sp) }
                    TextButton(
                        onClick = {
                            runCatching {
                                db.deleteRigProfile(p.id)
                                profiles = db.listRigProfiles()
                            }.onFailure { profileError = "Kunne ikke slette: ${safeErrorText(it, "ukendt fejl")}" }
                        },
                        contentPadding = PaddingValues(start = 4.dp, end = 12.dp),
                    ) { Text("✕", color = KalivTheme.colors.textMuted, fontSize = 11.sp) }
                }
            }
        }
        TextButton(
            enabled = canSaveCurrent,
            onClick = { saving = !saving; profileError = null },
            contentPadding = PaddingValues(horizontal = 8.dp),
        ) {
            Text(
                if (saving) "− Annullér" else "+ Gem denne rig",
                color = if (canSaveCurrent) KalivTheme.colors.signal else KalivTheme.colors.textMuted,
                fontSize = 12.sp,
            )
        }
    }

    if (saving) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(
                value = newName, onValueChange = { newName = it },
                label = { Text("Navn (fx \"Hjemme\", \"Arbejde\")", fontSize = 12.sp) },
                singleLine = true,
                modifier = Modifier.weight(1f),
            )
            Spacer(Modifier.width(8.dp))
            TextButton(
                enabled = newName.isNotBlank() && currentToken != null,
                onClick = {
                    val tok = currentToken
                    if (tok != null) {
                        runCatching {
                            db.saveRigProfile(newName.trim(), currentUrl, tok)
                            profiles = db.listRigProfiles()
                            newName = ""; saving = false
                        }.onFailure { profileError = "Kunne ikke gemme: ${safeErrorText(it, "ukendt fejl")}" }
                    }
                },
            ) { Text("Gem", color = if (newName.isNotBlank() && currentToken != null) KalivTheme.colors.signal else KalivTheme.colors.textMuted, fontWeight = FontWeight.Bold) }
        }
    }
    profileError?.let { Text(it, color = KalivTheme.colors.danger, fontSize = 11.sp) }
}

@Composable
private fun PresetRow(db: ChatDb, source: String, currentPrompt: String, onApply: (String) -> Unit) {
    var presets by remember { mutableStateOf(runCatching { db.listPresets(source) }.getOrElse { emptyList() }) }
    var saving by remember { mutableStateOf(false) }
    var newName by remember { mutableStateOf("") }
    var presetError by remember { mutableStateOf<String?>(null) }

    Spacer(Modifier.height(4.dp))
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        presets.forEach { p ->
            Surface(
                shape = RoundedCornerShape(999.dp),
                color = KalivTheme.colors.surfaceHigh,
                modifier = Modifier.padding(end = 6.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextButton(
                        onClick = { onApply(p.prompt) },
                        contentPadding = PaddingValues(start = 12.dp, end = 4.dp),
                    ) { Text(p.name, color = KalivTheme.colors.textHigh, fontSize = 12.sp) }
                    TextButton(
                        onClick = {
                            runCatching {
                                db.deletePreset(p.id)
                                presets = db.listPresets(source)
                            }.onFailure { presetError = "Kunne ikke slette: ${safeErrorText(it, "ukendt fejl")}" }
                        },
                        contentPadding = PaddingValues(start = 4.dp, end = 12.dp),
                    ) { Text("✕", color = KalivTheme.colors.textMuted, fontSize = 11.sp) }
                }
            }
        }
        TextButton(
            enabled = currentPrompt.isNotBlank(),
            onClick = { saving = !saving; presetError = null },
            contentPadding = PaddingValues(horizontal = 8.dp),
        ) {
            Text(
                if (saving) "− Annullér" else "+ Gem som preset",
                color = if (currentPrompt.isNotBlank()) KalivTheme.colors.signal else KalivTheme.colors.textMuted,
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
                    runCatching {
                        db.savePreset(source, newName.trim(), currentPrompt)
                        presets = db.listPresets(source)
                        newName = ""; saving = false
                    }.onFailure { presetError = "Kunne ikke gemme: ${safeErrorText(it, "ukendt fejl")}" }
                },
            ) { Text("Gem", color = if (newName.isNotBlank()) KalivTheme.colors.signal else KalivTheme.colors.textMuted, fontWeight = FontWeight.Bold) }
        }
    }
    presetError?.let { Text(it, color = KalivTheme.colors.danger, fontSize = 11.sp) }
}
private data class Msg(
    val role: String,
    val text: String,
    val streaming: Boolean = false,
    // U1-S3a: a user message's client id in the rig's conversation authority. A retry
    // reuses it, so the rig sees the same message again, not a second one. U1-S3c-3: saved
    // with the message and restored when the conversation is reopened.
    val clientMessageId: String? = null,
    // Designguiden afsnit 08: "Loading: Kaliv thinking-animation + kort status."
    // Stemplet naar pladsholderen oprettes, hvor turens plan er kendt.
    val status: String = TurnStatus.THINKING,
    val error: Boolean = false, // shown in UI, but never persisted or sent as history
    // This phone's line about the reply ("[afbrudt]"): shown under [text], never history
    // (logic.InterruptedReply).
    val note: String? = null,
    val sources: List<String> = emptyList(), // RAG source names, if this reply used RAG
    // De udsnit riggen FAKTISK hentede til svaret. Tom på ældre rigge —
    // så viser fladen kun kildechips, som hidtil.
    val context: List<dk.ternedal.modelrig.net.UsedChunk> = emptyList(),
    // The cloud wrote this answer: the chosen model, or the fallback (rig unreachable). Null: the rig.
    val cloud: dk.ternedal.modelrig.logic.CloudAnswer? = null,
    // For a spoken turn: which model answered, and whether it was a cloud model.
    // Deliberately separate from [cloud] -- using cloud for voice is a
    // deliberate choice, not a fallback, and conflating them would mislead.
    val voiceModel: String? = null,
    // Hvem der svarede (#752): sat fra riggens person-deskriptor, aldrig gaettet.
    val personLabel: String? = null,
    val voiceViaCloud: Boolean = false,
    // Epoch-ms for turens oprettelse (capslinjens klokkeslaet). null for
    // indlaest historik, hvor DB'en ikke gemmer tid pr. besked.
    val at: Long? = System.currentTimeMillis(),
    // #2419: billedjob turen satte i koe via image_generate (job-id'er fra
    // riggens `media_jobs`). Én boble pr. id under svaret; persisteret paa
    // message.media_jobs, saa boblen kommer igen efter genstart.
    val mediaJobs: List<dk.ternedal.modelrig.net.MediaJobRef> = emptyList(),
    // Riggen afviste et billede/klip i denne tur (media_refusals) og satte intet i koe:
    // linjen under svaret siger hvorfor, med riggens egen kode. Ikke persisteret -- det
    // er en oplysning om turen, ikke en del af samtalen.
    val mediaNotice: String? = null,
)

/**
 * Bounds what's sent as chat history: last [maxMessages] messages, further
 * trimmed from the front if their combined length exceeds [maxChars]. Keeps the
 * system prompt (if any) first and untouched. Applies to both rig and cloud —
 * without this, a long conversation resends its entire text on every turn
 * (slow, and burns cloud quota for no benefit).
 */
private fun trimHistory(
    sys: String,
    convo: List<Pair<String, String>>,
    maxMessages: Int = 20,
    maxChars: Int = 24_000,
): List<Pair<String, String>> {
    val tail = if (convo.size > maxMessages) convo.takeLast(maxMessages) else convo
    val list = tail.toMutableList()
    var total = list.sumOf { it.second.length }
    while (list.size > 1 && total > maxChars) {
        total -= list.removeAt(0).second.length
    }
    return if (sys.isNotEmpty()) listOf("system" to sys) + list else list
}

/**
 * Maps a raised exception to a short, human Danish message. Network/auth/model
 * errors are common enough (rig asleep, phone off Tailscale, stale pairing,
 * typo'd model name) that a raw stack-trace-ish message isn't good enough for
 * daily use.
 */
// Kaliv shouldn't emoji (the persona says so), but small local models keep doing
// it anyway no matter how firm the prompt is -- qwen3:14b still ended replies with
// 🌟✨ after "INGEN emojis. Aldrig.". Since the rig chat proxies straight to Ollama
// (no worker pass to clean it server-side), we strip emojis from the finished
// reply client-side. Deterministic: it doesn't matter whether the model obeyed.
// Covers the common pictographic ranges plus variation selectors and ZWJ; leaves
// ordinary text, Danish letters, and punctuation untouched.
private val EMOJI_REGEX = Regex(
    "[\uD83C-\uDBFF\uDC00-\uDFFF]" +          // surrogate pairs (most emoji)
    "|[\u2600-\u27BF]" +                          // misc symbols + dingbats (☀ ✨ ✋ etc.)
    "|[\u2190-\u21FF]" +                          // arrows sometimes rendered as emoji
    "|[\uFE00-\uFE0F]" +                          // variation selectors
    "|\u200D" +                                     // zero-width joiner
    "|[\u2B00-\u2BFF]"                            // extra symbols (⭐ etc.)
)

private fun stripEmojis(text: String): String {
    // Remove emojis, then tidy the whitespace they leave behind (trailing spaces
    // before newlines, doubled spaces, spaces before punctuation).
    var t = EMOJI_REGEX.replace(text, "")
    t = t.replace(Regex("[ \t]+([.,!?])"), "$1")
    t = t.replace(Regex("[ \t]{2,}"), " ")
    t = t.replace(Regex(" +\n"), "\n")
    t = t.replace(Regex("\n{3,}"), "\n\n")
    return t.trim()
}

private fun friendlyError(err: Throwable): String {
    val msg = safeErrorText(err, "")
    return when {
        // The rig refused (#2576): say so. Without this branch the refusal would be
        // shown as an unknown error, and before it was typed it read as "(403)" and
        // was explained as the tool layer being off.
        err is RigRefusedException -> RigRefusalText.of(err.refusal, err.act)
        // U1-S3: the rig would not run a recorded turn; the app's own sentence.
        err is dk.ternedal.modelrig.net.ConversationTurnRefusedException ||
            err is dk.ternedal.modelrig.net.ConversationGoneException -> msg
        // The call went to the cloud, not the rig: before the branches that name the rig.
        err is dk.ternedal.modelrig.net.CloudConnectionException ->
            dk.ternedal.modelrig.logic.CloudFailureText.connection(err.connected)
        err is java.net.UnknownHostException || err is java.net.ConnectException ->
            "Kan ikke oprette forbindelse. Tjek at rig'en kører, og at telefonen er på samme netværk (eller Tailscale)."
        err is java.net.SocketTimeoutException ->
            "Tidsudløb — der kom intet svar (prøvet to gange på frisk forbindelse). Ustabilt mobilnet eller en model i kø. Prøv igen, skift til WiFi, eller vælg en anden model (fx gpt-oss:120b)."
        // Other transport failures: OkHttp's message can carry the rig's
        // host/port or URL, so it is not shown (#779 pkt. 7/8).
        err is java.io.IOException ->
            "Forbindelsen til rig'en blev afbrudt undervejs. Prøv igen."
        // Only app-authored text is mapped or shown; anything else (JSON,
        // platform, library) may quote payloads, URIs or hosts.
        hasAppAuthoredMessage(err) -> friendlyError(msg)
        else -> friendlyError("")
    }
}

/**
 * String overload: the model-management / ingest / pull panels hold a raw
 * error String (not a Throwable), and were showing it verbatim ("Fejl:
 * models failed (401)"). This routes them through the same status-code
 * explanations chat already used, so a 401 there also tells the user to
 * re-pair instead of leaving them to decode it (bit Anders live 6/7 --
 * Modelstyring showed a bare 401 until refreshed).
 */
private fun friendlyError(msg: String): String {
    // A direct cloud turn never passed the rig, so nothing below about the rig is its cause.
    dk.ternedal.modelrig.logic.CloudFailureText.of(msg)?.let { return it }
    dk.ternedal.modelrig.logic.RigForbiddenText.of(msg)?.let { return it }
    return when {
        msg.contains("ingen cloud-nøgle") ->
            "Ingen cloud-nøgle gemt. Tilføj en under Indstillinger."
        // Device tokens do not expire: the rig answers 401 "invalid token" only when
        // the token is no longer in its store (revoked, rotated or re-paired; store.go
        // TouchByTokenHash). "Udløbet" sent people looking for a timeout (rig run 20/12, F4).
        msg.contains("(401)") ->
            "Ikke godkendt. Rig'en kender ikke længere denne enhed (tilbagekaldt eller parret på ny) — genpar under Indstillinger."
        msg.contains("(404)") ->
            "Modellen eller endpointet blev ikke fundet. Tjek modelnavnet under Indstillinger."
        msg.contains("(502)") || msg.contains("(503)") ->
            "Rig'en/Ollama svarer ikke lige nu. Tjek at Ollama kører på maskinen."
        msg.isEmpty() -> "Noget gik galt (ukendt fejl)."
        else -> "Noget gik galt: $msg"
    }
}

@Composable
private fun ChatScreen(
    store: TokenStore,
    db: ChatDb,
    openConvId: Long?,
    shared: dk.ternedal.modelrig.net.SharedPayload? = null,
    sharedTruncated: Boolean = false,
    cloudModelTick: Int,
    darkMode: Boolean,
    onToggleDark: (Boolean) -> Unit,
    onOpenSettings: () -> Unit,
    onOpenConversations: () -> Unit,
    onOpenModels: () -> Unit,
    onOpenRigStatus: () -> Unit,
    onOpenDevices: () -> Unit,
    onOpenMemories: () -> Unit,
    onOpenKnowledge: () -> Unit,
    onOpenAudit: () -> Unit,
    onOpenSchedules: () -> Unit,
    onOpenCloudPicker: () -> Unit,
    onOpenVoiceCloudPicker: () -> Unit,
    onConvChanged: (Long?) -> Unit,
) {
    val hasRig = store.hasRig
    val hasCloud = store.hasCloud
    var mode by remember {
        mutableStateOf(
            when {
                hasRig && hasCloud -> store.chatMode
                hasCloud -> "cloud"
                else -> "rig"
            },
        )
    }

    val messages = remember { mutableStateListOf<Msg>() }
    var convId by remember { mutableStateOf<Long?>(null) }
    // U1-S3c: the rig reported this conversation deleted; it is kept here, read-only, until
    // the user deletes it (#2541, 17/12). Nothing can be sent in it, to the rig or the cloud.
    var rigDeleted by remember { mutableStateOf(false) }
    // Navigation generation distinguishes A -> B -> A from an unchanged target.
    var voiceNavigationRevision by remember { mutableStateOf(0) }
    // The saved conversation being opened; no turn starts before it is on screen.
    val opening = remember { dk.ternedal.modelrig.logic.ConversationOpen() }
    // "Prøv igen" on a conversation that could not be read (P2.3a on #2689).
    var openAttempt by remember { mutableStateOf(0) }
    var input by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var activeCall by remember { mutableStateOf<okhttp3.Call?>(null) }
    // U1-S3 (P2.5b): the text turn's sticky Stop, set when the turn starts (before any call).
    var activeStop by remember { mutableStateOf<dk.ternedal.modelrig.logic.RecordedRigTurn.Stop?>(null) }
    var currentModel by remember { mutableStateOf(store.model) }
    var models by remember { mutableStateOf(listOf<String>()) }
    var showSourceSheet by remember { mutableStateOf(false) }
    var showCapSheet by remember { mutableStateOf(false) }
    var runningModels by remember { mutableStateOf(setOf<String>()) }
    var cloudModel by remember { mutableStateOf(store.cloudModel) }
    var ragMode by remember { mutableStateOf(false) }
    // D4 consent, persisted (2a trin 1): may RAG document content be sent to
    // a CLOUD model? Off -> the rig keeps document content local. Backed by
    // TokenStore so the choice survives restarts; toggled in the ⋮-menu.
    var allowRagCloud by remember { mutableStateOf(store.allowRagCloud) }
    var autoFallback by remember { mutableStateOf(store.autoCloudFallback) }
    var ragSources by remember { mutableStateOf(listOf<String>()) }
    var ragSourceFilter by remember { mutableStateOf<String?>(null) }
    var ragSourceMenu by remember { mutableStateOf(false) }
    var overflow by remember { mutableStateOf(false) }
    // Beskeden der er valgt til en agent-plan (null = ingen). Saettes KUN af
    // et tryk i Kapaciteter; intet i send-stien roerer den.
    var agentPlanFor by remember { mutableStateOf<String?>(null) }
    // Del til Kaliv: hvad en anden app sendte. Kortet nedenfor er det ENESTE
    // sted der handler på det — intet indekseres eller sendes af sig selv.
    var sharePayload by remember { mutableStateOf(shared) }
    var shareBusy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val listState = rememberLazyListState()
    val context = LocalContext.current
    // Offline-kø: beskeder skrevet mens riggen var væk. Telefonens eget
    // regnskab — riggen kender den ikke, og INTET herfra sendes af sig selv.
    // U1-S3c (P1.1 on #2629, rev. 3): the queued message the next onSend carries, if any.
    var queueSendItem by remember { mutableStateOf<dk.ternedal.modelrig.data.OfflineQueue.Item?>(null) }
    val queueStore = remember {
        dk.ternedal.modelrig.data.OfflineQueue(
            context.getSharedPreferences("kaliv_queue", android.content.Context.MODE_PRIVATE),
        )
    }
    var queued by remember { mutableStateOf(queueStore.all()) }
    // Én vej til godkendelsesfladen, saa baade panelet og plan-kortet lander
    // samme sted (ADR-A3-001 D4: godkendelser bor paa agent-skaermen).
    val openAgentCheckpoint = {
        val i = Intent(context, dk.ternedal.modelrig.MainActivity::class.java)
        i.putExtra(dk.ternedal.modelrig.MainActivity.EXTRA_AGENT3_REVIEW, true)
        context.startActivity(i)
    }

    var ingesting by remember { mutableStateOf(false) }
    var ingestStatus by remember { mutableStateOf<String?>(null) }
    var ingestError by remember { mutableStateOf<String?>(null) }

    // Vision: an image picked to send with the next message, held as base64
    // (no data-URI prefix, as Ollama's images field expects). Cleared after
    // the message is sent. Only attached to the current user turn -- not
    // persisted, not resent with history (same scope as RAG document context).
    var pendingImageB64 by remember { mutableStateOf<String?>(null) }
    var pendingImageError by remember { mutableStateOf<String?>(null) }
    var imageIngestStatus by remember { mutableStateOf<String?>(null) }

    // Kaliv Voice: push-to-talk state. Voice runs on the rig (ASR/TTS live
    // there), so the mic button only shows in rig mode. recording = mic is
    // live; voiceBusy = uploaded audio is being transcribed/answered/spoken.
    val voiceCapture = remember { dk.ternedal.modelrig.voice.VoiceCapture() }
    var recording by remember { mutableStateOf(false) }
    var voiceBusy by remember { mutableStateOf(false) }
    var voiceError by remember { mutableStateOf<String?>(null) }

    // Rigens EGNE evner (GET /capabilities), hentet en gang pr. forbindelse.
    // Skal ligge i tilstand frem for at blive hentet paa stedet: onOpenVoice
    // koerer paa main-traaden, og et netvaerkskald derfra ville kaste.
    // UNKNOWN indtil svaret er inde -- og UNKNOWN betyder ALT TILLADT, saa
    // ingen funktion er blokeret imens.
    var workerCaps by remember { mutableStateOf(WorkerCapabilities.UNKNOWN) }

    /**
     * ENESTE indgang til mikrofonen.
     *
     * Optagelsen blev tidligere startet fire uafhaengige steder — composerens
     * mic-tap, overlayets knap, Kapaciteter-arket og permission-fortsaettelsen.
     * En gate der kun daekkede det ene lod de tre andre staa aabne, og det var
     * netop det den strukturelle gate fangede. Derfor er der nu eet sted, og
     * gaten kraever at `voiceCapture.start()` KUN staar her.
     *
     * Returnerer true hvis optagelsen faktisk koerer.
     */
    fun startVoiceCaptureGuarded(): Boolean {
        if (opening.closed) {
            voiceError = opening.closedText
            return false
        }
        if (rigDeleted) {
            voiceError = dk.ternedal.modelrig.logic.RigDeletedText.PLACEHOLDER
            return false
        }
        val verdict = VoiceCapability.check(workerCaps)
        if (verdict is VoiceCapability.Verdict.Blocked) {
            voiceError = verdict.reason
            return false
        }
        return try {
            voiceCapture.start()
            recording = true
            true
        } catch (e: Exception) {
            voiceError = "Optagelse fejlede: ${safeErrorText(e, "ukendt fejl")}"
            false
        }
    }
    // Tap-to-stop (v1.13.0). Until now a voice turn could not be interrupted
    // at all: barge-in is off by default and uncalibrated. Three mechanisms,
    // because a turn has phases with different escape routes:
    //   voiceJob          -- cancels the coroutine
    //   voiceCancellation -- one per turn. Its stopFlag is the flag playWav's
    //                        write loop checks between chunks (cancelling a
    //                        coroutine cannot interrupt the blocking AudioTrack
    //                        write), and it cancels the turn's own OkHttp call:
    //                        coroutine cancellation does not interrupt a
    //                        blocking execute(), so without it the stream kept
    //                        reading and calling back after Stop (ported from
    //                        v2.0.15, which main never received).
    var voiceJob by remember { mutableStateOf<Job?>(null) }
    var voiceCancellation by remember { mutableStateOf<dk.ternedal.modelrig.voice.VoiceTurnCancellation?>(null) }
    var speaking by remember { mutableStateOf(false) }
    var showVoice by remember { mutableStateOf(false) }
    // Skaerm 13: rig-liveness. null = ukendt endnu; loekken auto-retry'er
    // (hurtigere naar offline) og driver banner, sheet-prik og composer.
    var rigOnline by remember { mutableStateOf<Boolean?>(null) }
    var lastOnlineAt by remember { mutableStateOf<Long?>(null) }
    var pingBusy by remember { mutableStateOf(false) }
    // Cloud-tilbuddet stilles én gang pr. session. Riggen kan være nede i
    // lang tid, og banneret dukkede op igen hver gang man skiftede tilbage
    // til rig-mode -- altså samme spørgsmål igen og igen efter man havde
    // svaret. Selve offline-beskeden bliver (den er sand og styrer køen),
    // men knappen forsvinder: valget er truffet og kendt.
    var cloudOfferTaken by remember { mutableStateOf(false) }
    var availableUpdate by remember { mutableStateOf<String?>(null) }
    var updDownloading by remember { mutableStateOf(false) }
    var updProgress by remember { mutableStateOf(0) }
    var voiceTranscript by remember { mutableStateOf("") }
    LaunchedEffect(mode, store.hasRig) {
        while (true) {
            if (mode == "rig" && store.hasRig) {
                val ok = withContext(Dispatchers.IO) {
                    runCatching { ModelRigClient(store.baseUrl ?: "", store.token).ping() }.getOrDefault(false)
                }
                rigOnline = ok
                if (ok) lastOnlineAt = System.currentTimeMillis()
                kotlinx.coroutines.delay(if (ok) 30_000 else 12_000)
            } else {
                rigOnline = null
                kotlinx.coroutines.delay(30_000)
            }
        }
    }
    fun checkForUpdate(manual: Boolean) {
        scope.launch {
            val latest = withContext(Dispatchers.IO) { dk.ternedal.modelrig.net.UpdateChecker.latestVersion() }
            val cur = dk.ternedal.modelrig.BuildConfig.VERSION_NAME
            when {
                latest == null -> if (manual) {
                    android.widget.Toast.makeText(context, "Kunne ikke tjekke for opdatering", android.widget.Toast.LENGTH_SHORT).show()
                }
                dk.ternedal.modelrig.net.UpdateChecker.isNewer(cur, latest) -> {
                    if (manual || latest != store.dismissedUpdateVersion) {
                        if (manual) store.dismissedUpdateVersion = null
                        availableUpdate = latest
                    }
                }
                else -> if (manual) {
                    android.widget.Toast.makeText(context, "Du k\u00f8rer nyeste ($cur)", android.widget.Toast.LENGTH_SHORT).show()
                }
            }
        }
    }
    fun startUpdateDownload() {
        updDownloading = true; updProgress = 0
        val dm = context.getSystemService(android.content.Context.DOWNLOAD_SERVICE) as android.app.DownloadManager
        val dest = java.io.File(context.getExternalFilesDir(null), "kaliv-latest.apk")
        if (dest.exists()) dest.delete()
        val req = android.app.DownloadManager.Request(android.net.Uri.parse(dk.ternedal.modelrig.net.UpdateChecker.APK_URL))
            .setTitle("Kaliv-opdatering")
            .setDestinationInExternalFilesDir(context, null, "kaliv-latest.apk")
            .setNotificationVisibility(android.app.DownloadManager.Request.VISIBILITY_VISIBLE)
        val id = dm.enqueue(req)
        scope.launch {
            var running = true
            while (running) {
                kotlinx.coroutines.delay(500)
                val cur = dm.query(android.app.DownloadManager.Query().setFilterById(id))
                if (cur == null || !cur.moveToFirst()) { running = false; updDownloading = false; cur?.close(); break }
                val status = cur.getInt(cur.getColumnIndexOrThrow(android.app.DownloadManager.COLUMN_STATUS))
                val done = cur.getLong(cur.getColumnIndexOrThrow(android.app.DownloadManager.COLUMN_BYTES_DOWNLOADED_SO_FAR))
                val total = cur.getLong(cur.getColumnIndexOrThrow(android.app.DownloadManager.COLUMN_TOTAL_SIZE_BYTES))
                cur.close()
                if (total > 0) updProgress = ((done * 100) / total).toInt()
                when (status) {
                    android.app.DownloadManager.STATUS_SUCCESSFUL -> {
                        running = false
                        updDownloading = false
                        val uri = androidx.core.content.FileProvider.getUriForFile(
                            context, context.packageName + ".fileprovider", dest,
                        )
                        val i = Intent(Intent.ACTION_VIEW)
                            .setDataAndType(uri, "application/vnd.android.package-archive")
                            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
                        runCatching { context.startActivity(i) }
                            .onFailure {
                                android.widget.Toast.makeText(context, "Kunne ikke starte installationen", android.widget.Toast.LENGTH_SHORT).show()
                            }
                    }
                    android.app.DownloadManager.STATUS_FAILED -> {
                        running = false
                        updDownloading = false
                        android.widget.Toast.makeText(context, "Hentning fejlede \u2014 pr\u00f8v igen", android.widget.Toast.LENGTH_SHORT).show()
                    }
                }
            }
        }
    }
    LaunchedEffect(Unit) {
        val now = System.currentTimeMillis()
        if (now - store.lastUpdateCheckAt > 12 * 3_600_000L) {
            store.lastUpdateCheckAt = now
            checkForUpdate(manual = false)
        }
    }
    // Model-list load failures used to be swallowed silently: "Genindlæs
    // modeller" looked dead when the rig was unreachable. Surface the reason.
    var modelError by remember { mutableStateOf<String?>(null) }

    // Voice always runs ASR + TTS on the rig, but the LLM step in the middle can
    // go to the cloud. That lets a spoken question be answered by a big model
    // (kimi-k2.6) instead of what fits in 12 GB of VRAM. Off by default: the
    // transcript would leave the house, and the local path is the private one.
    var voiceUsesCloud by remember { mutableStateOf(store.voiceUsesCloud) }

    // Barge-in: let the user cut Kaliv off by speaking while she talks. Needs
    // echo cancellation on speaker (the mic hears Kaliv otherwise); trivially
    // safe on a headset. Off by default until it's proven on a device.
    var bargeInEnabled by remember { mutableStateOf(store.bargeInEnabled) }
    var wasInterrupted by remember { mutableStateOf(false) }
    // Barge-in calibration (v1.15.0). The threshold used to be a hardcoded
    // guess with no way to check it. Now: the detector reports what it hears,
    // and the number is settable. Read the peak while speaking over Kaliv,
    // then set the threshold between the idle floor and that peak.
    var bargeInThreshold by remember { mutableStateOf(store.bargeInThreshold) }
    // Kaliv Tools: when on, a chat turn goes through the rig's tool layer and
    // the model may propose an action. A write proposal parks here until the
    // human decides -- nothing has run when this is non-null.
    var toolsMode by remember { mutableStateOf(store.toolsMode) }
    var pendingTool by remember { mutableStateOf<dk.ternedal.modelrig.net.ToolTurn?>(null) }
    // U1-S3c (P2.4 on #2629, rev. 3): the card's owner and rig, fixed when it is proposed.
    var pendingToolOwner by remember { mutableStateOf<dk.ternedal.modelrig.logic.CardOwner?>(null) }
    // The confirmation id whose decision is being sent AND applied. Held until
    // the card's transition (incl. persistence) is done, so a second tap can
    // never send another decision for the same card meanwhile.
    var toolInFlightFor by remember { mutableStateOf<String?>(null) }
    // The card a decision was sent for: from then on only the rig may say what
    // happened (410/409 on a retry), never the local countdown.
    var toolDecisionSentFor by remember { mutableStateOf<String?>(null) }
    // Bounded retry line shown on the card when a decision did not get an answer.
    var toolCardError by remember { mutableStateOf<String?>(null) }
    // A different card (or none) never inherits the previous card's retry line.
    LaunchedEffect(pendingTool?.confirmationId) { toolCardError = null }
    // Audit log viewer. An append-only log nobody can read is only half a
    // safeguard: the point is to SEE what was proposed, approved and refused.
    // Rig-side tool control. The kill switch used to be an env var only, so
    // stopping a misbehaving tool meant restarting the worker. Now it is a tap.
    var showToolCtl by remember { mutableStateOf(false) }
    var registry by remember { mutableStateOf<dk.ternedal.modelrig.net.ToolRegistry?>(null) }
    var registryError by remember { mutableStateOf<String?>(null) }
    var registryBusy by remember { mutableStateOf(false) }

    fun loadRegistry() {
        registryBusy = true
        scope.launch {
            val r = withContext(Dispatchers.IO) {
                runCatching { ModelRigClient(store.baseUrl ?: "", store.token).toolsList() }
            }
            registryBusy = false
            registry = r.getOrNull()
            registryError = r.exceptionOrNull()?.let { friendlyError(it) }
        }
    }

    fun toggleTool(enabled: Boolean, tool: String?) {
        registryBusy = true
        scope.launch {
            val r = withContext(Dispatchers.IO) {
                runCatching {
                    ModelRigClient(store.baseUrl ?: "", store.token).setToolsEnabled(enabled, tool)
                }
            }
            registryBusy = false
            r.getOrNull()?.let { registry = it }
            registryError = r.exceptionOrNull()?.let { friendlyError(it) }
        }
    }
    var liveRms by remember { mutableStateOf(0.0) }
    var peakRms by remember { mutableStateOf(0.0) }
    var hasMicPermission by remember {
        mutableStateOf(
            androidx.core.content.ContextCompat.checkSelfPermission(
                context, android.Manifest.permission.RECORD_AUDIO,
            ) == android.content.pm.PackageManager.PERMISSION_GRANTED,
        )
    }
    // #2166 A: a timer can only ring through a notification. Asked for the first time a timer
    // could not be set because of it; the outcome line already told the user to ask again.
    val notifPermLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { _ -> }
    val micPermLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        hasMicPermission = granted
        if (!granted) {
            voiceError = "Mikrofon-adgang nægtet"
        } else if (showVoice && !recording && !voiceBusy) {
            // Fortsaettelse: overlayet blev aabnet uden permission — start nu.
            startVoiceCaptureGuarded()
        }
    }

    // One spoken turn, STREAMING: stop recording -> upload WAV -> the rig streams
    // back the transcript, then each sentence's audio as it's synthesized. We play
    // each chunk the moment it arrives (queued, in order), so Kaliv starts speaking
    // the first sentence while the rest is still generating -- instead of waiting
    // for the whole reply (the old buffered path felt slow with big cloud models).
    // ASR/TTS stay on the rig; only the LLM step may go to cloud. Off the main thread.
    fun runVoiceTurn(wav: ByteArray) {
        // Capture the original target on the Compose/UI dispatcher, never from IO.
        // A navigation change during ASR/TTS must not retarget persistence.
        val conversationAtVoiceStart = convId
        val navigationRevisionAtVoiceStart = voiceNavigationRevision
        // Its history is read from the screen (P2.3 on #2689).
        if (opening.closed) { voiceError = opening.closedText; return }
        val modelAtVoiceStart = currentModel
        // U1-S3c (P1.1 on #2629, rev. 2): what the turn sends is fixed here, on the UI thread,
        // with its owner: the history shown now (not whatever the list holds later on IO),
        // the rig and the cloud choice.
        val voiceHistoryAtStart = messages.filter { it.role == "user" || it.role == "assistant" }
            .filter { !it.streaming && !it.error && it.text.isNotBlank() }
            .takeLast(12).map { it.role to it.text.take(4000) }
        val voiceBaseAtStart = store.baseUrl ?: ""
        val voiceTokenAtStart = store.token
        val voiceKeyAtStart = if (voiceUsesCloud) store.cloudKey else null
        val voiceCloudModelAtStart = store.voiceCloudModel
        // U4: the instructions a typed turn to the rig carries, so Kaliv is the same when spoken to.
        // Not for a cloud answer: there only the spoken words leave the rig (the client drops them too).
        val voiceSystemAtStart = if (voiceKeyAtStart == null) store.rigSystem.trim() else null
        // Per turn: a Stop of this turn can never be undone by the next turn
        // resetting a shared flag, and every callback below checks it.
        val cancellation = dk.ternedal.modelrig.voice.VoiceTurnCancellation()
        voiceCancellation = cancellation
        val playbackStop = cancellation.stopFlag
        voiceBusy = true; voiceError = null; wasInterrupted = false
        speaking = false
        voiceJob = scope.launch {
            // Audio chunks flow from the network reader (producer) to the player
            // (consumer) through this channel. Unlimited: sentences are small and
            // we never want the reader to block on a slow player.
            val audioChan = Channel<Pair<ByteArray, String?>>(Channel.UNLIMITED)
            // The rig's body follows what the phone plays: report start and end
            // of each sentence against its utterance id (slice B sync).
            val bodyReporter = dk.ternedal.modelrig.net.BodyPlaybackReporter(store.baseUrl.orEmpty(), store.token.orEmpty())
            var transcriptText = ""
            var transcriptShown = false
            var replyIdx = -1
            // The assistant bubble this turn owns. Every write checks that the
            // slot still holds it (by identity), so a list that was cleared and
            // refilled meanwhile -- another conversation -- is never touched.
            var replyBubble: Msg? = null
            fun updateOwnReply(update: (Msg) -> Msg?) {
                replyBubble = dk.ternedal.modelrig.voice.updateOwnedSlot(messages, replyIdx, replyBubble, update)
            }
            val replyBuilder = StringBuilder()
            var usedModel: String? = null
            // The words the rig closed the turn with, and the cloud model it says wrote them.
            var cloudReply: Pair<String, dk.ternedal.modelrig.logic.CloudAnswer>? = null
            var streamError: Pair<Int, String>? = null

            // Player: pull decoded WAVs and play each in order via playWav, which
            // blocks until that sentence finishes (or barge-in/stop cuts it).
            val detector = if (bargeInEnabled && hasMicPermission) {
                dk.ternedal.modelrig.voice.BargeInDetector(rmsThreshold = bargeInThreshold.toDouble())
            } else null
            val player = launch(Dispatchers.IO) {
                for ((bytes, utteranceId) in audioChan) {
                    if (playbackStop.get()) break
                    if (voiceCancellation === cancellation) speaking = true
                    bodyReporter.report(utteranceId, "started")
                    val cut = dk.ternedal.modelrig.voice.VoiceCapture.playWav(bytes, detector, playbackStop)
                    bodyReporter.report(utteranceId, "ended")
                    // Barge-in ends the turn: stop the audio and close the stream.
                    if (cut) { wasInterrupted = true; cancellation.stop(); break }
                }
                if (voiceCancellation === cancellation) speaking = false
            }
            // Poll the barge-in detector at 5 Hz to drive the on-screen RMS meter
            // (liveRms / peakRms). The streaming rewrite has to carry this over
            // explicitly -- without it the meter sits frozen at 0 for the whole
            // spoken turn even though barge-in detection still works.
            val meter = detector?.let {
                launch {
                    while (isActive) {
                        liveRms = it.lastRms; peakRms = it.peakRms
                        delay(200)
                    }
                }
            }

            // U1-S3e: the turn's message id (the transcript's, as the rig records it) and its
            // conversation, which exists before the turn so the rig can record it (section 15).
            // A new conversation is made here, as a text turn's admission does; if the turn
            // saves nothing, an empty one made for it goes again (finally below).
            val voiceUserId = dk.ternedal.modelrig.net.ConversationClient.newMessageId()
            var voiceConv = conversationAtVoiceStart
            var madeForTurn: Long? = null
            var savedTurn = false
            var turnRecorded = false
            try {
                if (voiceConv == null) {
                    val made = withContext(Dispatchers.IO) {
                        db.newConversation("rig", modelAtVoiceStart, dk.ternedal.modelrig.logic.RecordedRigTurn.VOICE_PLACEHOLDER)
                    }
                    madeForTurn = made
                    if (!mayPersistCompletedVoiceTurn(
                            null, convId, navigationRevisionAtVoiceStart, voiceNavigationRevision, playbackStop.get()
                        )) return@launch
                    voiceConv = made
                    convId = made
                    onConvChanged(made)
                }
                val turnConv = voiceConv ?: return@launch
                withContext(Dispatchers.IO) {
                    // U1-S3c (P1.1 on #2629): no audio or history leaves the phone for a
                    // conversation deleted on the rig, whatever the screen shows.
                    dk.ternedal.modelrig.logic.RigReadOnly.check(db::isRigDeleted, turnConv)
                    // U1-S3e: the rig records the voice turn (O6), as a chat turn.
                    val voiceTarget = dk.ternedal.modelrig.logic.RecordedRigTurn.Target(voiceBaseAtStart, voiceTokenAtStart)
                    val voiceRecord = dk.ternedal.modelrig.logic.RecordedRigTurn.prepareVoice(
                        target = voiceTarget,
                        conversationRef = db.conversationRef(turnConv),
                        userMessageId = voiceUserId,
                        model = modelAtVoiceStart,
                        binding = { db.bindingOf(turnConv) },
                        bind = { voiceTarget.key != null && db.bindRig(turnConv, voiceTarget.key) },
                        register = { c -> cancellation.register(c) },
                        stopped = { playbackStop.get() },
                    )
                    turnRecorded = voiceRecord != null
                    val b64 = android.util.Base64.encodeToString(wav, android.util.Base64.NO_WRAP)
                    val key = voiceKeyAtStart
                    // Snapshot taken at the turn's start, before ASR appends the current turn; error
                    // bubbles are shown, never sent as history (Msg.error), as on the text path.
                    val voiceHistory = voiceHistoryAtStart
                    ModelRigClient(voiceBaseAtStart, voiceTokenAtStart).voiceConverseStream(
                        b64,
                        language = "da",
                        model = if (key != null) voiceCloudModelAtStart else modelAtVoiceStart,
                        cloudBaseUrl = if (key != null) "https://ollama.com" else null,
                        cloudKey = key,
                        history = voiceHistory,
                        // The turn's own handle, not the shared text-stream
                        // activeCall: Stop must close THIS stream, and the
                        // turn's cleanup must not clear a text call's handle.
                        registerCall = { c -> cancellation.register(c) },
                        record = voiceRecord,
                        system = voiceSystemAtStart,
                        // After Stop or barge-in nothing from this turn may
                        // touch the message list: by then it may belong to a
                        // new conversation ("Ny samtale" clears it in place).
                        onTranscript = { t ->
                            if (playbackStop.get()) return@voiceConverseStream
                            val tt = t.trim()
                            if (tt.isNotEmpty() && !transcriptShown) {
                                transcriptShown = true
                                transcriptText = tt
                                voiceTranscript = tt
                                // messages is a SnapshotStateList -- safe to mutate
                                // from this IO thread; the recomposer picks it up.
                                // Set replyIdx synchronously (the callbacks run in
                                // order on the reader thread) so the first chunk
                                // can reference it.
                                messages.add(Msg("user", tt))
                                replyIdx = messages.size
                                // Stemme-turen har ingen turnPlan i scope; defaulten er den rigtige.
                                val bubble = Msg("assistant", "", streaming = true)
                                messages.add(bubble)
                                replyBubble = bubble
                            }
                        },
                        onChunk = { _, text, chunkB64, utteranceId ->
                            if (playbackStop.get()) return@voiceConverseStream
                            if (replyBuilder.isNotEmpty()) replyBuilder.append(" ")
                            replyBuilder.append(text.trim())
                            updateOwnReply { it.copy(text = stripEmojis(replyBuilder.toString())) }
                            if (chunkB64.isNotEmpty() && !playbackStop.get()) {
                                val bytes = android.util.Base64.decode(chunkB64, android.util.Base64.DEFAULT)
                                audioChan.trySend(bytes to utteranceId)
                            }
                        },
                        onDone = { reply, m, cloud ->
                            if (playbackStop.get()) return@voiceConverseStream
                            usedModel = m
                            val finalText = stripEmojis(reply.trim().ifEmpty { replyBuilder.toString() })
                            cloudReply = dk.ternedal.modelrig.logic.CloudAnswer.ofVoice(cloud, m, finalText)?.let { finalText to it }
                            updateOwnReply {
                                it.copy(
                                    text = finalText,
                                    streaming = false, voiceModel = m, voiceViaCloud = cloud,
                                )
                            }
                        },
                        onError = { status, detail ->
                            // A stopped turn has no error to show.
                            if (!playbackStop.get()) streamError = status to detail
                        },
                    )
                }
                // The network stream is done; close the channel so the player
                // finishes the queued sentences, then wait for it.
                audioChan.close()
                player.join()

                streamError?.let { (status, detail) ->
                    // Server detail is never echoed (#779 pkt. 7/8); the status maps to a hint.
                    voiceError = friendlyError(ModelRigException("voice failed ($status)"))
                    // A terminal error is not a completed assistant turn.
                    // Never persist partial generated chunks as conversation memory.
                    return@launch
                }

                // Persist the finished turn like a normal rig turn.
                // Persist the finished turn like a normal rig turn, using the
                // captured transcript (not a fragile read-back from the message
                // list). If the reply is empty (e.g. all-markup), still persist
                // the user turn but skip an empty assistant row, and drop the
                // empty bubble from the UI.
                val finalReply = replyBuilder.toString().trim()
                if (finalReply.isEmpty()) updateOwnReply { if (it.text.isBlank()) null else it }
                // Preserve the original conversation target and do not save a
                // stopped turn (including when the user navigated away).
                if (!mayPersistCompletedVoiceTurn(
                        turnConv, convId, navigationRevisionAtVoiceStart,
                        voiceNavigationRevision, playbackStop.get()
                    )) return@launch
                // Both messages are one durable SQLite transaction, under the turn's ids. Do
                // not read/write Compose navigation state from an IO dispatcher.
                dk.ternedal.modelrig.logic.LocalSave.cards.settled() // as a text turn (P2.2 on #2689)
                val receipt = withContext(Dispatchers.IO) {
                    val saved = if (turnRecorded) {
                        // Rev. 4 (P2.4b/P2.4c): a recorded turn is stored as the rig's journal holds
                        // it, read now that its stream has ended (the rig ends it after its write).
                        val r = dk.ternedal.modelrig.logic.readVoiceReceipt(
                            read = {
                                val rigKey = dk.ternedal.modelrig.logic.ConversationSync.rigKey(voiceTokenAtStart)
                                val ref = db.conversationRef(turnConv)
                                // Rev. 5 (P2.4d): a read that cannot be made is not a complete one.
                                rigKey != null && ref != null &&
                                    dk.ternedal.modelrig.logic.ConversationSync.pullOne(
                                        dk.ternedal.modelrig.net.ConversationClient(voiceBaseAtStart, voiceTokenAtStart),
                                        db.syncLocal(), rigKey,
                                        dk.ternedal.modelrig.net.ConversationClient.RemoteConversation(
                                            ref, transcriptText.take(40), "rig", modelAtVoiceStart, 0L,
                                        ),
                                        normalize = ::stripEmojis,
                                    ).complete
                            },
                            // Rev. 5 (P2.4e): both of the turn's ids, as the rig records them.
                            user = { db.hasClientMessage(turnConv, voiceUserId) },
                            reply = {
                                db.hasClientMessage(
                                    turnConv, dk.ternedal.modelrig.net.ConversationClient.replyMessageId(voiceUserId),
                                )
                            },
                        )
                        // Kept unless the journal was read to its end and holds neither message.
                        savedTurn = r != dk.ternedal.modelrig.logic.VoiceReceipt.MISSING
                        // The rig recorded these words for this turn and says the cloud wrote them.
                        cloudReply?.let { (words, by) ->
                            db.cloudReplyIsOnRig(turnConv, dk.ternedal.modelrig.net.ConversationClient.replyMessageId(voiceUserId), words, by)
                        }
                        r
                    } else {
                        // Unrecorded: saved as before, without the turn's ids.
                        savedTurn = db.addCompletedVoiceTurn(turnConv, transcriptText, finalReply, cloud = cloudReply?.second) !=
                            ChatDb.VoiceSave.NOT_SAVED
                        null
                    }
                    if (savedTurn && madeForTurn == turnConv && transcriptText.isNotBlank()) {
                        db.renameConversation(turnConv, transcriptText.take(40))
                    }
                    saved
                }
                if (receipt == dk.ternedal.modelrig.logic.VoiceReceipt.MISSING) {
                    voiceError = "Rig'en gemte ikke stemmeturen i samtalen. Prøv igen."
                }
            } catch (e: CancellationException) {
                wasInterrupted = true
                cancellation.stop()
                audioChan.close()
                throw e
            } catch (e: Exception) {
                // Stop and barge-in close OkHttp on purpose; the IOException
                // that follows is not an error to show in the voice overlay.
                if (!playbackStop.get()) voiceError = safeErrorText(e, "stemme-fejl")
                audioChan.close()
                // Codex review 6428979906 on #2643: a deletion the rig confirms is marked here, as a
                // text turn does, so the conversation is read-only before any further send.
                // Rev. 1 (P2-CD1): the mark and the screen's read-only state are one step a Stop
                // cannot split; the turn's own conversation and rig, never the screen's current ones.
                dk.ternedal.modelrig.logic.ConfirmedDeletion.markAfterFailure(
                    err = e,
                    conv = voiceConv,
                    rigKey = dk.ternedal.modelrig.logic.RecordedRigTurn.Target(voiceBaseAtStart, voiceTokenAtStart).key,
                    ref = { c -> db.conversationRef(c) },
                    confirm = { ref -> dk.ternedal.modelrig.net.ConversationClient(voiceBaseAtStart, voiceTokenAtStart).confirmGone(ref) },
                    markDb = { c, key -> db.markRigDeleted(c, key) },
                    onMarked = { c -> if (convId == c) rigDeleted = true },
                )
            } finally {
                // U1-S3e: a conversation made for this turn that took nothing goes again.
                madeForTurn?.let { made ->
                    if (!savedTurn) {
                        // Rev. 2 (P2.3): a screen still on the removed conversation lets go of it.
                        // Rev. 3 (P2.3a): removal and decision both survive a Stop.
                        dk.ternedal.modelrig.logic.removeEmptyVoiceConversation(
                            Dispatchers.IO, { db.deleteConversationIfEmpty(made) },
                        ) { removed ->
                            if (dk.ternedal.modelrig.logic.releaseRemovedVoiceConversation(
                                    made, removed, convId, navigationRevisionAtVoiceStart, voiceNavigationRevision,
                                )
                            ) {
                                messages.clear(); convId = null; onConvChanged(null)
                            }
                        }
                    }
                }
                cancellation.clear()
                // A stopped stream may have added an assistant bubble before its
                // final onDone. Never leave it marked as streaming: it would spin
                // forever and be left out of later history.
                updateOwnReply { partial ->
                    when {
                        !partial.streaming -> partial
                        partial.text.isBlank() -> null
                        else -> partial.copy(streaming = false)
                    }
                }
                player.cancel()
                meter?.cancel()
                // peakRms survives the turn: it's the measurement of the loudest
                // barge-in attempt. liveRms resets to 0 (nothing playing now).
                detector?.let { liveRms = 0.0; peakRms = it.peakRms }
                // Only the current turn resets the shared UI state; a late
                // finish of a stopped turn must not clear a newer one.
                if (voiceCancellation === cancellation) {
                    voiceCancellation = null
                    speaking = false
                    voiceBusy = false
                    voiceJob = null
                }
            }
        }
    }

    /**
     * Cut the current voice turn short. Order matters: raise the turn's flag
     * first so a blocking playWav write returns and no callback writes any
     * more, then close its HTTP stream, then cancel the coroutine. Cancelling
     * first would leave the audio playing until the WAV ran out.
     */
    fun stopVoiceTurn() {
        voiceCancellation?.stop()
        voiceJob?.cancel()
    }
    val pickImage = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        pendingImageError = null
        scope.launch {
            val result = withContext(Dispatchers.IO) {
                runCatching {
                    val bytes = context.contentResolver.openInputStream(uri)?.use { it.readBytes() }
                        ?: throw UserFacingException("kunne ikke læse billedet")
                    // Cap at ~8 MB raw to avoid oversized base64 payloads / OOM.
                    if (bytes.size > 8 * 1024 * 1024) throw UserFacingException("billedet er for stort (max 8 MB)")
                    android.util.Base64.encodeToString(bytes, android.util.Base64.NO_WRAP)
                }
            }
            result.onSuccess { pendingImageB64 = it }
                .onFailure { pendingImageError = safeErrorText(it, "Billedet kunne ikke vedhæftes.") }
        }
    }

    // Reads the picked document's text content + display name, then POSTs it
    // to the RAG index. txt/md only — no PDF/DOCX extraction (matches the
    // worker's plain-text ingest contract).
    val pickDocument = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        ingesting = true; ingestError = null; ingestStatus = "Læser fil…"
        scope.launch {
            val result = withContext(Dispatchers.IO) {
                runCatching {
                    val resolver = context.contentResolver
                    var name = uri.lastPathSegment ?: "dokument"
                    resolver.query(uri, null, null, null, null)?.use { c ->
                        val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                        if (idx >= 0 && c.moveToFirst()) name = c.getString(idx)
                    }
                    val mime = resolver.getType(uri) ?: ""
                    val lower = name.lowercase()
                    val isPdf = mime == "application/pdf" || lower.endsWith(".pdf")
                    val isDocx = mime == "application/vnd.openxmlformats-officedocument.wordprocessingml.document" ||
                        lower.endsWith(".docx")
                    val isPptx = mime == "application/vnd.openxmlformats-officedocument.presentationml.presentation" ||
                        lower.endsWith(".pptx")
                    // Extension first for HTML: providers report saved pages as
                    // text/html, but also sometimes as text/plain, and a page
                    // sent through ingestText would keep all its markup.
                    val isHtml = lower.endsWith(".html") || lower.endsWith(".htm") || mime == "text/html"
                    val bytes = resolver.openInputStream(uri)?.use { it.readBytes() }
                        ?: throw UserFacingException("kunne ikke læse filen")
                    if (bytes.isEmpty()) throw UserFacingException("filen er tom")
                    val client = ModelRigClient(store.baseUrl ?: "", store.token)

                    // Spoerg riggen FOER filen sendes. Den udgivne core-worker
                    // sendes uden PyMuPDF/python-docx/python-pptx, og uden det
                    // her bruger brugeren et filvalg, en upload og en ventetid
                    // paa at faa rigens raa fejl. Blokerer kun paa et
                    // UDTRYKKELIGT nej -- aeldre rig eller mislykket probe
                    // sender som hidtil.
                    val format = when {
                        isPdf -> IngestCapability.Format.PDF
                        isDocx -> IngestCapability.Format.DOCX
                        isPptx -> IngestCapability.Format.PPTX
                        isHtml -> IngestCapability.Format.HTML
                        else -> IngestCapability.Format.TEXT
                    }
                    val verdict = IngestCapability.check(format, client.workerCapabilities())
                    if (verdict is IngestCapability.Verdict.Blocked) {
                        throw UserFacingException(verdict.reason)
                    }

                    when {
                        isPdf -> name to client.ingestPdf(name, bytes)
                        isDocx -> name to client.ingestDocx(name, bytes)
                        isPptx -> name to client.ingestPptx(name, bytes)
                        isHtml -> name to client.ingestHtml(name, bytes)
                        else -> {
                            // Plain text/markdown: send decoded text as before.
                            val text = bytes.toString(Charsets.UTF_8)
                            if (text.isBlank()) throw UserFacingException("filen er tom")
                            name to client.ingestText(name, text)
                        }
                    }
                }
            }
            ingesting = false
            result.onSuccess { (name, r) ->
                ingestStatus = "Ingesteret: $name (${r.chunksAdded} chunks)"
                val res2 = withContext(Dispatchers.IO) {
                    runCatching { ModelRigClient(store.baseUrl ?: "", store.token).listRagSources() }
                }
                res2.onSuccess { ragSources = it }
            }.onFailure { ingestError = safeErrorText(it, "Indlæsning fejlede.") }
        }
    }

    // Load the requested conversation (or none). Restores source/model from its
    // metadata when that source is still configured.
    // Re-read the persisted cloud model when the picker changed it.
    // Hent rigens evner naar forbindelsen skifter. Fejler den, forbliver
    // workerCaps UNKNOWN og alt er tilladt -- et mislykket probe maa ikke
    // amputere en app der virker.
    LaunchedEffect(store.baseUrl, store.token) {
        val b = store.baseUrl
        workerCaps = if (b.isNullOrBlank()) WorkerCapabilities.UNKNOWN
        else withContext(Dispatchers.IO) {
            ModelRigClient(b, store.token).workerCapabilities()
        }
    }

    LaunchedEffect(cloudModelTick) { cloudModel = store.cloudModel }

    LaunchedEffect(openConvId, openAttempt) {
        // The send path creates the conversation lazily and reports its id
        // through onConvChanged -- which lands right here, while the first
        // reply is still streaming. Clearing and reloading on THAT change
        // replaced the list under the stream's feet: the first delta then
        // indexed past the reloaded [user] and killed the app (#789: crash on
        // the first send after a fresh pairing, never after a restart, where
        // convId already exists). Only a switch to a DIFFERENT conversation
        // reloads; the id this screen just minted is already on screen.
        // P2.3 on #2689: the decision, and no turn until the conversation is on screen: ConversationOpen.
        val published = opening.open(openConvId, shown = convId, clear = {
            voiceNavigationRevision++
            pendingToolOwner = null
            // A voice turn belongs to the conversation it started in.
            stopVoiceTurn()
            messages.clear()
            // A pending confirmation belongs to the conversation that proposed it.
            // Leaving it on screen across a switch means approving an action in the
            // wrong context -- the confirmation_id still points at the old thread.
            // The rig would happily execute it: it parked the arguments, not the UI.
            pendingTool = null
            showToolCtl = false
            convId = openConvId
            rigDeleted = false // read with the conversation, below (N5 on #2689)
        }, ready = { dk.ternedal.modelrig.logic.LocalSave.cards.settled() }, read = { id -> withContext(Dispatchers.IO) {
            val rows = db.loadMessagesWithMedia(id) to db.isRigDeleted(id)
            // Last: a conversation deleted while it was read is missing, not empty.
            db.conversationMeta(id)?.let { Triple(it, rows.first, rows.second) }
        } }) { (meta, msgs, deletedOnRig) ->
            // A mark that landed while the rows were read is kept.
            if (deletedOnRig) rigDeleted = true
            // Strip emojis from OLD assistant replies on load too. The finalize-time
            // strip only cleans new replies; without this, opening a conversation
            // made before the persona/strip landed still shows the old 🌟✨ filler.
            // #2419: stored image-job ids come back as bubbles, which re-poll the rig.
            // U1-S3c-3: saved ids come back, so a retry names the same message; an unanswered
            // last message offers "Prøv igen" (owner decision 19/12). Rev. 1 (N2): one pure step.
            dk.ternedal.modelrig.logic.ReopenRetry.restore(msgs, busy, rigDeleted, ::stripEmojis).forEach { r ->
                messages.add(
                    Msg(r.role, r.text, at = null, mediaJobs = r.mediaJobs, clientMessageId = r.clientMessageId, error = r.error, note = r.note),
                )
                r.cloud?.let { by -> messages[messages.lastIndex] = messages.last().copy(cloud = by) }
            }
            // NB: for cloud we deliberately do NOT restore the model from
            // the conversation's metadata. store.cloudModel (set in the
            // picker) is the single authority for which cloud model runs;
            // restoring per-conversation here fought the picker and left
            // the chip showing a stale model after a switch (Anders, 8/7).
            if (meta.source == "cloud" && hasCloud) { mode = "cloud"; ragMode = false }
            if (meta.source == "rag" && hasRig) { mode = "rig"; ragMode = true; if (meta.model.isNotBlank()) { currentModel = meta.model } }
            if (meta.source == "rig" && hasRig) { mode = "rig"; ragMode = false; if (meta.model.isNotBlank()) { currentModel = meta.model } }
            // Cloud model always reflects the current default, even after
            // loading an old conversation.
            cloudModel = store.cloudModel
        }
        if (published && openConvId != null) {
            // #2475: jobs the rig recorded for this conversation that no message shows -- the
            // app died between the rig's answer and its own save. Older rigs, no pairing, no
            // network: nothing happens. Ownership (this conversation still open, nothing in
            // flight) is read before writing and before showing; the write is serialized in
            // ChatDb. Switching conversation also cancels this effect.
            val ownerConv: Long = openConvId
            dk.ternedal.modelrig.logic.MediaJobReconcile.restore(
                fetchRecent = {
                    withContext(Dispatchers.IO) {
                        runCatching { dk.ternedal.modelrig.net.MediaJobClient(store.baseUrl, store.token).recent() }.getOrNull()
                    }
                },
                stillOwns = {
                    convId == ownerConv && dk.ternedal.modelrig.logic.MediaJobReconcile.mayRun(busy, toolInFlightFor != null)
                },
                addMissing = { recent -> withContext(Dispatchers.IO) { db.addMissingMediaJobs(ownerConv, recent) } },
                publish = { restored -> messages.add(Msg("assistant", "", mediaJobs = restored)) },
            )
        }
    }

    LaunchedEffect(messages.size, messages.lastOrNull()?.text?.length) {
        if (messages.isNotEmpty()) listState.scrollToItem(messages.size - 1)
    }

    val onSend: () -> Unit = onSend@{
        // U1-S3c (P1.1 on #2629, rev. 3): a message from the offline queue leaves the queue
        // only once this turn has been accepted for its conversation (below); any refusal on
        // the way keeps it queued.
        val fromQueue = queueSendItem
        queueSendItem = null
        // U1-S3c (P1.1 on #2629, rev. 5): a queued message is sent as itself; the draft and its
        // picture are not touched by it (TurnAdmission.take).
        val taken = dk.ternedal.modelrig.logic.TurnAdmission.take(input, pendingImageB64, fromQueue?.text)
        val t = taken.text
        // Allow an image-only turn (vision: "describe this" with no text).
        if ((t.isEmpty() && taken.image == null) || busy) return@onSend
        if (rigDeleted || opening.closed) return@onSend
        // An open confirmation card blocks a new turn (desktop #933).
        if (!dk.ternedal.modelrig.logic.ToolConfirmationPolicy.newTurnEnabled(pendingTool != null)) return@onSend
        val userMessageId = dk.ternedal.modelrig.net.ConversationClient.newMessageId()
        messages.add(Msg("user", t, clientMessageId = userMessageId)); input = taken.draftAfter; busy = true
        val turnStop = dk.ternedal.modelrig.logic.RecordedRigTurn.Stop()
        activeStop = turnStop
        // Route decision comes from the ONE table-tested router (see
        // TurnRouter) -- the retry path derives its flags from the same place,
        // so send and retry cannot diverge again.
        val turnPlan = TurnRouter.plan(TurnInput(mode, toolsMode, ragMode, store.cloudKey != null, allowRagCloud))
        val useCloud = turnPlan.useCloud
        val useRag = turnPlan.useRag
        val sys = (if (useCloud) store.cloudSystem else store.rigSystem).trim()
        val convo = messages.filter { !it.error }.map { it.role to it.text }
        val history = trimHistory(sys, convo)
        // What the cloud is sent, also when it only steps in for the rig: the rig's instructions stay with the rig.
        val cloudHistory = trimHistory(store.cloudSystem.trim(), convo)
        // The pictures this conversation holds, for the rig's "det billede" (#2459).
        val pictureJobs = dk.ternedal.modelrig.ui.chat.MediaTurnJobs.pictures(messages.map { it.mediaJobs })
        val idx = messages.size
        messages.add(Msg("assistant", "", streaming = true, status = TurnStatus.PREPARING))
        val rigModel = currentModel
        val cModel = cloudModel
        val srcFilter = ragSourceFilter
        // Capture + clear the pending image now (this turn owns it). RAG is
        // text retrieval, not vision, so images are only sent on cloud/rig
        // chat, never the RAG branch.
        val imageB64 = if (useRag) null else taken.image
        pendingImageB64 = taken.imageAfter
        // U1-S3c (P2.4 on #2629): the turn's conversation, rig and navigation are fixed
        // here, before anything suspends: a switch meanwhile cannot give the turn another owner.
        val convAtSend = convId
        val navAtSend = voiceNavigationRevision
        val rigTarget = dk.ternedal.modelrig.logic.RecordedRigTurn.Target(store.baseUrl ?: "", store.token)
        scope.launch {
            // persist: create conversation lazily, then the user message
            // U1-S3c (P1.1 on #2629, rev. 4): admitted against the database (TurnAdmission):
            // the user message stored in its conversation, or nothing is sent.
            // A card's line is stored before the next question (P2.2 on #2689).
            dk.ternedal.modelrig.logic.LocalSave.cards.settled()
            val admission = withContext(Dispatchers.IO) {
                dk.ternedal.modelrig.logic.TurnAdmission.admit(
                    conversation = convAtSend,
                    isRigDeleted = { db.isRigDeleted(it) },
                    newConversation = {
                        db.newConversation(
                            source = if (useCloud) "cloud" else if (useRag) "rag" else "rig",
                            model = if (useCloud) cModel else rigModel,
                            title = t,
                        )
                    },
                    store = { id -> db.addMessage(id, "user", t, clientId = userMessageId) },
                )
            }
            // A queued message leaves the queue exactly when its turn was admitted.
            dk.ternedal.modelrig.logic.TurnAdmission.settleQueued(fromQueue, admission) { queued = queueStore.remove(it) }
            if (admission !is dk.ternedal.modelrig.logic.TurnAdmission.Result.Admitted) {
                // Refused before anything was sent: no message was taken. The two bubbles this
                // send put up go again, the draft comes back, and one line says why.
                if (voiceNavigationRevision == navAtSend && convId == convAtSend) {
                    if (messages.getOrNull(idx)?.streaming == true && messages.getOrNull(idx - 1)?.clientMessageId == userMessageId) {
                        messages.removeAt(idx)
                        messages.removeAt(idx - 1)
                    }
                    val why = if (admission is dk.ternedal.modelrig.logic.TurnAdmission.Result.DeletedOnRig) {
                        rigDeleted = true
                        dk.ternedal.modelrig.net.ConversationGoneException.TEXT
                    } else {
                        "Beskeden kunne ikke gemmes på telefonen, så den blev ikke sendt."
                    }
                    messages.add(Msg("assistant", why, error = true))
                    // The draft (text and picture) comes back; a queued message is still queued.
                    val (draft, picture) = dk.ternedal.modelrig.logic.TurnAdmission.restore(input, pendingImageB64, taken, fromQueue != null)
                    input = draft
                    pendingImageB64 = picture
                }
                activeCall = null
                if (activeStop === turnStop) activeStop = null
                busy = false
                return@launch
            }
            val cid = admission.conversation
            // #2475: the conversation's rig-facing id. A media job the turn queues records it,
            // so the job can be put back here if the app dies before its own save.
            val convRef = withContext(Dispatchers.IO) { db.conversationRef(cid) }
            if (convId == null && convAtSend == null && voiceNavigationRevision == navAtSend) { convId = cid; onConvChanged(cid) }
            // U1-S3c (P2.4 on #2629, rev. 2): the reply is the turn's, the screen is touched only
            // while it still shows this turn (see TurnOwner).
            val owner = dk.ternedal.modelrig.logic.TurnOwner(navAtSend, cid)
            fun shown() = owner.owns(voiceNavigationRevision, convId)

            val onDelta: (String) -> Unit = { delta ->
                owner.append(delta)
                scope.launch {
                    // Nested launch: an exception here is NOT caught by the
                    // runCatching around the stream -- it is an app crash. Guard
                    // the index; a replaced list means the user moved on.
                    val cur = (if (shown()) messages.getOrNull(idx) else null) ?: return@launch
                    messages[idx] = cur.copy(text = cur.text + delta)
                }
            }
            val onContext: (List<dk.ternedal.modelrig.net.UsedChunk>) -> Unit = { cs ->
                scope.launch {
                    val cur = (if (shown()) messages.getOrNull(idx) else null) ?: return@launch
                    messages[idx] = cur.copy(context = cs)
                }
            }
            val onSources: (List<String>) -> Unit = { srcs ->
                scope.launch {
                    val cur = (if (shown()) messages.getOrNull(idx) else null) ?: return@launch
                    messages[idx] = cur.copy(sources = srcs)
                }
            }
            val onPerson: (String) -> Unit = { label ->
                scope.launch {
                    val cur = (if (shown()) messages.getOrNull(idx) else null) ?: return@launch
                    messages[idx] = cur.copy(personLabel = label)
                }
            }
            val onMediaJobs: (List<dk.ternedal.modelrig.net.MediaJobRef>) -> Unit = { ids ->
                owner.mediaJobs = ids
                scope.launch {
                    val cur = (if (shown()) messages.getOrNull(idx) else null) ?: return@launch
                    messages[idx] = cur.copy(mediaJobs = ids)
                }
            }
            // U5-V3: "Gør klar" until a request for the answer is really sent, then the plan's status
            // and the rig's own phases. Every answering request goes through [hook] or [sent].
            val sending = dk.ternedal.modelrig.logic.AnswerSending(
                turnPlan, turnStop,
                isCurrent = { activeStop === turnStop && shown() },
                post = { block -> scope.launch { block() } },
                update = { next -> messages.getOrNull(idx)?.let { if (it.streaming) messages[idx] = it.copy(status = next(it.status)) } },
            )
            // U5-V5: the bubble says which cloud model wrote it.
            var turnCloud: dk.ternedal.modelrig.logic.CloudAnswer? = null // saved with the reply, whatever is on screen
            val onCloud: (dk.ternedal.modelrig.logic.CloudAnswer) -> Unit = { by ->
                turnCloud = by
                scope.launch { val cur = (if (shown()) messages.getOrNull(idx) else null) ?: return@launch; messages[idx] = cur.copy(cloud = by) }
            }
            val fromCloud = { fallback: Boolean -> dk.ternedal.modelrig.logic.CloudWords(fallback, onCloud, onDelta) }
            val onPhase = sending::phase
            val sent = sending::sent
            val hook = sending.sent { activeCall = it; turnStop.register(it) }
            // U1-S3 (P2.5): one rig for the whole turn -- its probe, create, chat and the
            // background write -- however the settings change meanwhile.
            val rigBase = rigTarget.base
            val rigToken = rigTarget.token
            val rigKey = rigTarget.key

            // Set when the opt-in cloud fallback answered (CloudFallbackPolicy:
            // only on a clean pre-emit failure that the user did not stop).
            var didFallback = false
            // Tools work in cloud mode too -- but only by routing the cloud
            // model THROUGH the rig, because that is where the gate lives. The
            // app's direct CloudClient path has no tools at all: nothing to
            // bypass, since the tool layer simply isn't on that road.
            val useTools = turnPlan.useTools
            // RAG and Tools compose: documents ground the answer, and the model
            // may still propose an action about them. Retrieval runs against the
            // rig's index; sending those chunks to a CLOUD model is gated behind
            // the D4 consent toggle (allowRagCloud), off by default.
            val toolsWithRag = turnPlan.toolsWithRag
            var proposal: dk.ternedal.modelrig.net.ToolTurn? = null
            // U1-S3f: the record a recorded tool turn ran with; its card is confirmed with it.
            var toolRecord: dk.ternedal.modelrig.net.RecordedTurn? = null
            // U1-S3f rev. 1: the rig's answer and this device's line under it, kept apart when saved.
            var toolAnswer: String? = null
            var toolFollowUp: String? = null
            // P2.1 on #2668: an unrecorded tool turn is marked first and never offered again.
            var notRepeatable = false
            val err = withContext(Dispatchers.IO) {
                runCatching {
                    // U1-S3c (P1.1 on #2629): read-only is checked against the database before anything
                    // is sent, to the rig or the cloud, whatever the screen shows.
                    dk.ternedal.modelrig.logic.RigReadOnly.check(db::isRigDeleted, cid)
                    when {
                        // Tools: not a stream. One turn in, either an answer or a
                        // proposal that has executed nothing. Checked before RAG and
                        // cloud because it is the most restrictive mode.
                        useTools -> {
                            val viaCloud = useCloud // as sent: a later switch cannot redirect the turn
                            // Tools live behind the rig's gate, so cloud+tools
                            // routes THROUGH the rig -- a tailnet address the
                            // phone can't reach with Tailscale off (on-device
                            // 14/7: first send hung/errored, while retry --
                            // whose path has no tools branch -- answered
                            // instantly via CloudClient). Probe the rig fast;
                            // if it is unreachable in cloud mode, degrade to
                            // plain cloud chat WITHOUT tools and say so,
                            // instead of hanging on a route that cannot work.
                            // No implicit downgrade (audit P1-2): "slet model X"
                            // silently answered WITHOUT tools changes what the
                            // turn means. Fail fast with the choice spelled out
                            // -- retry (needs the rig) or turn Tools off for
                            // plain cloud chat. Also fixes P2-1: no synthetic
                            // note in the bubble, so a later error shows as the
                            // real error, not "[afbrudt]".
                            // history minus the just-added user turn (the rig
                            // appends that itself; sending it twice makes the
                            // model answer its own echo) and minus the system
                            // prompt, which now travels in its own field.
                            val prior = history.dropLast(1).filter { it.first != "system" }
                            // U1-S3 (P2.5a.1/P2.5b): the pinned rig, the binding and the sticky Stop
                            // of the turn, the cloud+tools reachability probe included.
                            val turn = dk.ternedal.modelrig.logic.RecordedRigTurn.tools( // U1-S3f: recorded (O6)
                                rigTarget, conversationRef = convRef, userMessageId = userMessageId, userText = t,
                                model = if (viaCloud) cModel else rigModel, binding = { db.bindingOf(cid) },
                                bind = { rigKey != null && db.bindRig(cid, rigKey) }, stop = turnStop, viaCloud = viaCloud,
                                unreachable = { dk.ternedal.modelrig.net.ModelRigException("Riggen kan ikke nås, og Tools er slået til — tool-kørsel går gennem riggens sikkerhedsgate. Prøv igen når riggen kan nås (Tailscale/hjemmenetværk), eller slå Tools fra for at chatte direkte med cloud uden tools.") },
                                markNotRepeatable = { db.markNotRepeatable(cid, userMessageId).also { notRepeatable = it } },
                            ) { rigClient, recorded -> toolRecord = recorded; rigClient
                                .toolsChatStream(
                                    t,
                                    model = if (viaCloud) cModel else rigModel,
                                    cloudBaseUrl = if (viaCloud) "https://ollama.com" else null,
                                    cloudKey = if (viaCloud) store.cloudKey else null,
                                    history = prior,
                                    rag = toolsWithRag,
                                    ragSource = if (toolsWithRag) srcFilter else null,
                                    allowRagCloud = allowRagCloud,
                                    imageB64 = imageB64,
                                    system = if (viaCloud) dk.ternedal.modelrig.logic.KalivPersona.forCloud(sys) else sys,
                                    registerCall = hook,
                                    onPhase = onPhase,
                                    conversationImageJobs = pictureJobs,
                                    conversationId = convRef, record = recorded,
                                )
                            }
                            if (turn.sources.isNotEmpty()) onSources(turn.sources)
                            if (turn.context.isNotEmpty()) onContext(turn.context)
                            if (turn.mediaJobs.isNotEmpty()) onMediaJobs(turn.mediaJobs)
                            dk.ternedal.modelrig.ui.chat.MediaRefusalNotice.text(turn.mediaRefusals, turn.mediaJobs.size)?.let { notice ->
                                scope.launch { val cur = (if (shown()) messages.getOrNull(idx) else null) ?: return@launch; messages[idx] = cur.copy(mediaNotice = notice) }
                            }
                            turn.personName?.let { name ->
                                onPerson(if (turn.personRevision != null) "$name \u00b7 ${turn.personRevision}" else name)
                            }
                            if (turn.status == "confirmation_required") {
                                proposal = turn
                            } else {
                                // The answer and, under it, a refused later model call of the turn
                                // (#2585). Part of the words, so it is saved with them.
                                dk.ternedal.modelrig.logic.CloudAnswer.ofTool(turn, cModel)?.let(onCloud)
                                onDelta(dk.ternedal.modelrig.ui.chat.TurnNotices.answerText(turn).also { toolAnswer = turn.answer; toolFollowUp = dk.ternedal.modelrig.ui.chat.TurnNotices.followUp(turn) })
                            }
                        }
                        // RAG: single-shot retrieval over the current question, not the
                        // full conversation — that's how the worker's /rag/chat is built
                        // (one query in, sources + answer out). History still shows and
                        // persists locally; it isn't replayed as context to the model.
                        // U1-S3d: the rig records the document turn (O6), as a chat turn.
                        useRag -> dk.ternedal.modelrig.logic.RecordedRigTurn.rag(
                            target = rigTarget,
                            conversationRef = convRef, userMessageId = userMessageId, userText = t, model = rigModel,
                            binding = { db.bindingOf(cid) },
                            bind = { rigKey != null && db.bindRig(cid, rigKey) },
                            stop = turnStop,
                        ) { rigClient, recorded, _ ->
                            rigClient.ragChatStream(t, rigModel, srcFilter, system = sys, registerCall = hook, record = recorded,
                                onSources = onSources, onDelta = onDelta, onPhase = onPhase)
                        }
                        useCloud -> {
                            val key = store.cloudKey ?: throw UserFacingException("ingen cloud-nøgle")
                            CloudClient(key).chatStream(cModel, cloudHistory, registerCall = hook, imageB64 = imageB64, onDelta = fromCloud(false))
                        }
                        else -> {
                            // Rig chat, local-first with automatic cloud fallback:
                            // try the rig; if it fails BEFORE emitting anything and a
                            // cloud key is set, transparently answer via cloud instead
                            // (rig down / model not pulled / HTTP error). A mid-stream
                            // rig failure is surfaced, not retried.
                            // local-first: a rig failure does NOT auto-send to cloud
                            // unless the user opted in, never after the user pressed
                            // Stop, and an attached image is never sent via fallback --
                            // it stays on the device.
                            // U1-S3a: while the rig keeps conversations (O6), it records this
                            // turn itself (U1-S2); the phone names the conversation and the
                            // message. Null: the rig does not keep them now; nothing changes.
                            // U1-S3: the shared turn (RecordedRigTurn) -- binding, recording (O6),
                            // sticky Stop, the opt-in fallback -- the same for retry.
                            val cloudKey = store.cloudKey
                            didFallback = dk.ternedal.modelrig.logic.RecordedRigTurn.run(
                                target = rigTarget,
                                conversationRef = convRef, userMessageId = userMessageId, userText = t, model = rigModel,
                                binding = { db.bindingOf(cid) },
                                bind = { rigKey != null && db.bindRig(cid, rigKey) },
                                stop = turnStop,
                                optedIn = { store.autoCloudFallback },
                                chat = { rigClient, recorded, register, onEmit ->
                                    rigClient
                                        .chatStream(rigModel, history, registerCall = sent(register), imageB64 = imageB64,
                                            record = recorded, onDelta = { d -> onEmit(); onDelta(d) })
                                },
                                cloud = cloudKey?.let { key -> { register ->
                                    CloudClient(key).chatStream(cModel, cloudHistory, registerCall = sent(register), onDelta = fromCloud(true))
                                } },
                            )
                        }
                    }
                }.exceptionOrNull()
            }
            activeCall = null
            if (activeStop === turnStop) activeStop = null
            if (notRepeatable) dk.ternedal.modelrig.logic.ReopenRetry.withdraw(messages, shown(), userMessageId, { it.clientMessageId }) { it.copy(clientMessageId = null) }
            // U1-S3c: the rig answered 410 for this conversation: it is deleted there.
            // Marked only when the authority's own read confirms the 410 (P2.1 on #2629, rev. 2).
            if (err is dk.ternedal.modelrig.net.ConversationGoneException && err.fromRig && rigKey != null && convRef != null) {
                val marked = withContext(Dispatchers.IO) {
                    dk.ternedal.modelrig.net.ConversationClient(rigBase, rigToken).confirmGone(convRef) && db.markRigDeleted(cid, rigKey)
                }
                if (marked && convId == cid) rigDeleted = true
            }
            // A parked write proposal: surface the card. Nothing has executed. The card carries no
            // media references: what the turn queued before it is saved with this turn, below.
            // The card is shown only where the turn still is; after a switch it is not put on
            // another conversation's screen (nothing has executed; the card expires).
            proposal?.let {
                if (shown()) {
                    pendingTool = it.copy(mediaJobs = emptyList())
                    pendingToolOwner = dk.ternedal.modelrig.logic.CardOwner(cid, navAtSend, rigBase, rigToken, record = toolRecord)
                }
            }
            // The reply saved is the turn's own (TurnOwner), never read back from the list on
            // screen, which a switch replaces.
            val raw = owner.text()
            val ending = dk.ternedal.modelrig.logic.InterruptedReply.ending(raw, failure = err != null, clean = ::stripEmojis)
            val cancelled = ending.interrupted
            val finalText = ending.text
            if (shown()) {
                messages.getOrNull(idx)?.let { cur ->
                    messages[idx] = when {
                        err == null -> cur.copy(streaming = false, text = finalText)
                        ending.failed -> cur.copy(streaming = false, error = true, text = dk.ternedal.modelrig.logic.InterruptedReply.failedText(turnStop.stopped, err!!) { friendlyError(it) })
                        else -> cur.copy(streaming = false, text = finalText, note = dk.ternedal.modelrig.logic.InterruptedReply.NOTE)
                    }
                }
            }
            // A pending tool proposal produces no answer yet: the card is on
            // screen and nothing has run. Persisting an empty assistant turn
            // would leave a blank bubble in the history forever.
            // ...but a turn that queued a picture or a clip is kept even without words: its
            // bubble is on screen, and the row is what makes the job this conversation's.
            // A parked turn's references come from the proposal itself.
            val jobs = proposal?.mediaJobs ?: owner.mediaJobs
            // U1-S3f rev. 1 (P2.1, P2.2): the reply id only for the final answer; a parked turn's
            // media and this device's refusal line are local notes.
            val plan = dk.ternedal.modelrig.logic.RecordedToolSave.plan(
                finalText, parked = proposal != null, recorded = toolRecord != null, complete = err == null,
                answer = toolAnswer, followUp = toolFollowUp,
                replyId = dk.ternedal.modelrig.net.ConversationClient.replyMessageId(userMessageId), clean = ::stripEmojis,
            )
            val saved = (err == null || cancelled) &&
                dk.ternedal.modelrig.ui.chat.MediaTurnJobs.worthSaving(plan.replyText, jobs)
            dk.ternedal.modelrig.logic.LocalSave.finishTurn(
                // P2.1: a stopped/partial reply is provisional: the rig's complete reply under
                // the same id replaces it on the next sync. Rev. 2 (P2.2a): reply and note in one
                // transaction.
                save = if (!saved && plan.note == null) null else ({
                    db.addReplyAndNote(cid, if (saved) plan.replyText else null, jobs, plan.replyId, err != null, plan.note, turnCloud)
                }),
                shown = { notSaved ->
                    if (proposal != null && shown()) {
                        // Nothing to show yet -- unless the turn queued media: then its bubble stays.
                        messages.getOrNull(idx)?.let {
                            if (saved && jobs.isNotEmpty()) messages[idx] = it.copy(mediaJobs = jobs)
                            else messages.removeAt(idx)
                        }
                    }
                    // As the desktop: an answer this phone could not store says so under it.
                    if (notSaved != null && shown()) messages.getOrNull(idx)?.let { messages[idx] = it.copy(note = dk.ternedal.modelrig.logic.LocalSave.note(it.note, notSaved)) }
                },
                record = {
                    // O5: a turn the cloud answered did not pass the rig; write it there now, to the
                    // rig only. In the background: the answer is already on screen, saved here or not.
                    if (err == null && !useTools && !useRag && (useCloud || didFallback)) {
                        val reply = finalText
                        scope.launch(Dispatchers.IO) {
                            dk.ternedal.modelrig.logic.ConversationRecording.recordCloudTurn(
                                dk.ternedal.modelrig.net.ConversationClient(rigBase, rigToken),
                                convRef, userMessageId, t, reply, title = t, source = "cloud", model = cModel,
                                boundToThisRig = { rigKey != null && db.bindRig(cid, rigKey) },
                                stillWritable = { !db.isRigDeleted(cid) },
                                onReplyStored = {
                                    turnCloud?.let { db.cloudReplyIsOnRig(cid, dk.ternedal.modelrig.net.ConversationClient.replyMessageId(userMessageId), reply, it) }
                                },
                                onGone = {
                                    if (rigKey != null && db.markRigDeleted(cid, rigKey)) {
                                        scope.launch(Dispatchers.Main) { if (convId == cid) rigDeleted = true }
                                    }
                                },
                            )
                        }
                    }
                },
                release = { busy = false },
            )
        }
    }

    // Retries the user message that precedes an errored assistant bubble at
    // index [i]. Re-runs generation in place — no duplicate user message, no
    // duplicate DB row. Uses the CURRENT mode/model/RAG settings, which is
    // usually what you want (you just hit retry right after the failure).
    val retry: (Int) -> Unit = retry@{ i ->
        if (busy || rigDeleted || opening.closed) return@retry
        if (!dk.ternedal.modelrig.logic.ToolConfirmationPolicy.newTurnEnabled(pendingTool != null)) return@retry
        val errMsg = messages.getOrNull(i) ?: return@retry
        if (!errMsg.error) return@retry
        val userMsg = messages.getOrNull(i - 1) ?: return@retry
        if (userMsg.role != "user") return@retry
        val t = userMsg.text
        // U1-S3a: the same message again for the rig, so it is not recorded twice.
        // Rev. 2 (P2.2 on #2650): only a saved id is sent again, never a fresh one.
        val userMessageId = dk.ternedal.modelrig.logic.ReopenRetry.retryId(userMsg.clientMessageId) ?: return@retry
        // ONE router for send + retry (audit P1-1 -> 1.58.38): the retry can
        // no longer diverge from the original turn's route -- the decision
        // lives in TurnRouter and is table-tested on the JVM. Only the image
        // is gone (consumed by the original turn).
        val turnPlan = TurnRouter.plan(TurnInput(mode, toolsMode, ragMode, store.cloudKey != null, allowRagCloud))
        val useCloud = turnPlan.useCloud
        val useRag = turnPlan.useRag
        val useTools = turnPlan.useTools
        val toolsWithRag = turnPlan.toolsWithRag
        val sys = (if (useCloud) store.cloudSystem else store.rigSystem).trim()
        // P2.3: a retry sends what came before ITS question, ending with it -- never a later
        // turn's -- so the question, the body's last user message and the client id agree.
        val convo = dk.ternedal.modelrig.logic.TurnHistory.forRetry(messages, i) { it.error }.map { it.role to it.text }
        val history = trimHistory(sys, convo)
        // What the cloud is sent, also when it only steps in for the rig: the rig's instructions stay with the rig.
        val cloudHistory = trimHistory(store.cloudSystem.trim(), convo)
        if (history.lastOrNull() != ("user" to t)) return@retry
        val pictureJobs = dk.ternedal.modelrig.ui.chat.MediaTurnJobs.pictures(
            messages.filterIndexed { idx2, _ -> idx2 != i }.map { it.mediaJobs },
        )
        val rigModel = currentModel
        val cModel = cloudModel
        val srcFilter = ragSourceFilter
        val cidNow = convId
        val navAtRetry = voiceNavigationRevision // U1-S3c (P2.4 on #2629, rev. 2)
        // U1-S3c (P2.4 on #2629): the rig is fixed with the conversation, before anything suspends.
        val rigTarget = dk.ternedal.modelrig.logic.RecordedRigTurn.Target(store.baseUrl ?: "", store.token)
        messages[i] = Msg("assistant", "", streaming = true, status = TurnStatus.PREPARING)
        busy = true
        val turnStop = dk.ternedal.modelrig.logic.RecordedRigTurn.Stop()
        activeStop = turnStop
        var proposal: dk.ternedal.modelrig.net.ToolTurn? = null
        // U1-S3f: the record a recorded tool turn ran with; its card is confirmed with it.
        var toolRecord: dk.ternedal.modelrig.net.RecordedTurn? = null
        // U1-S3f rev. 1: the rig's answer and this device's line under it, kept apart when saved.
        var toolAnswer: String? = null
        var toolFollowUp: String? = null
        var retryFellBack = false
        scope.launch {
            dk.ternedal.modelrig.logic.LocalSave.cards.settled() // as a send (P2.2 on #2689)
            // #2475: same rig-facing conversation id as the original send.
            val convRef = cidNow?.let { id -> withContext(Dispatchers.IO) { db.conversationRef(id) } }
            val owner = dk.ternedal.modelrig.logic.TurnOwner(navAtRetry, cidNow)
            fun shown() = owner.owns(voiceNavigationRevision, convId)
            val onDelta: (String) -> Unit = { delta ->
                owner.append(delta)
                scope.launch { val cur = (if (shown()) messages.getOrNull(i) else null) ?: return@launch; messages[i] = cur.copy(text = cur.text + delta) }
            }
            val onContext: (List<dk.ternedal.modelrig.net.UsedChunk>) -> Unit = { cs ->
                scope.launch {
                    val cur = (if (shown()) messages.getOrNull(i) else null) ?: return@launch
                    messages[i] = cur.copy(context = cs)
                }
            }
            val onSources: (List<String>) -> Unit = { srcs ->
                scope.launch { val cur = (if (shown()) messages.getOrNull(i) else null) ?: return@launch; messages[i] = cur.copy(sources = srcs) }
            }
            val onPersonRetry: (String) -> Unit = { label ->
                scope.launch { val cur = (if (shown()) messages.getOrNull(i) else null) ?: return@launch; messages[i] = cur.copy(personLabel = label) }
            }
            val onMediaJobsRetry: (List<dk.ternedal.modelrig.net.MediaJobRef>) -> Unit = { ids ->
                owner.mediaJobs = ids
                scope.launch { val cur = (if (shown()) messages.getOrNull(i) else null) ?: return@launch; messages[i] = cur.copy(mediaJobs = ids) }
            }
            // U5-V3: "Gør klar" until a request for the answer is really sent, then the plan's status
            // and the rig's own phases. Every answering request goes through [hook] or [sent].
            val sending = dk.ternedal.modelrig.logic.AnswerSending(
                turnPlan, turnStop,
                isCurrent = { activeStop === turnStop && shown() },
                post = { block -> scope.launch { block() } },
                update = { next -> messages.getOrNull(i)?.let { if (it.streaming) messages[i] = it.copy(status = next(it.status)) } },
            )
            // U5-V5: the bubble says which cloud model wrote it.
            var turnCloud: dk.ternedal.modelrig.logic.CloudAnswer? = null // saved with the reply, whatever is on screen
            val onCloud: (dk.ternedal.modelrig.logic.CloudAnswer) -> Unit = { by ->
                turnCloud = by
                scope.launch { val cur = (if (shown()) messages.getOrNull(i) else null) ?: return@launch; messages[i] = cur.copy(cloud = by) }
            }
            val fromCloud = { fallback: Boolean -> dk.ternedal.modelrig.logic.CloudWords(fallback, onCloud, onDelta) }
            val onPhase = sending::phase
            val sent = sending::sent
            val hook = sending.sent { activeCall = it; turnStop.register(it) }
            // U1-S3 (P2.5): one rig for the whole turn -- its probe, create, chat and the
            // background write -- however the settings change meanwhile.
            val rigBase = rigTarget.base
            val rigToken = rigTarget.token
            val rigKey = rigTarget.key
            val err = withContext(Dispatchers.IO) {
                runCatching {
                    // U1-S3c (P1.1 on #2629): read-only is checked against the database before anything
                    // is sent, to the rig or the cloud, whatever the screen shows.
                    dk.ternedal.modelrig.logic.RigReadOnly.check(db::isRigDeleted, cidNow)
                    when {
                        useTools -> {
                            val viaCloud = useCloud // as sent: a later switch cannot redirect the turn
                            val prior = history.dropLast(1).filter { it.first != "system" }
                            val turn = dk.ternedal.modelrig.logic.RecordedRigTurn.tools( // U1-S3f: recorded once (same id)
                                rigTarget, conversationRef = convRef, userMessageId = userMessageId, userText = t,
                                model = if (viaCloud) cModel else rigModel, binding = { db.bindingOf(cidNow) },
                                bind = { cidNow != null && rigKey != null && db.bindRig(cidNow, rigKey) }, stop = turnStop, viaCloud = viaCloud,
                                unreachable = { dk.ternedal.modelrig.net.ModelRigException("Riggen kan ikke nås, og Tools er slået til — tool-kørsel går gennem riggens sikkerhedsgate. Prøv igen når riggen kan nås (Tailscale/hjemmenetværk), eller slå Tools fra for at chatte direkte med cloud uden tools.") },
                                retry = true, mayRepeat = { db.mayRepeat(cidNow, userMessageId) },
                            ) { rigClient, recorded -> toolRecord = recorded; rigClient
                                .toolsChatStream(
                                    t,
                                    model = if (viaCloud) cModel else rigModel,
                                    cloudBaseUrl = if (viaCloud) "https://ollama.com" else null,
                                    cloudKey = if (viaCloud) store.cloudKey else null,
                                    history = prior,
                                    rag = toolsWithRag,
                                    ragSource = if (toolsWithRag) srcFilter else null,
                                    allowRagCloud = allowRagCloud,
                                    imageB64 = null,
                                    system = if (viaCloud) dk.ternedal.modelrig.logic.KalivPersona.forCloud(sys) else sys,
                                    registerCall = hook,
                                    onPhase = onPhase,
                                    conversationImageJobs = pictureJobs,
                                    conversationId = convRef, record = recorded,
                                )
                            }
                            if (turn.sources.isNotEmpty()) onSources(turn.sources)
                            if (turn.context.isNotEmpty()) onContext(turn.context)
                            if (turn.mediaJobs.isNotEmpty()) onMediaJobsRetry(turn.mediaJobs)
                            dk.ternedal.modelrig.ui.chat.MediaRefusalNotice.text(turn.mediaRefusals, turn.mediaJobs.size)?.let { notice ->
                                scope.launch { val cur = (if (shown()) messages.getOrNull(i) else null) ?: return@launch; messages[i] = cur.copy(mediaNotice = notice) }
                            }
                            turn.personName?.let { name ->
                                onPersonRetry(if (turn.personRevision != null) "$name \u00b7 ${turn.personRevision}" else name)
                            }
                            if (turn.status == "confirmation_required") {
                                proposal = turn
                            } else {
                                // The answer and, under it, a refused later model call of the turn
                                // (#2585). Part of the words, so it is saved with them.
                                dk.ternedal.modelrig.logic.CloudAnswer.ofTool(turn, cModel)?.let(onCloud)
                                onDelta(dk.ternedal.modelrig.ui.chat.TurnNotices.answerText(turn).also { toolAnswer = turn.answer; toolFollowUp = dk.ternedal.modelrig.ui.chat.TurnNotices.followUp(turn) })
                            }
                        }
                        // U1-S3d: the same message again for the rig (the saved id), recorded.
                        useRag -> dk.ternedal.modelrig.logic.RecordedRigTurn.rag(
                            target = rigTarget,
                            conversationRef = convRef, userMessageId = userMessageId, userText = t, model = rigModel,
                            binding = { db.bindingOf(cidNow) },
                            bind = { cidNow != null && rigKey != null && db.bindRig(cidNow, rigKey) },
                            stop = turnStop,
                        ) { rigClient, recorded, _ ->
                            rigClient.ragChatStream(t, rigModel, srcFilter, system = sys, registerCall = hook, record = recorded,
                                onSources = onSources, onDelta = onDelta, onPhase = onPhase)
                        }
                        useCloud -> {
                            val key = store.cloudKey ?: throw UserFacingException("ingen cloud-nøgle")
                            CloudClient(key).chatStream(cModel, cloudHistory, registerCall = hook, onDelta = fromCloud(false))
                        }
                        else -> {
                            // Same local-first cloud fallback as the main send
                            // path: retrying a rig message while the rig is down
                            // should still fall back to cloud (before any
                            // output), not just fail. A mid-stream failure is
                            // surfaced, not retried.
                            // Never after Stop: CloudFallbackPolicy.
                            // U1-S3a: while the rig keeps conversations (O6), it records this
                            // turn itself (U1-S2); the phone names the conversation and the
                            // message. Null: the rig does not keep them now; nothing changes.
                            val cloudKey = store.cloudKey
                            retryFellBack = dk.ternedal.modelrig.logic.RecordedRigTurn.run(
                                target = rigTarget,
                                conversationRef = convRef, userMessageId = userMessageId, userText = t, model = rigModel,
                                binding = { db.bindingOf(cidNow) },
                                bind = { cidNow != null && rigKey != null && db.bindRig(cidNow, rigKey) },
                                stop = turnStop,
                                optedIn = { store.autoCloudFallback },
                                chat = { rigClient, recorded, register, onEmit ->
                                    rigClient
                                        .chatStream(rigModel, history, registerCall = sent(register),
                                            record = recorded, onDelta = { d -> onEmit(); onDelta(d) })
                                },
                                cloud = cloudKey?.let { key -> { register ->
                                    CloudClient(key).chatStream(cModel, cloudHistory, registerCall = sent(register), onDelta = fromCloud(true))
                                } },
                            )
                        }
                    }
                }.exceptionOrNull()
            }
            activeCall = null
            if (activeStop === turnStop) activeStop = null
            if (err is dk.ternedal.modelrig.net.ConversationGoneException && err.fromRig && rigKey != null && cidNow != null && convRef != null) {
                val marked = withContext(Dispatchers.IO) {
                    dk.ternedal.modelrig.net.ConversationClient(rigBase, rigToken).confirmGone(convRef) && db.markRigDeleted(cidNow, rigKey)
                }
                if (marked && convId == cidNow) rigDeleted = true
            }
            // Same as the main path: a parked write proposal surfaces the card, without references.
            proposal?.let {
                if (shown()) {
                    pendingTool = it.copy(mediaJobs = emptyList())
                    pendingToolOwner = dk.ternedal.modelrig.logic.CardOwner(cidNow, navAtRetry, rigBase, rigToken, record = toolRecord)
                }
            }
            // The reply saved is the turn's own (TurnOwner), not read back from the list.
            val raw = owner.text()
            val ending = dk.ternedal.modelrig.logic.InterruptedReply.ending(raw, failure = err != null, clean = ::stripEmojis)
            val cancelled = ending.interrupted
            val finalText = ending.text
            if (shown()) {
                messages.getOrNull(i)?.let { cur ->
                    messages[i] = when {
                        err == null -> cur.copy(streaming = false, text = finalText)
                        ending.failed -> cur.copy(streaming = false, error = true, text = dk.ternedal.modelrig.logic.InterruptedReply.failedText(turnStop.stopped, err!!) { friendlyError(it) })
                        else -> cur.copy(streaming = false, text = finalText, note = dk.ternedal.modelrig.logic.InterruptedReply.NOTE)
                    }
                }
            }
            // Mirror the main path: a parked proposal has no answer yet --
            // never persist a blank assistant turn.
            val jobs = proposal?.mediaJobs ?: owner.mediaJobs
            // U1-S3f rev. 1 (P2.1, P2.2): as the send path.
            val plan = dk.ternedal.modelrig.logic.RecordedToolSave.plan(
                finalText, parked = proposal != null, recorded = toolRecord != null, complete = err == null,
                answer = toolAnswer, followUp = toolFollowUp,
                replyId = dk.ternedal.modelrig.net.ConversationClient.replyMessageId(userMessageId), clean = ::stripEmojis,
            )
            val savedReply = (err == null || cancelled) &&
                dk.ternedal.modelrig.ui.chat.MediaTurnJobs.worthSaving(plan.replyText, jobs)
            if (cidNow != null && savedReply && proposal != null && shown()) {
                messages.getOrNull(i)?.let { messages[i] = it.copy(mediaJobs = jobs) }
            }
            dk.ternedal.modelrig.logic.LocalSave.finishTurn(
                // Rev. 2 (P2.2a): reply and note in one transaction, as the send path.
                save = if (cidNow == null || (!savedReply && plan.note == null)) null else ({
                    db.addReplyAndNote(cidNow, if (savedReply) plan.replyText else null, jobs, plan.replyId, err != null, plan.note, turnCloud)
                }),
                shown = { notSaved ->
                    if (notSaved != null && shown()) messages.getOrNull(i)?.let { messages[i] = it.copy(note = dk.ternedal.modelrig.logic.LocalSave.note(it.note, notSaved)) }
                },
                record = {
                    // O5: a turn the cloud answered did not pass the rig; write it there now, to the
                    // rig only. In the background: the answer is already on screen, saved here or not.
                    if (err == null && !useTools && !useRag && (useCloud || retryFellBack)) {
                        val reply = finalText
                        scope.launch(Dispatchers.IO) {
                            dk.ternedal.modelrig.logic.ConversationRecording.recordCloudTurn(
                                dk.ternedal.modelrig.net.ConversationClient(rigBase, rigToken),
                                convRef, userMessageId, t, reply, title = t, source = "cloud", model = cModel,
                                boundToThisRig = { cidNow != null && rigKey != null && db.bindRig(cidNow, rigKey) },
                                stillWritable = { !db.isRigDeleted(cidNow) },
                                onReplyStored = {
                                    if (cidNow != null) turnCloud?.let { db.cloudReplyIsOnRig(cidNow, dk.ternedal.modelrig.net.ConversationClient.replyMessageId(userMessageId), reply, it) }
                                },
                                onGone = {
                                    if (cidNow != null && rigKey != null && db.markRigDeleted(cidNow, rigKey)) {
                                        scope.launch(Dispatchers.Main) { if (convId == cidNow) rigDeleted = true }
                                    }
                                },
                            )
                        }
                    }
                },
                release = { busy = false },
            )
        }
    }

    Column(Modifier.fillMaxSize()) {
        // top bar
        Surface(color = KalivTheme.colors.background) {
            Column {
            // Redesignets topbar (DDR-001 fase 2). Tom samtale = brand-baren;
            // aaben samtale = titel-baren m. tilbage-pil (skaerm 2). Overflow-
            // menuen deles og ankres ved prik-knappen i begge varianter.
            val chatOverflowMenu: @Composable () -> Unit = {
                DropdownMenu(expanded = overflow, onDismissRequest = { overflow = false }) {
                        DropdownMenuItem(text = { Text("Ny samtale") }, onClick = {
                            // A running voice turn stays with the old conversation:
                            // stop it, and bump the revision even when convId is
                            // already null (the switch effect does not run then).
                            overflow = false; voiceNavigationRevision++; stopVoiceTurn()
                            opening.none(); rigDeleted = false
                            messages.clear(); convId = null; onConvChanged(null)
                        })
                        DropdownMenuItem(text = { Text("Samtaler") }, onClick = { overflow = false; onOpenConversations() })
                        DropdownMenuItem(text = { Text("Modeller") }, onClick = { overflow = false; onOpenModels() })
                        DropdownMenuItem(text = { Text("Rig-status") }, onClick = { overflow = false; onOpenRigStatus() })
                        DropdownMenuItem(text = { Text("Enheder") }, onClick = { overflow = false; onOpenDevices() })
                        DropdownMenuItem(text = { Text("Viden") }, onClick = { overflow = false; onOpenKnowledge() })
                        DropdownMenuItem(text = { Text("Planer") }, onClick = { overflow = false; onOpenSchedules() })
                        // On the rig whichever source answers; the screen says it if the rig has it off.
                        if (store.hasRig) {
                            DropdownMenuItem(
                                text = { Text(dk.ternedal.modelrig.logic.PersonalMemoryText.TITLE) },
                                onClick = { overflow = false; onOpenMemories() },
                            )
                        }
                        if (mode == "rig" && store.hasRig) {
                            // Operatør-skærmen for Agent 3-opgaver fandtes kun bag
                            // kaliv://tasks -- ingen vej ind fra UI'et. Den er
                            // read-only og serverstyret, så et menupunkt er
                            // ufarligt; ligesom Planer giver den kun mening med
                            // en parret rig.
                            DropdownMenuItem(text = { Text("Opgaver") }, onClick = {
                                overflow = false
                                val i = Intent(context, dk.ternedal.modelrig.MainActivity::class.java)
                                i.putExtra(dk.ternedal.modelrig.MainActivity.EXTRA_AGENT3_TASK, true)
                                context.startActivity(i)
                            })
                            // Hvem Kaliv er (#752): vælg person; aktivering af
                            // revisioner er en operatørhandling på riggen.
                            DropdownMenuItem(text = { Text("Personer") }, onClick = {
                                overflow = false
                                val i = Intent(context, dk.ternedal.modelrig.MainActivity::class.java)
                                i.putExtra(dk.ternedal.modelrig.MainActivity.EXTRA_PERSONS, true)
                                context.startActivity(i)
                            })
                            // Billeder og video (#2275 C6 G1): generer-skærmen, derfra galleriet.
                            // Den siger selv "ikke tilgængelig", hvis riggen ikke har det slået til.
                            DropdownMenuItem(text = { Text(MediaEntry.LABEL) }, onClick = {
                                overflow = false
                                context.startActivity(MediaEntry.intent(context))
                            })
                            // Kroppen (slice D): Kaliv Body er en separat Unity-app.
                            // Kaliv giver den riggen og sit token som intent-extras,
                            // saa den ikke skal parres igen -- kun til DEN pakke.
                            DropdownMenuItem(text = { Text("Krop") }, onClick = {
                                overflow = false
                                val launch = dk.ternedal.modelrig.KalivBodyBridge.launchIntent(
                                    context, store.baseUrl.orEmpty(), store.token.orEmpty(),
                                )
                                if (launch != null) context.startActivity(launch)
                                else android.widget.Toast.makeText(
                                    context,
                                    "Kaliv Body er ikke installeret (${dk.ternedal.modelrig.KalivBodyBridge.PACKAGE}).",
                                    android.widget.Toast.LENGTH_LONG,
                                ).show()
                            })
                        }
                        if (mode == "rig" && store.cloudKey != null) {
                            DropdownMenuItem(
                                text = {
                                    Text(
                                        (if (voiceUsesCloud) "\u2601 " else "\u25c7 ") + "Stemme svarer via cloud",
                                        color = if (voiceUsesCloud) KalivTheme.colors.signal else KalivTheme.colors.textMuted,
                                        fontSize = 13.sp,
                                    )
                                },
                                onClick = {
                                    voiceUsesCloud = !voiceUsesCloud
                                    store.voiceUsesCloud = voiceUsesCloud
                                },
                            )
                        }
                        if (ragMode) {
                            DropdownMenuItem(
                                text = {
                                    Text(
                                        ragSourceFilter?.let { "\u2315 Kilde: $it" } ?: "\u2315 Kilder: alle",
                                        color = KalivTheme.colors.textMuted, fontSize = 13.sp,
                                    )
                                },
                                onClick = { overflow = false; ragSourceMenu = true },
                            )
                        }
                        DropdownMenuItem(
                            text = { Text("\u2699 Tool-styring", color = KalivTheme.colors.textMuted, fontSize = 13.sp) },
                            onClick = {
                                overflow = false
                                registryError = null
                                showToolCtl = true
                                loadRegistry()
                            },
                        )
                        DropdownMenuItem(
                            text = { Text("\ud83d\udcdc Handlingslog", color = KalivTheme.colors.textMuted, fontSize = 13.sp) },
                            onClick = { overflow = false; onOpenAudit() },
                        )
                        if (bargeInEnabled) {
                            DropdownMenuItem(
                                text = {
                                    Text(
                                        "Barge-in f\u00f8lsomhed: $bargeInThreshold" +
                                            if (peakRms > 0) "  (sidste top ${peakRms.toInt()})" else "",
                                        color = KalivTheme.colors.textMuted,
                                        fontSize = 13.sp,
                                    )
                                },
                                onClick = {
                                    val steps = listOf(500, 800, 1200, 1500, 2000, 3000, 4500)
                                    val next = steps.firstOrNull { it > bargeInThreshold } ?: steps.first()
                                    bargeInThreshold = next
                                    store.bargeInThreshold = next
                                },
                            )
                        }
                        DropdownMenuItem(text = { Text("S\u00f8g efter opdatering") }, onClick = { overflow = false; checkForUpdate(manual = true) })
                        DropdownMenuItem(text = { Text("Kapaciteter") }, onClick = { overflow = false; showCapSheet = true })
                        DropdownMenuItem(text = { Text("Indstillinger") }, onClick = { overflow = false; onOpenSettings() })
                        HorizontalDivider(color = KalivTheme.colors.hairline)
                        // Light / dark. A manual choice (TokenStore.darkMode), so it
                        // stays put when Android auto-switches at sunset. Lives in the
                        // overflow menu next to Settings -- reachable in every mode,
                        // unlike the model-picker dropdown it was wrongly placed in.
                        DropdownMenuItem(
                            text = {
                                Text(if (darkMode) "☀  Lyst tema" else "☾  Mørkt tema")
                            },
                            onClick = { overflow = false; onToggleDark(!darkMode) },
                        )
                        // 2a trin 1: the consents become REAL -- persisted in
                        // TokenStore, toggleable here next to the theme toggle
                        // (the app's only other toggle). Before this,
                        // allowRagCloud was a dead remember{false}: the D4
                        // consent literally could not be given by a user.
                        DropdownMenuItem(
                            text = {
                                Text(if (allowRagCloud) "✓  Dokumentviden → cloud: TIL" else "Dokumentviden → cloud: FRA")
                            },
                            onClick = {
                                overflow = false
                                allowRagCloud = !allowRagCloud
                                store.allowRagCloud = allowRagCloud
                            },
                        )
                        DropdownMenuItem(
                            text = {
                                Text(if (autoFallback) "✓  Auto cloud-fallback: TIL" else "Auto cloud-fallback: FRA")
                            },
                            onClick = {
                                overflow = false
                                autoFallback = !autoFallback
                                store.autoCloudFallback = autoFallback
                            },
                        )
                    }
            }
            if (messages.isEmpty()) {
                ChatTopBar(
                    dark = darkMode,
                    onToggleDark = { onToggleDark(!darkMode) },
                    onOverflow = { overflow = true },
                    modifier = Modifier.windowInsetsPadding(WindowInsets.statusBars),
                    overflowContent = chatOverflowMenu,
                )
            } else {
                val convTitle = remember(convId, messages.size) {
                    convId?.let { id -> db.listConversations().firstOrNull { it.id == id }?.title }
                        ?: messages.firstOrNull { it.role == "user" }?.text?.take(28)
                        ?: "Samtale"
                }
                ChatConversationTopBar(
                    title = convTitle,
                    onBack = { onOpenConversations() },
                    onOverflow = { overflow = true },
                    modifier = Modifier.windowInsetsPadding(WindowInsets.statusBars),
                    overflowContent = chatOverflowMenu,
                )
            }
            // Kontekst-chips: model (+menuen som er appens capability-hub),
            // RAG- og Tools-tilstand. Kilde-badge/Skift-knappen er afloest af
            // routing-strippen nedenfor + Skift-punktet i overflow-menuen.
            ChipRow(
                background = KalivTheme.colors.background,
                modifier = Modifier.fillMaxWidth().padding(start = 20.dp, bottom = 10.dp),
            ) {
                if (mode == "cloud") {
                    ChatContextChip(
                        text = cloudModel,
                        emphasized = true,
                        leadingIcon = painterResource(R.drawable.ic_kaliv_model),
                        leadingTint = KalivTheme.colors.accent,
                        trailingIcon = painterResource(R.drawable.ic_kaliv_chevron_down),
                        onClick = { showSourceSheet = true },
                    )
                } else {
                    Box {
                        ChatContextChip(
                            text = currentModel,
                            emphasized = true,
                            leadingIcon = painterResource(R.drawable.ic_kaliv_model),
                            leadingTint = KalivTheme.colors.accent,
                            trailingIcon = painterResource(R.drawable.ic_kaliv_chevron_down),
                            onClick = { showSourceSheet = true },
                        )
                        // Auto-load the installed rig models the first time the menu
                        // opens (and whenever it reopens empty), so there's an actual
                        // list to pick from -- previously the list only appeared after
                        // tapping "Genindlæs modeller", so rig mode looked like it had
                        // no model switcher at all.
                        LaunchedEffect(showSourceSheet) {
                            if (showSourceSheet && store.baseUrl != null) {
                                val res = withContext(Dispatchers.IO) {
                                    runCatching { ModelRigClient(store.baseUrl ?: "", store.token).listModels() }
                                }
                                if (models.isEmpty()) {
                                    res.onSuccess { models = it }
                                        .onFailure { modelError = "Kan ikke hente modeller: rig'en svarer ikke" }
                                }
                                val run = withContext(Dispatchers.IO) {
                                    runCatching { ModelRigClient(store.baseUrl ?: "", store.token).listRunningModels() }
                                }
                                run.onSuccess { rm -> runningModels = rm.map { it.name }.toSet() }
                            }
                        }
                        // Model-/kildevalg bor nu i Kilde & model-sheetet (skaerm 3);
                        // resten af den gamle menu er flyttet til \u22ee-menuen.
                    }
                }
                // RAG moved into the model menu (above). The source menu still
                // needs an anchor in the tree; hang it off a zero-size Box here so
                // "Kilder" in the model menu can open it.
                Box {
                    DropdownMenu(expanded = ragSourceMenu, onDismissRequest = { ragSourceMenu = false }) {
                        DropdownMenuItem(text = { Text("Alle kilder") }, onClick = { ragSourceFilter = null; ragSourceMenu = false })
                        if (ragSources.isNotEmpty()) HorizontalDivider()
                        ragSources.forEach { src ->
                            DropdownMenuItem(text = { Text(src) }, onClick = { ragSourceFilter = src; ragSourceMenu = false })
                        }
                        if (ragSources.isEmpty()) {
                            HorizontalDivider()
                            DropdownMenuItem(text = { Text("Ingen kilder ingesteret endnu", color = KalivTheme.colors.textMuted) }, onClick = { ragSourceMenu = false })
                        }
                        HorizontalDivider()
                        DropdownMenuItem(
                            text = { Text(if (ingesting) "Ingesterer…" else "+ Tilføj dokument…", color = if (ingesting) KalivTheme.colors.textMuted else KalivTheme.colors.signal) },
                            enabled = !ingesting,
                            onClick = { ragSourceMenu = false; pickDocument.launch(arrayOf("text/plain", "text/markdown", "text/html", "application/pdf", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/vnd.openxmlformats-officedocument.presentationml.presentation", "application/octet-stream")) },
                        )
                    }
                }
                if (mode == "rig") {
                    ChatContextChip(
                        text = if (ragMode) "RAG \u00b7 Til" else "RAG",
                        active = ragMode,
                        leadingIcon = painterResource(R.drawable.ic_kaliv_search),
                        onClick = {
                            val on = !ragMode
                            ragMode = on
                            if (on) scope.launch {
                                val res = withContext(Dispatchers.IO) {
                                    runCatching { ModelRigClient(store.baseUrl ?: "", store.token).listRagSources() }
                                }
                                res.onSuccess { ragSources = it }
                            }
                        },
                    )
                }
                ChatContextChip(
                    text = "Tools",
                    active = toolsMode,
                    leadingIcon = painterResource(R.drawable.ic_kaliv_tools),
                    onClick = {
                        toolsMode = !toolsMode
                        store.toolsMode = toolsMode
                        if (!toolsMode) pendingTool = null
                    },
                )
            }
            if (showSourceSheet) {
                val host = store.baseUrl?.removePrefix("https://")?.removePrefix("http://")?.trimEnd('/')
                SourceModelSheet(
                    rigSelected = mode == "rig",
                    rigStatus = when {
                        host == null -> "Ikke parret"
                        rigOnline == true -> "Forbundet \u00b7 $host"
                        rigOnline == false -> "Svarer ikke \u00b7 $host"
                        else -> "Parret \u00b7 $host"
                    },
                    rigConnected = rigOnline ?: store.hasRig,
                    cloudAvailable = hasCloud,
                    cloudStatus = if (hasCloud) "$cloudModel \u00b7 forlader enheden" else "Ingen n\u00f8gle",
                    models = models.map {
                        ModelRowUi(
                            name = it,
                            selected = it == currentModel,
                            loaded = it in runningModels,
                            paramsLabel = paramsLabelFor(it),
                        )
                    },
                    onSelectRig = { mode = "rig"; store.chatMode = "rig" },
                    onSelectCloud = {
                        if (mode == "cloud") {
                            showSourceSheet = false
                            onOpenCloudPicker()
                        } else {
                            mode = "cloud"; store.chatMode = "cloud"; ragMode = false
                        }
                    },
                    onSelectModel = { currentModel = it; store.model = it },
                    onReload = {
                        scope.launch {
                            modelError = null
                            val res = withContext(Dispatchers.IO) {
                                runCatching { ModelRigClient(store.baseUrl ?: "", store.token).listModels() }
                            }
                            res.onSuccess {
                                models = it
                                if (it.isEmpty()) modelError = "Rig'en svarede, men har ingen modeller"
                            }.onFailure { modelError = "Kan ikke hente modeller: rig'en svarer ikke" }
                            val run = withContext(Dispatchers.IO) {
                                runCatching { ModelRigClient(store.baseUrl ?: "", store.token).listRunningModels() }
                            }
                            run.onSuccess { rm -> runningModels = rm.map { it.name }.toSet() }
                        }
                    },
                    onDismiss = { showSourceSheet = false },
                )
            }
            if (showCapSheet) {
                CapabilitiesSheet(
                    onRunAsAgent = if (mode == "rig" && store.hasRig && input.isNotBlank()) ({
                        agentPlanFor = input
                        showCapSheet = false
                    }) else null,
                    ragOn = ragMode,
                    ragSubtitle = if (ragMode && ragSources.isNotEmpty())
                        "${ragSources.size} dokument" + (if (ragSources.size == 1) "" else "er") + " \u00b7 svarer med kilder"
                    else "Svarer med kilder fra dine dokumenter",
                    ragSourceLabel = ragSourceFilter?.let { "Kilder: $it" } ?: "Kilder: Alle",
                    onToggleRag = { on ->
                        if (mode == "rig") {
                            ragMode = on
                            if (on) scope.launch {
                                val res = withContext(Dispatchers.IO) {
                                    runCatching { ModelRigClient(store.baseUrl ?: "", store.token).listRagSources() }
                                }
                                res.onSuccess { ragSources = it }
                            }
                        }
                    },
                    onSources = { showCapSheet = false; ragSourceMenu = true },
                    toolsOn = toolsMode,
                    onToggleTools = { on ->
                        toolsMode = on
                        store.toolsMode = on
                        if (!on) pendingTool = null
                    },
                    voiceCloudAvailable = mode == "rig" && store.cloudKey != null,
                    voiceViaCloud = voiceUsesCloud,
                    onToggleVoiceCloud = { on ->
                        voiceUsesCloud = on
                        store.voiceUsesCloud = on
                    },
                    onOpenVoice = {
                        showCapSheet = false
                        showVoice = true
                        voiceError = null
                        // Spoerg FOER mikrofonen aabnes. Uden det taler
                        // brugeren faerdig, uploader, og faar saa rigens 501.
                        if (!recording && !voiceBusy) {
                            if (hasMicPermission) {
                                startVoiceCaptureGuarded()
                            } else {
                                micPermLauncher.launch(android.Manifest.permission.RECORD_AUDIO)
                            }
                        }
                    },
                    onDismiss = { showCapSheet = false },
                )
            }
            if (showVoice) {
                androidx.compose.ui.window.Dialog(
                    onDismissRequest = {
                        if (recording) { runCatching { voiceCapture.stopToWav() } }
                        recording = false
                        stopVoiceTurn()
                        showVoice = false
                    },
                    properties = androidx.compose.ui.window.DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false),
                ) {
                    // Pixel-feedback 14/08: Dialog-vinduet skal SELV fylde skaermen —
                    // ellers staar overlayet som en svaevende boks med dim omkring
                    // (indholdets fillMaxSize kan ikke straekke vinduet).
                    val dialogWindow = (androidx.compose.ui.platform.LocalView.current.parent
                        as? androidx.compose.ui.window.DialogWindowProvider)?.window
                    androidx.compose.runtime.SideEffect {
                        dialogWindow?.setLayout(
                            android.view.WindowManager.LayoutParams.MATCH_PARENT,
                            android.view.WindowManager.LayoutParams.MATCH_PARENT,
                        )
                        dialogWindow?.setBackgroundDrawable(
                            android.graphics.drawable.ColorDrawable(android.graphics.Color.TRANSPARENT),
                        )
                        dialogWindow?.setDimAmount(0f)
                    }
                    dk.ternedal.modelrig.ui.chat.VoiceOverlayContent(
                        modifier = Modifier.windowInsetsPadding(WindowInsets.statusBars),
                        pillText = if (voiceUsesCloud && store.cloudKey != null) "Via cloud" else "Lokalt",
                        pillDot = if (voiceUsesCloud && store.cloudKey != null) KalivTheme.colors.signal else KalivTheme.colors.success,
                        stateText = when {
                            recording -> "Lytter \u2026"
                            voiceBusy && !speaking -> "T\u00e6nker \u2026"
                            speaking -> "Taler \u2026"
                            else -> "Klar"
                        },
                        transcript = voiceTranscript,
                        buttonLabel = when {
                            recording -> "Tryk for at sende"
                            voiceBusy || speaking -> "Tryk for at afbryde"
                            else -> "Tryk for at tale"
                        },
                        onMainTap = {
                            when {
                                recording -> {
                                    recording = false
                                    val wav = voiceCapture.stopToWav()
                                    if (wav != null) runVoiceTurn(wav) else voiceError = "ingen lyd optaget"
                                }
                                voiceBusy || speaking -> stopVoiceTurn()
                                else -> {
                                    voiceTranscript = ""
                                    if (hasMicPermission) {
                                        startVoiceCaptureGuarded()
                                    } else {
                                        micPermLauncher.launch(android.Manifest.permission.RECORD_AUDIO)
                                    }
                                }
                            }
                        },
                        onClose = {
                            if (recording) { runCatching { voiceCapture.stopToWav() }; recording = false }
                            stopVoiceTurn()
                            showVoice = false
                        },
                    )
                }
            }

            // Persistent routing strip: always shows, at a glance, WHICH model
            // answers text and WHICH answers voice (and whether voice uses cloud).
            // Before this, the voice-cloud state was buried in the model menu and
            // only visible after a reply via the chip -- not transparent.
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 2.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                val textLabel = when (mode) {
                    "cloud" -> "☁ tekst: $cloudModel"
                    else -> "◈ tekst: $currentModel"
                }
                Text(textLabel, color = KalivTheme.colors.textMuted, fontSize = 11.sp)
                // Tale-etiketten følger mikrofonen: den vises kun i rig-mode,
                // hvor mic-knappen findes. I cloud-mode er knappen væk (ASR
                // kører rig-side), så en "🎙 tale: …"-linje dér lovede en
                // kapabilitet man ikke kunne starte -- samme slags falske
                // signal som en Stop-knap uden handle bag.
                if (mode == "rig") {
                    Spacer(Modifier.width(10.dp))
                    // Voice routing: cloud only when the toggle is on AND a key exists.
                    val voiceCloud = voiceUsesCloud && store.cloudKey != null
                    val voiceLabel = if (voiceCloud) "☁ tale: ${store.voiceCloudModel}" else "🎙 tale: $currentModel"
                    Text(
                        voiceLabel,
                        color = if (voiceCloud) KalivTheme.colors.amber else KalivTheme.colors.textMuted,
                        fontSize = 11.sp,
                    )
                }
            }
            if (ingesting || ingestStatus != null || ingestError != null) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp)) {
                    when {
                        ingesting -> Text("Ingesterer…", color = KalivTheme.colors.textMuted, fontSize = 11.sp)
                        ingestError != null -> Text("Fejl: ${friendlyError(ingestError!!)}", color = KalivTheme.colors.danger, fontSize = 11.sp)
                        ingestStatus != null -> Text(ingestStatus!!, color = KalivTheme.colors.signal, fontSize = 11.sp)
                    }
                }
            }
            }
        }

        val rigOffline = mode == "rig" && store.hasRig && rigOnline == false
        if (rigOffline) {
            dk.ternedal.modelrig.ui.chat.RigOfflineBanner(
                lastSeenLabel = lastOnlineAt?.let {
                    SimpleDateFormat("HH:mm", Locale.getDefault()).format(Date(it))
                },
                showCloudSwitch = hasCloud && !cloudOfferTaken,
                retryBusy = pingBusy,
                onRetry = {
                    pingBusy = true
                    scope.launch {
                        val ok = withContext(Dispatchers.IO) {
                            runCatching { ModelRigClient(store.baseUrl ?: "", store.token).ping() }.getOrDefault(false)
                        }
                        rigOnline = ok
                        if (ok) lastOnlineAt = System.currentTimeMillis()
                        pingBusy = false
                    }
                },
                onSwitchCloud = {
                    cloudOfferTaken = true
                    mode = "cloud"; store.chatMode = "cloud"; ragMode = false
                },
                modifier = Modifier.padding(horizontal = 15.dp, vertical = 6.dp),
            )
        }
        availableUpdate?.let { v ->
            dk.ternedal.modelrig.ui.chat.UpdateCard(
                newVersion = v,
                currentVersion = dk.ternedal.modelrig.BuildConfig.VERSION_NAME,
                downloading = updDownloading,
                progressPct = updProgress,
                onInstall = { startUpdateDownload() },
                onLater = {
                    store.dismissedUpdateVersion = v
                    availableUpdate = null
                },
                modifier = Modifier.padding(horizontal = 15.dp, vertical = 6.dp),
            )
        }
        if (queued.isNotEmpty()) {
            dk.ternedal.modelrig.ui.chat.OfflineQueueCard(
                items = queued,
                nowMillis = System.currentTimeMillis(),
                rigBack = !rigOffline,
                onSend = { item ->
                    // Ét tryk = én besked. Vi tømmer ALDRIG køen i ét hug,
                    // og vi sender kun den du valgte.
                    // U1-S3c (P1.1 on #2629, rev. 3): the item leaves the queue only when the
                    // turn is accepted for its conversation (onSend); a refusal keeps it.
                    // A turn that cannot start now leaves the queue and the draft untouched.
                    // It is sent as itself: the draft is not touched (rev. 5).
                    if (dk.ternedal.modelrig.logic.TurnAdmission.mayStart(busy, pendingTool != null, rigDeleted, opening.closed)) {
                        queueSendItem = item
                        onSend()
                    }
                },
                onEdit = { item ->
                    queued = queueStore.remove(item)
                    input = if (input.isBlank()) item.text else input + "\n" + item.text
                },
                onDiscard = { item -> queued = queueStore.remove(item) },
                modifier = Modifier.padding(horizontal = 15.dp, vertical = 6.dp),
            )
        }
        sharePayload?.let { payload ->
            val isDoc = payload is dk.ternedal.modelrig.net.SharedPayload.Document
            val title = when (payload) {
                is dk.ternedal.modelrig.net.SharedPayload.Text -> payload.suggestedName
                is dk.ternedal.modelrig.net.SharedPayload.Document -> payload.suggestedName
            }
            val preview = when (payload) {
                is dk.ternedal.modelrig.net.SharedPayload.Text -> payload.text.take(300)
                is dk.ternedal.modelrig.net.SharedPayload.Document ->
                    payload.mimeType ?: "Filen læses først når du vælger noget"
            }
            dk.ternedal.modelrig.ui.chat.ShareLandingCard(
                title = title,
                preview = preview,
                isDocument = isDoc,
                truncated = sharedTruncated,
                rigAvailable = store.hasRig,
                busy = shareBusy,
                onDismiss = { sharePayload = null },
                onAsk = {
                    when (payload) {
                        is dk.ternedal.modelrig.net.SharedPayload.Text -> {
                            // Teksten lander i composeren — den sendes IKKE
                            // automatisk. Du skriver selv hvad du vil vide.
                            input = if (input.isBlank()) payload.text else input + "\n\n" + payload.text
                            sharePayload = null
                        }
                        is dk.ternedal.modelrig.net.SharedPayload.Document -> {
                            input = if (input.isBlank()) {
                                "Om dokumentet \u201c${payload.suggestedName}\u201d: "
                            } else {
                                input
                            }
                            sharePayload = null
                        }
                    }
                },
                onSaveToKnowledge = {
                    val base = store.baseUrl
                    val tok = store.token
                    if (base != null && tok != null) {
                        shareBusy = true
                        scope.launch {
                            val res = withContext(Dispatchers.IO) {
                                runCatching {
                                    val c = ModelRigClient(base, tok)
                                    when (payload) {
                                        is dk.ternedal.modelrig.net.SharedPayload.Text ->
                                            c.ingestText(payload.suggestedName, payload.text)
                                        is dk.ternedal.modelrig.net.SharedPayload.Document -> {
                                            // Samme veje som filvælgeren bruger — delt fil og
                                            // valgt fil skal indekseres ens, ellers får man to
                                            // forskellige korpusser af samme dokument.
                                            val u = android.net.Uri.parse(payload.uri)
                                            val bytes = context.contentResolver.openInputStream(u)?.use { it.readBytes() }
                                                ?: throw IllegalStateException("kunne ikke laese filen")
                                            val n = payload.suggestedName
                                            val mime = payload.mimeType.orEmpty().lowercase()
                                            when {
                                                mime.contains("pdf") -> c.ingestPdf(n, bytes)
                                                mime.contains("wordprocessingml") -> c.ingestDocx(n, bytes)
                                                mime.contains("presentationml") -> c.ingestPptx(n, bytes)
                                                mime.contains("html") -> c.ingestHtml(n, bytes)
                                                else -> c.ingestText(n, String(bytes, Charsets.UTF_8))
                                            }
                                        }
                                    }
                                }
                            }
                            shareBusy = false
                            res.onSuccess { r ->
                                sharePayload = null
                                // Rigens EGET tal, ikke vores forventning.
                                ingestStatus = "Gemt i Viden \u00b7 ${r.chunksAdded} udsnit"
                            }.onFailure {
                                // One sentence for every failure here, except the rig
                                // refusing the save: that is a decision and is said as one.
                                ingestError = refusalTextOr(it, "Kunne ikke gemme i Viden.")
                            }
                        }
                    }
                },
                modifier = Modifier.padding(horizontal = 15.dp, vertical = 6.dp),
            )
        }
        agentPlanFor?.let { msg ->
            dk.ternedal.modelrig.ui.agent.AgentStartHost(
                baseUrl = store.baseUrl,
                token = store.token,
                conversationId = openConvId?.toString(),
                message = msg,
                // KILDEN er hele pointen: kun en eksplicit handling kommer hertil.
                source = dk.ternedal.modelrig.ui.agent.AgentStartPolicy.Source.ExplicitUserAction,
                onOpenApproval = { openAgentCheckpoint() },
                onDismiss = { agentPlanFor = null },
                modifier = Modifier.padding(horizontal = 15.dp, vertical = 6.dp),
            )
        }
        // Agent-panelet (ADR-A3-001). Chatten kender ÉN neutral indgang og
        // ved ellers intet om agenten; alt hvad der taler med riggen bor i
        // ui/agent-pakken, og dvale-gaten haandhaever den arbejdsdeling.
        dk.ternedal.modelrig.ui.agent.AgentRunPanelHost(
            baseUrl = store.baseUrl,
            token = store.token,
            conversationId = openConvId?.toString(),
            onOpenCheckpoint = { openAgentCheckpoint() },
            modifier = Modifier.padding(horizontal = 15.dp, vertical = 6.dp),
        )
        // messages
        if (opening.failed) {
            // Not an empty conversation: nothing can be sent in it until it has been read.
            Column(
                Modifier.weight(1f).fillMaxWidth(),
                verticalArrangement = Arrangement.Center,
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Text(dk.ternedal.modelrig.logic.ConversationOpen.FAILED_TEXT, color = KalivTheme.colors.danger, fontSize = 14.sp)
                TextButton(onClick = { openAttempt++ }) { Text("Prøv igen", color = KalivTheme.colors.signal) }
            }
        } else if (messages.isEmpty()) {
            // U5-V4b: read again after every stored change, so a conversation that was deleted or
            // renamed meanwhile is not offered as it was. One that cannot be read is not offered.
            val stored by ChatDb.historyChanges.collectAsState()
            val last by produceState<ChatDb.Continue?>(null, stored, convId) {
                value = withContext(Dispatchers.IO) { runCatching { db.toContinue(except = convId) }.getOrNull() }
            }
            // Checked when it is pressed, not when it was drawn, and closed for every new turn in
            // that same step: a Send that follows at once must not land in the conversation
            // left behind (P2.2 on #2788). The draft and its picture stay in the field.
            val goOn = { offer: ChatDb.Continue ->
                if (!opening.closed && !busy && !recording && !voiceBusy) {
                    val chosen = opening.begin()
                    scope.launch {
                        opening.choose(
                            chosen,
                            still = { withContext(Dispatchers.IO) { db.canContinue(offer) } },
                            // The same way in as from the list of conversations. The attempt makes
                            // sure it is read also when the id is the one already asked for.
                            go = { onConvChanged(offer.id); openAttempt++ },
                        )
                    }
                }
            }
            // Tom-tilstanden 1:1 (skaerm 1). Tilstandsteksterne fra den gamle
            // velkomst baeres nu af routing-strippen + RAG-/Tools-chipsene.
            ChatEmptyState(
                source = dk.ternedal.modelrig.logic.AnswerSource.text(
                    mode = mode,
                    hasCloudKey = store.cloudKey != null,
                    voiceUsesCloud = voiceUsesCloud,
                    autoCloudFallback = autoFallback,
                ),
                suggestions = listOf(
                    "Opsummér et dokument",
                    "Forklar en fejl i min kode",
                    "Udkast til en e-mail",
                ),
                onSuggestion = { input = it },
                modifier = Modifier.weight(1f),
                // Not while another one is being opened, nor in the middle of a spoken turn.
                last = last?.takeIf { !opening.closed && !busy && !recording && !voiceBusy },
                onContinue = goOn,
            )
        } else {
            dk.ternedal.modelrig.ui.chat.ReadingList(
                state = listState,
                modifier = Modifier.weight(1f).fillMaxWidth()
                    .graphicsLayer { alpha = if (rigOffline) 0.45f else 1f },
            ) {
                itemsIndexed(messages) { i, saved ->
                    // Drawn with its line under it; the message itself keeps the two apart.
                    val m = if (saved.note == null) saved else saved.copy(text = dk.ternedal.modelrig.logic.InterruptedReply.shown(saved.text, saved.note))
                    if (m.role == "user") {
                        UserMessage(m.text)
                    } else {
                        val pills = buildList {
                            if (m.voiceModel != null) {
                                add((if (m.voiceViaCloud) "\u2601 " else "\u25c8 ") + "\ud83c\udf99 ${m.voiceModel}")
                            }
                            dk.ternedal.modelrig.logic.CloudAnswer.shown(m.cloud, m.error, m.text)?.let { add(it) }
                            // Hvem der svarede (#752) -- kun naar riggen sagde det.
                            if (m.personLabel != null) add("\u25c8 ${m.personLabel}")
                        }
                        AssistantMessage(
                            m = ChatMessageUi(
                                isUser = false,
                                text = m.text,
                                streaming = m.streaming,
                                atMillis = m.at,
                                sources = m.sources,
                                error = m.error,
                                pills = pills,
                            ),
                            thinking = { dk.ternedal.modelrig.ui.chat.AnswerStatus(m.status) },
                            body = { MarkdownText(m.text, color = KalivTheme.colors.textBody) },
                            // Rev. 2 (P2.2 on #2650): the arrow only where a retry can run (a saved id).
                            onRetry = if (dk.ternedal.modelrig.logic.ReopenRetry.canRetry(m.error, messages.getOrNull(i - 1)?.role, messages.getOrNull(i - 1)?.clientMessageId)) ({ retry(i) }) else null,
                        )
                        m.mediaNotice?.let { notice ->
                            dk.ternedal.modelrig.ui.chat.ImageJobBubbleContent(
                                dk.ternedal.modelrig.ui.chat.ImageJobPhase.Ended(notice),
                                modifier = Modifier.padding(start = 15.dp),
                            )
                        }
                        if (m.mediaJobs.isNotEmpty()) {
                            // #2419: én boble pr. billedjob. Klienterne bygges mod den parrede
                            // oprindelse; kan de ikke (ikke parret, afvist oprindelse), siger
                            // boblen det i stedet for at gaette.
                            val mediaClients = remember(store.baseUrl, store.token) {
                                runCatching {
                                    dk.ternedal.modelrig.net.MediaJobClient(store.baseUrl, store.token) to
                                        dk.ternedal.modelrig.net.MediaGalleryClient(store.baseUrl, store.token)
                                }
                            }
                            m.mediaJobs.forEach { ref ->
                                mediaClients.fold(
                                    onSuccess = { (jobs, gallery) ->
                                        if (ref.kind == dk.ternedal.modelrig.net.MediaJobRef.Kind.VIDEO) {
                                            dk.ternedal.modelrig.ui.chat.VideoJobBubble(
                                                jobId = ref.jobId, jobs = jobs, gallery = gallery,
                                                modifier = Modifier.padding(start = 15.dp),
                                            )
                                        } else {
                                            dk.ternedal.modelrig.ui.chat.ImageJobBubble(
                                                jobId = ref.jobId, jobs = jobs, gallery = gallery,
                                                modifier = Modifier.padding(start = 15.dp),
                                            )
                                        }
                                    },
                                    onFailure = {
                                        dk.ternedal.modelrig.ui.chat.ImageJobBubbleContent(
                                            dk.ternedal.modelrig.ui.chat.ImageJobPhase.Ended(
                                                "Billedet ligger i galleriet, n\u00e5r det er klar",
                                            ),
                                            modifier = Modifier.padding(start = 15.dp),
                                        )
                                    },
                                )
                            }
                        }
                        if (m.context.isNotEmpty() && !m.streaming) {
                            var showCitations by remember(m.at) { mutableStateOf(false) }
                            Text(
                                if (showCitations) "Skjul hvad der blev l\u00e6st"
                                else "Vis hvad der blev l\u00e6st (${m.context.size})",
                                color = KalivTheme.colors.textMuted,
                                fontSize = 13.sp,
                                modifier = Modifier
                                    .padding(start = 15.dp, top = 4.dp, bottom = 4.dp)
                                    .clickable { showCitations = !showCitations },
                            )
                            if (showCitations) {
                                dk.ternedal.modelrig.ui.chat.CitationsList(
                                    chunks = m.context,
                                    modifier = Modifier.padding(horizontal = 15.dp, vertical = 4.dp),
                                )
                            }
                        }
                    }
                }
            }
        }

        // input bar — adjustResize + edge-to-edge: the keyboard arrives as the ime
        // inset, so ime.union(navigationBars) lifts the field above it (max per
        // side, no double-count).
        Surface(color = KalivTheme.colors.surface, tonalElevation = 3.dp) {
            Column(
                Modifier.fillMaxWidth()
                    .windowInsetsPadding(WindowInsets.ime.union(WindowInsets.navigationBars))
                    .readingColumn()
                    .padding(horizontal = 12.dp, vertical = 10.dp),
            ) {
                // Pending image chip: shows an image is attached to the next
                // message, with an ✕ to remove it before sending.
                pendingImageB64?.let {
                    dk.ternedal.modelrig.ui.chat.PendingPicture(
                        // Save the photo into the RAG index instead of (or as well
                        // as) sending it to chat: a vision model on the rig reads
                        // it and it becomes searchable knowledge. Needs a paired
                        // backend + KALIV_VISION_MODEL -- the worker says so with a
                        // clear 501 if it's off, surfaced here.
                        saveEnabled = imageIngestStatus != "gemmer" && store.token != null,
                        onSave = save@{
                            val b64 = pendingImageB64 ?: return@save
                            imageIngestStatus = "gemmer"
                            scope.launch {
                                val res = withContext(Dispatchers.IO) {
                                    runCatching {
                                        val bytes = android.util.Base64.decode(b64, android.util.Base64.NO_WRAP)
                                        ModelRigClient(store.baseUrl ?: "", store.token)
                                            .ingestImage("foto ${java.text.SimpleDateFormat("dd-MM HH:mm", java.util.Locale("da")).format(java.util.Date())}", bytes)
                                    }
                                }
                                res.onSuccess {
                                    imageIngestStatus = "✓ gemt i Viden (${it.chunksAdded} chunks)"
                                    pendingImageB64 = null
                                }.onFailure {
                                    imageIngestStatus = friendlyError(it)
                                }
                            }
                        },
                        onRemove = { pendingImageB64 = null; imageIngestStatus = null },
                    )
                }
                imageIngestStatus?.let {
                    Text(it,
                        color = if (it.startsWith("✓")) KalivTheme.colors.success
                                else if (it == "gemmer") KalivTheme.colors.textMuted
                                else KalivTheme.colors.danger,
                        fontSize = 11.sp, modifier = Modifier.padding(bottom = 4.dp))
                }
                pendingImageError?.let {
                    Text("Billedfejl: $it", color = KalivTheme.colors.danger, fontSize = 11.sp, modifier = Modifier.padding(bottom = 4.dp))
                }
                // Kaliv Tools: the confirmation card. Nothing has executed while
                // this is on screen. Deny is exactly as easy to hit as approve --
                // a big green yes next to a grey line is a dark pattern, and it is
                // how people approve things they did not read.
                if (showToolCtl) {
                    AlertDialog(
                        onDismissRequest = { showToolCtl = false },
                        confirmButton = {
                            TextButton(onClick = { showToolCtl = false }) { Text("Luk", color = KalivTheme.colors.signal) }
                        },
                        title = {
                            Text("Tool-styring", color = KalivTheme.colors.textHigh,
                                fontFamily = androidx.compose.ui.text.font.FontFamily.Serif)
                        },
                        text = {
                            Column(Modifier.heightIn(max = 440.dp).verticalScroll(rememberScrollState())) {
                                registryError?.let { Text(it, color = KalivTheme.colors.danger, fontSize = 13.sp) }
                                val reg = registry
                                if (reg == null && registryError == null) {
                                    Text("Henter…", color = KalivTheme.colors.textMuted, fontSize = 13.sp)
                                }
                                reg?.let { r ->
                                    // The kill switch. Turning tools OFF is never
                                    // confirmed and never delayed: an emergency
                                    // brake that asks "are you sure" is not a brake.
                                    Row(verticalAlignment = Alignment.CenterVertically) {
                                        Column(Modifier.weight(1f)) {
                                            Text("Tool-laget på riggen", color = KalivTheme.colors.textHigh, fontSize = 14.sp)
                                            Text(
                                                if (r.enabled) "Aktivt" else "Slået fra — intet tool kan køre",
                                                color = if (r.enabled) KalivTheme.colors.success else KalivTheme.colors.textMuted, fontSize = 11.sp,
                                            )
                                        }
                                        Switch(
                                            checked = r.enabled,
                                            enabled = !registryBusy,
                                            onCheckedChange = { toggleTool(it, null) },
                                        )
                                    }
                                    r.toolsDir?.let {
                                        Text("Skrivninger lander i: $it", color = KalivTheme.colors.textMuted,
                                            fontSize = 11.sp, lineHeight = 15.sp)
                                    }
                                    Spacer(Modifier.height(8.dp))
                                    HorizontalDivider(color = KalivTheme.colors.hairline)
                                    Spacer(Modifier.height(8.dp))
                                    r.tools.forEach { tool ->
                                        Row(
                                            Modifier.fillMaxWidth().padding(vertical = 4.dp),
                                            verticalAlignment = Alignment.CenterVertically,
                                        ) {
                                            Column(Modifier.weight(1f)) {
                                                Row(verticalAlignment = Alignment.CenterVertically) {
                                                    Text(tool.name, color = KalivTheme.colors.textHigh, fontSize = 13.sp)
                                                    Spacer(Modifier.width(6.dp))
                                                    // Writes are the ones that need a card.
                                                    // Say so before anything is enabled.
                                                    Text(
                                                        if (tool.risk == "write") "SKRIVER" else "læser",
                                                        color = if (tool.risk == "write") KalivTheme.colors.amber else KalivTheme.colors.textMuted,
                                                        fontSize = 10.sp, fontWeight = FontWeight.Bold,
                                                    )
                                                }
                                                Text(tool.description, color = KalivTheme.colors.textMuted,
                                                    fontSize = 11.sp, lineHeight = 15.sp)
                                            }
                                            Switch(
                                                checked = tool.enabled,
                                                enabled = !registryBusy && r.enabled,
                                                onCheckedChange = { toggleTool(it, tool.name) },
                                            )
                                        }
                                    }
                                }
                            }
                        },
                        containerColor = KalivTheme.colors.surfaceHigh,
                    )
                }

                // #2166 A: running timers with time left and a cancel each. Cancelling never
                // depends on a notification channel being on.
                val runningTimers by dk.ternedal.modelrig.timer.KalivTimers.activeFlow.collectAsState()
                LaunchedEffect(Unit) {
                    // App start: re-arm a timer whose alarm a crash or force-stop lost.
                    withContext(Dispatchers.IO) { dk.ternedal.modelrig.timer.KalivTimers.recover(context) }
                }
                if (runningTimers.isNotEmpty()) {
                    var tick by remember { mutableStateOf(0L) }
                    LaunchedEffect(runningTimers) { while (true) { tick = android.os.SystemClock.elapsedRealtime(); delay(1000) } }
                    Surface(
                        color = KalivTheme.colors.surfaceHigh,
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp),
                    ) {
                        Column(Modifier.padding(horizontal = 14.dp, vertical = 6.dp)) {
                            runningTimers.forEach { t ->
                                val now = remember(tick) { dk.ternedal.modelrig.timer.KalivTimers.now(context) }
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Text(
                                        "⏱ " + dk.ternedal.modelrig.timer.KalivTimers.title(t) + " · " +
                                            dk.ternedal.modelrig.logic.TimerPlan.clock(
                                                dk.ternedal.modelrig.logic.TimerPlan.remainingMs(t, now),
                                            ),
                                        color = KalivTheme.colors.textHigh, fontSize = 13.sp,
                                        modifier = Modifier.weight(1f),
                                    )
                                    TextButton(onClick = {
                                        scope.launch(Dispatchers.IO) {
                                            dk.ternedal.modelrig.timer.KalivTimers.cancel(context, t.actionId)
                                        }
                                    }) {
                                        Text("Annullér", color = KalivTheme.colors.signal, fontSize = 13.sp)
                                    }
                                }
                            }
                        }
                    }
                }
                pendingTool?.let { prop ->
                    Surface(
                        color = KalivTheme.colors.surfaceHigh,
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp),
                    ) {
                        Column(Modifier.padding(14.dp)) {
                            Text(
                                "⚠ Kaliv vil udføre en handling",
                                color = KalivTheme.colors.signal, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
                            )
                            Spacer(Modifier.height(6.dp))
                            Text(prop.summary.orEmpty(), color = KalivTheme.colors.textHigh, fontSize = 14.sp, lineHeight = 20.sp)
                            // The clock is visible because a timeout is a DENIAL,
                            // not an acceptance. Nothing happens if you walk away;
                            // the card should say so rather than let you assume.
                            var remaining by remember(prop.confirmationId) {
                                mutableStateOf(prop.expiresInSeconds)
                            }
                            LaunchedEffect(prop.confirmationId) {
                                while (remaining > 0) { delay(1000); remaining -= 1 }
                                // Client-side only. The worker enforces the real
                                // expiry; this just stops offering a dead button.
                                if (pendingTool?.confirmationId == prop.confirmationId &&
                                    dk.ternedal.modelrig.logic.ToolConfirmationPolicy.localExpiryMayResolve(
                                        decisionSent = toolDecisionSentFor == prop.confirmationId,
                                        inFlight = toolInFlightFor == prop.confirmationId,
                                    )
                                ) {
                                    // P2.2 on #2689: the line belongs to the card's owner.
                                    val expiredConv = pendingToolOwner?.conversation
                                    pendingTool = null
                                    // Saved like any other answer: after a restart the conversation
                                    // should still say that nothing was done. (A card carries no media
                                    // references any more; they were saved when they arrived.)
                                    val line = Msg("assistant", dk.ternedal.modelrig.logic.ToolConfirmationPolicy.LOCAL_EXPIRY_TEXT, mediaJobs = prop.mediaJobs)
                                    if (expiredConv == convId) messages.add(line)
                                    if (expiredConv != null) {
                                        // Queued in this very step: neither the card's effect ending nor
                                        // leaving the screen stops it, and the next turn waits for it.
                                        val stored = dk.ternedal.modelrig.logic.LocalSave.cards.add { db.saveLine(expiredConv, line.text, line.mediaJobs) }
                                        scope.launch { stored.await()?.let { why -> dk.ternedal.modelrig.logic.LocalSave.mark(messages, line) { it.copy(note = dk.ternedal.modelrig.logic.LocalSave.note(it.note, why)) } } }
                                    }
                                }
                            }
                            // After a decision only the rig can say what happened, so the card
                            // stays for a retry and no longer promises a refusal.
                            Spacer(Modifier.height(6.dp))
                            Text(
                                dk.ternedal.modelrig.logic.ToolConfirmationPolicy.clockText(
                                    remaining, prop.confirmationId, decidedFor = toolDecisionSentFor, workingOn = toolInFlightFor,
                                ),
                                color = KalivTheme.colors.textMuted, fontSize = 12.sp,
                            )
                            toolCardError?.let {
                                Spacer(Modifier.height(6.dp))
                                Text(it, color = KalivTheme.colors.danger, fontSize = 12.sp)
                            }
                            Spacer(Modifier.height(12.dp))
                            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                                val cid = prop.confirmationId
                                val decide: (Boolean) -> Unit = decide@{ approve ->
                                    // One decision at a time, for any card -- and only for the
                                    // card that is on screen at the moment of the tap.
                                    if (toolInFlightFor != null || cid == null) return@decide
                                    if (pendingTool?.confirmationId != cid) return@decide
                                    // U1-S3c (P2.4 on #2629, rev. 3): only to the rig that issued the
                                    // card, and only while its conversation is still on screen.
                                    val cardOwner = pendingToolOwner ?: return@decide
                                    if (!cardOwner.allows(convId, voiceNavigationRevision, store.baseUrl ?: "", store.token)) {
                                        toolCardError = "Kortet hører til en anden samtale eller rig og kan ikke afgøres her."
                                        return@decide
                                    }
                                    toolInFlightFor = cid
                                    toolCardError = null
                                    toolDecisionSentFor = cid
                                    // The decision belongs to the conversation that proposed it,
                                    // even if the user switches away while it is in flight.
                                    val ownerConv = cardOwner.conversation
                                    scope.launch {
                                        try {
                                            val r = withContext(Dispatchers.IO) {
                                                runCatching {
                                                    // U1-S3c (P1.1 on #2629): no decision for a conversation deleted on the rig.
                                                    dk.ternedal.modelrig.logic.RigReadOnly.check(db::isRigDeleted, ownerConv)
                                                    // U1-S3f: a recorded turn's card with that turn's headers.
                                                    ModelRigClient(cardOwner.rigBase, cardOwner.rigToken)
                                                        .toolsConfirm(cid, approve, record = cardOwner.record)
                                                }
                                            }
                                            val next = r.getOrNull()
                                            // #2166 A: an approved timer is set on THIS phone right away,
                                            // whichever conversation is on screen -- the human approved it.
                                            // The chat says "sat" only after the OS accepted the alarm.
                                            val timerLines = next?.clientActions.orEmpty().map { action ->
                                                val outcome = withContext(Dispatchers.IO) {
                                                    dk.ternedal.modelrig.timer.KalivTimers.set(context, action)
                                                }
                                                if (outcome is dk.ternedal.modelrig.logic.TimerPlan.Outcome.NotificationsOff &&
                                                    android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.TIRAMISU
                                                ) {
                                                    notifPermLauncher.launch(android.Manifest.permission.POST_NOTIFICATIONS)
                                                }
                                                dk.ternedal.modelrig.logic.TimerPlan.text(outcome, action.durationS, action.label)
                                            }
                                            // #2465: media the turn queued BEFORE the card rides on the card's
                                            // turn; what it queued after the approval rides on the answer. The
                                            // rig starts a new list per call, so the app keeps the union -- else
                                            // a picture that is already rendering never gets its bubble.
                                            val carried = dk.ternedal.modelrig.ui.chat.MediaTurnJobs
                                                .across(prop.mediaJobs, next?.mediaJobs.orEmpty())
                                            // All screen changes re-check the current conversation and card
                                            // and happen before the only suspension (persistence); see
                                            // ToolConfirmationPolicy.apply. After it, only a line it could not
                                            // store is marked, on that very message.
                                            dk.ternedal.modelrig.logic.ToolConfirmationPolicy.apply(
                                                cid = cid, ownerConv = ownerConv, next = next,
                                                error = r.exceptionOrNull(), carried = carried,
                                                // #2585: a later model call of the approved turn was refused.
                                                // #2419: a media refusal after the approval, with the rig's code,
                                                // as on the ordinary send; suppressed only by a job in this answer.
                                                notices = timerLines + dk.ternedal.modelrig.ui.chat.TurnNotices
                                                    .afterConfirmation(next),
                                                // U1-S3f: the rig records a recorded turn's answer under this id.
                                                replyId = cardOwner.record?.let {
                                                    dk.ternedal.modelrig.net.ConversationClient.replyMessageId(it.clientMessageId)
                                                },
                                                host = object : dk.ternedal.modelrig.logic.ToolConfirmationPolicy.Host {
                                                    // What this decision put on screen, so a line it could not store is marked there.
                                                    private val put = mutableListOf<Msg>()
                                                    override fun currentConv() = convId
                                                    override fun currentCardId() = pendingTool?.confirmationId
                                                    override fun show(text: String, media: List<dk.ternedal.modelrig.net.MediaJobRef>) {
                                                        messages.add(Msg("assistant", text, mediaJobs = media).also { put += it })
                                                    }
                                                    // A chained card keeps the owner and rig of the card it follows.
                                                    override fun setCard(card: dk.ternedal.modelrig.net.ToolTurn?) {
                                                        pendingTool = card
                                                        pendingToolOwner = if (card != null) cardOwner else null
                                                    }
                                                    override fun setCardError(text: String) { toolCardError = text }
                                                    // Persist it. What you approved, and what Kaliv did about it,
                                                    // belongs in the conversation that proposed it -- not only in
                                                    // RAM until the next app restart.
                                                    override suspend fun persist(conv: Long, lines: List<dk.ternedal.modelrig.logic.ToolConfirmationPolicy.Line>) {
                                                        val bubbles = lines.map { l -> put.firstOrNull { it.text == l.text }?.also { put.remove(it) } }
                                                        // All queued in this step; the screen may be left from here on.
                                                        val stored = dk.ternedal.modelrig.logic.LocalSave.cards.addAll(lines.map { l -> { db.saveLine(conv, l.text, l.media, l.replyId) } })
                                                        stored.forEachIndexed { n, line ->
                                                            line.await()?.let { why -> dk.ternedal.modelrig.logic.LocalSave.mark(messages, bubbles[n]) { it.copy(note = dk.ternedal.modelrig.logic.LocalSave.note(it.note, why)) } }
                                                        }
                                                    }
                                                },
                                            )
                                            // U1-S3f follow-up (parity with #2663 P2.1): the rig's own 410 for the
                                            // card's conversation, confirmed by the authority on the card's rig,
                                            // marks the conversation that proposed the card read-only. A worker's
                                            // 410 (an expired card) is not this exception and marks nothing.
                                            r.exceptionOrNull()?.let { err ->
                                                dk.ternedal.modelrig.logic.ConfirmedDeletion.markAfterFailure(
                                                    err = err,
                                                    conv = ownerConv,
                                                    rigKey = dk.ternedal.modelrig.logic.RecordedRigTurn.Target(cardOwner.rigBase, cardOwner.rigToken).key,
                                                    ref = { c -> db.conversationRef(c) },
                                                    confirm = { ref -> dk.ternedal.modelrig.net.ConversationClient(cardOwner.rigBase, cardOwner.rigToken).confirmGone(ref) },
                                                    markDb = { c, key -> db.markRigDeleted(c, key) },
                                                    onMarked = { c -> if (convId == c) rigDeleted = true },
                                                )
                                            }
                                        } finally {
                                            // Released only after the transition and its persistence.
                                            if (toolInFlightFor == cid) toolInFlightFor = null
                                        }
                                    }
                                }
                                // Symmetric on purpose. Same size, same weight, same
                                // affordance -- the ONLY difference is the word and
                                // the hue. v1.21.0 shipped Godkend in bronze
                                // SemiBold next to a plain grey Afvis, which is the
                                // exact dark pattern KRAVSPEC_V5_TOOLS.md section 8
                                // forbids: nudging toward yes on the actions that
                                // change something. A comment claiming symmetry is
                                // not symmetry.
                                TextButton(
                                    onClick = { decide(false) },
                                    enabled = toolInFlightFor == null && cid != null,
                                    modifier = Modifier.weight(1f),
                                ) {
                                    Text("Afvis", color = KalivTheme.colors.textHigh, fontSize = 14.sp,
                                         fontWeight = FontWeight.SemiBold)
                                }
                                TextButton(
                                    onClick = { decide(true) },
                                    enabled = toolInFlightFor == null && cid != null,
                                    modifier = Modifier.weight(1f),
                                ) {
                                    Text("Godkend", color = KalivTheme.colors.signal, fontSize = 14.sp,
                                         fontWeight = FontWeight.SemiBold)
                                }
                            }
                        }
                    }
                }

                // Kaliv Voice status as a distinct card (design guide: "Voice-
                // status skal kunne vises som separat card/state"), not a bare
                // line of text. The card colour signals the state: an error is
                // danger-tinted, an active turn is bronze.
                voiceError?.takeIf { !recording && !voiceBusy }?.let { err ->
                    Text(
                        "Stemme-fejl: $err",
                        color = KalivTheme.colors.danger,
                        fontSize = 13.sp,
                        modifier = Modifier.padding(horizontal = 14.dp).padding(bottom = 6.dp),
                    )
                }
                modelError?.let {
                    Text(it, color = KalivTheme.colors.danger, fontSize = 12.sp, modifier = Modifier.padding(bottom = 6.dp))
                }
                if (wasInterrupted && !voiceBusy && !recording) {
                    Text(
                        "Du afbrød Kaliv — tryk på mikrofonen for at sige noget",
                        color = KalivTheme.colors.textMuted, fontSize = 12.sp,
                        modifier = Modifier.padding(bottom = 6.dp),
                    )
                }
                val canSendNow = (input.isNotBlank() || pendingImageB64 != null) && !rigDeleted
                if (rigDeleted) {
                    Text(
                        dk.ternedal.modelrig.logic.RigDeletedText.BANNER,
                        color = KalivTheme.colors.textMuted, fontSize = 12.sp,
                        modifier = Modifier.padding(horizontal = 14.dp).padding(bottom = 6.dp),
                    )
                }
                ChatComposer(
                    text = input,
                    placeholder = when {
                        rigDeleted -> dk.ternedal.modelrig.logic.RigDeletedText.PLACEHOLDER
                        rigOffline -> "Skriv — den lægges i kø"
                        else -> "Skriv til Kaliv …"
                    },
                    onAttach = if (mode != "rig" || !ragMode) ({
                        if (!busy) {
                            pendingImageError = null
                            pickImage.launch(arrayOf("image/*"))
                        }
                    }) else null,
                    onMic = null,
                    micSlot = if (mode == "rig") ({
                        dk.ternedal.modelrig.ui.chat.ComposerMic(
                            // Stemme kraever riggen: ASR koerer rig-side, ogsaa
                            // naar svaret gaar via cloud (voiceConverseStream
                            // rammer altid store.baseUrl).
                            enabled = (!busy || voiceBusy) && !rigOffline && !rigDeleted,
                            recording = recording,
                            busy = voiceBusy,
                            onClick = {
                                // Al stemmeinteraktion bor i skaerm 6-overlayet;
                                // mic-tap aabner det (og starter optagelsen naar
                                // mikrofonen er givet). Under en igangvaerende
                                // tur aabnes overlayet i Taenker/Taler-tilstand.
                                voiceError = null
                                showVoice = true
                                if (!voiceBusy && !recording) {
                                    if (hasMicPermission) {
                                        wasInterrupted = false
                                        startVoiceCaptureGuarded()
                                    } else {
                                        micPermLauncher.launch(android.Manifest.permission.RECORD_AUDIO)
                                    }
                                }
                            },
                        )
                    }) else null,
                    onSend = {
                        if (rigDeleted || opening.closed) {
                            // U1-S3c: read-only; nothing is sent or queued. Nor while a
                            // conversation is being opened: the draft waits for it.
                        } else if (rigOffline) {
                            // Riggen er væk: beskeden LÆGGES i kø. Den sendes
                            // først når du selv trykker Send nu bagefter —
                            // se OfflineQueueCard for hvorfor.
                            queued = queueStore.add(input, System.currentTimeMillis())
                            input = ""
                        } else {
                            onSend()
                        }
                    },
                    sendEnabled = canSendNow && !busy && !opening.closed &&
                        dk.ternedal.modelrig.logic.ToolConfirmationPolicy.newTurnEnabled(pendingTool != null),
                    busy = busy,
                    onStop = { activeStop?.stop(); activeCall?.cancel() },
                    inputField = {
                        BasicTextField(
                            value = input,
                            onValueChange = { input = it },
                            modifier = Modifier.fillMaxWidth(),
                            enabled = !busy && !rigDeleted,
                            maxLines = 5,
                            textStyle = TextStyle(
                                fontFamily = KalivType.Inter,
                                fontSize = 17.sp,
                                color = KalivTheme.colors.textHigh,
                            ),
                            cursorBrush = SolidColor(KalivTheme.colors.accent),
                            decorationBox = { inner ->
                                if (input.isEmpty()) {
                                    Text(
                                        // Skal spejle placeholder-param'en — den custom
                                        // inputField forbigaar ChatComposers default
                                        // (fund B fra Anders' screenshot 14/08).
                                        if (rigOffline) "Skriv — den lægges i kø" else "Skriv til Kaliv …",
                                        style = TextStyle(fontFamily = KalivType.Inter, fontSize = 17.sp),
                                        color = KalivTheme.colors.faint,
                                    )
                                }
                                inner()
                            },
                        )
                    },
                )
            }
        }
    }
}

// ---- conversations list ----
/** The history search's own reading: a message is searched as the list shows it. */
private fun ChatDb.searchHistory(words: String, stop: () -> Boolean): Map<Long, String> = searchMessages(stop) { text ->
    dk.ternedal.modelrig.logic.ConversationSearch.line(text, words) { dk.ternedal.modelrig.ui.chat.previewFromMarkdown(it) }
}

/** U1-S3b: takes what the rig has into [local], page by page. Nothing without a paired rig. */
private fun pullFromRig(store: TokenStore, local: dk.ternedal.modelrig.logic.ConversationSync.Local) {
    val rigToken = store.token
    val rigKey = dk.ternedal.modelrig.logic.ConversationSync.rigKey(rigToken) ?: return
    val rigBase = store.baseUrl ?: return
    dk.ternedal.modelrig.logic.ConversationSync.pull(
        dk.ternedal.modelrig.net.ConversationClient(rigBase, rigToken), local, rigKey, normalize = ::stripEmojis,
    )
}

@Composable
internal fun ConversationsScreen( // internal: its test drives the real screen
    db: ChatDb,
    store: TokenStore,
    activeConvId: Long?,
    onOpen: (Long) -> Unit,
    onNew: () -> Unit,
    onActiveDeleted: () -> Unit,
    onBack: () -> Unit,
    searchMessages: (words: String, stop: () -> Boolean) -> Map<Long, String> = { words, stop -> db.searchHistory(words, stop) },
    pull: (dk.ternedal.modelrig.logic.ConversationSync.Local) -> Unit = { local -> pullFromRig(store, local) },
    readList: () -> List<ChatDb.ConvMeta> = { db.listConversations() },
) {
    val context = LocalContext.current
    val ioScope = rememberCoroutineScope()
    // Counted before the first reading, so a write that lands beside it is read again.
    val history = remember {
        val since = ChatDb.historyChanges.value
        dk.ternedal.modelrig.ui.chat.ConversationHistory(runCatching { readList() }.getOrNull(), ChatDb.historyChanges, since)
    }
    var ioStatus by remember { mutableStateOf<String?>(null) }
    // Every stored change, whoever made it: a pull, an import, a turn, a delete or a rename; also one
    // that an earlier, closed screen began, and one before a failure halfway.
    // Followed apart from the reading: a list that cannot be read never holds a change back.
    LaunchedEffect(Unit) { history.watch() }
    LaunchedEffect(history.seen) {
        if (!history.current) history.refresh { withContext(Dispatchers.IO) { readList() } }
    }
    // U1-S3b: conversations written on the rig by another device appear here. Only while
    // the rig keeps conversations (O6); a failure keeps the pages that were stored.
    LaunchedEffect(Unit) {
        withContext(Dispatchers.IO) {
            runCatching { pull(db.syncLocal()) }
        }
        // What the rig said is deleted goes here too, also when it said so earlier or is off now.
        runCatching { db.removeDeletedOnRig() }.onSuccess { gone ->
            if (gone.isNotEmpty()) {
                if (activeConvId in gone) onActiveDeleted()
                gone.forEach(history::remove)
                ioStatus = dk.ternedal.modelrig.logic.RigDeletedText.removed(gone.size)
            }
        }.onFailure { ioStatus = dk.ternedal.modelrig.logic.RigDeletedText.NOT_REMOVED }
    }

    // Full backup of all conversations as JSON via SAF -- the user picks where
    // (Downloads, Drive, ...). This is what makes a future keystore rotation or
    // a lost phone cost nothing: conversations otherwise live ONLY in this
    // app's private SQLite. Import restores them, with a cheap exact-duplicate
    // check so re-importing the same file doesn't double everything.
    val exportLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.CreateDocument("application/json"),
    ) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        ioStatus = "eksporterer…"
        ioScope.launch {
            val res = withContext(Dispatchers.IO) {
                runCatching {
                    val root = org.json.JSONObject()
                        .put("format", "kaliv-conversations")
                        .put("version", 1)
                        .put("exported_at", System.currentTimeMillis())
                    val arr = org.json.JSONArray()
                    db.listConversations().forEach { meta ->
                        val convObj = org.json.JSONObject()
                            .put("title", meta.title)
                            .put("source", meta.source)
                            .put("model", meta.model)
                            .put("updated_at", meta.updatedAt)
                        val msgs = org.json.JSONArray()
                        db.loadMessages(meta.id).forEach { (role, content) ->
                            msgs.put(org.json.JSONObject().put("role", role).put("content", content))
                        }
                        convObj.put("messages", msgs)
                        arr.put(convObj)
                    }
                    root.put("conversations", arr)
                    context.contentResolver.openOutputStream(uri)?.use { out ->
                        out.write(root.toString(2).toByteArray())
                    } ?: throw UserFacingException("kunne ikke åbne filen til skrivning")
                    arr.length()
                }
            }
            ioStatus = res.fold({ "✓ $it samtaler eksporteret" }, { "eksport fejlede: ${safeErrorText(it, "ukendt fejl")}" })
        }
    }
    val importLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.OpenDocument(),
    ) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        ioStatus = "importerer…"
        ioScope.launch {
            val res = withContext(Dispatchers.IO) {
                runCatching {
                    val text = context.contentResolver.openInputStream(uri)?.use { it.readBytes().decodeToString() }
                        ?: throw UserFacingException("kunne ikke læse filen")
                    val root = org.json.JSONObject(text)
                    if (root.optString("format") != "kaliv-conversations") {
                        throw UserFacingException("ikke en Kaliv-samtale-eksport")
                    }
                    val arr = root.getJSONArray("conversations")
                    var imported = 0; var skipped = 0
                    // Snapshot existing convs once for the duplicate check.
                    val existing = db.listConversations()
                    for (i in 0 until arr.length()) {
                        val c = arr.getJSONObject(i)
                        val title = c.optString("title")
                        val source = c.optString("source").ifBlank { "rig" }
                        val model = c.optString("model")
                        val msgsArr = c.optJSONArray("messages") ?: org.json.JSONArray()
                        val msgs = (0 until msgsArr.length()).map {
                            val m = msgsArr.getJSONObject(it)
                            m.optString("role") to m.optString("content")
                        }
                        // Exact-duplicate check: same title+source AND identical
                        // (role, content) sequence -> skip. Cheap at personal scale.
                        val dup = existing.filter { it.title == title && it.source == source }
                            .any { db.loadMessages(it.id) == msgs }
                        if (dup) { skipped++; continue }
                        val cid = db.newConversation(source, model, title)
                        msgs.forEach { (role, content) -> db.addMessage(cid, role, content) }
                        imported++
                    }
                    imported to skipped
                }
            }
            res.onSuccess { (imp, skip) ->
                ioStatus = "✓ $imp importeret" + (if (skip > 0) " · $skip dubletter sprunget over" else "")
            }.onFailure { ioStatus = "import fejlede: ${safeErrorText(it, "ukendt fejl")}" }
        }
    }

    var renamingId by remember { mutableStateOf<Long?>(null) }
    var renameText by remember { mutableStateOf("") }
    val fmt = remember { SimpleDateFormat("d/M HH:mm", Locale.getDefault()) }
    // U5-V6c: titles match at once, the messages a moment after the typing stops.
    LaunchedEffect(history.generation) {
        history.search { words -> withContext(Dispatchers.IO) { searchMessages(words) { !isActive } } }
    }
    val visible = history.visible()

    // -- Skaerm 7-hjaelpere: preview pr. samtale + tidsmaerker + grupper -----
    var previews by remember { mutableStateOf(mapOf<Long, String>()) }
    LaunchedEffect(history.revision) {
        val snap = history.convos
        val loaded = withContext(Dispatchers.IO) {
            snap.associate { meta ->
                val last = runCatching { db.loadMessages(meta.id).lastOrNull()?.second }.getOrNull()
                meta.id to (last?.let { dk.ternedal.modelrig.ui.chat.previewFromMarkdown(it).take(90) } ?: "")
            }
        }
        previews = loaded
    }
    fun timeLabel(ts: Long): String {
        val cal = java.util.Calendar.getInstance()
        cal.set(java.util.Calendar.HOUR_OF_DAY, 0); cal.set(java.util.Calendar.MINUTE, 0)
        cal.set(java.util.Calendar.SECOND, 0); cal.set(java.util.Calendar.MILLISECOND, 0)
        val startOfToday = cal.timeInMillis
        return when {
            ts >= startOfToday -> SimpleDateFormat("HH:mm", Locale.getDefault()).format(Date(ts))
            ts >= startOfToday - 86_400_000L -> "i g\u00e5r"
            ts >= startOfToday - 6 * 86_400_000L ->
                SimpleDateFormat("EEE", Locale.getDefault()).format(Date(ts)).trimEnd('.')
            else -> fmt.format(Date(ts)).substringBefore(' ')
        }
    }
    fun rowOf(c: ChatDb.ConvMeta): dk.ternedal.modelrig.ui.chat.ConvRowUi =
        dk.ternedal.modelrig.ui.chat.ConvRowUi(
            id = c.id,
            title = c.title,
            preview = previews[c.id] ?: "",
            match = history.match(c.id),
            timeLabel = timeLabel(c.updatedAt),
            cloud = c.source == "cloud" || c.cloudAnswered,
            cloudAnswered = c.cloudAnswered,
            active = c.id == activeConvId,
            rigDeleted = c.rigDeletedAt != null,
        )
    val startOfTodayMs = remember(history.revision) {
        val cal = java.util.Calendar.getInstance()
        cal.set(java.util.Calendar.HOUR_OF_DAY, 0); cal.set(java.util.Calendar.MINUTE, 0)
        cal.set(java.util.Calendar.SECOND, 0); cal.set(java.util.Calendar.MILLISECOND, 0)
        cal.timeInMillis
    }
    var topMenu by remember { mutableStateOf(false) }
    var rowMenuFor by remember { mutableStateOf<Long?>(null) }
    // U5-V6b: the conversation "Slet" was chosen for; nothing is deleted before the answer.
    var deleting by remember {
        mutableStateOf<Pair<Long, String>?>(null)
    }
    deleting?.let { (id, body) ->
        dk.ternedal.modelrig.ui.chat.DeleteConversationDialog(
            body = body,
            onKeep = { deleting = null },
            onDelete = {
                deleting = null
                runCatching { db.deleteConversation(id) }
                    .onSuccess { removed ->
                        if (id == activeConvId) onActiveDeleted()
                        history.remove(id)
                        // At once if the rig answers; otherwise the next sync does it.
                        if (removed != null) ioScope.launch {
                            val gone = withContext(Dispatchers.IO) {
                                val token = store.token
                                dk.ternedal.modelrig.logic.ConversationSync.deletedNow(
                                    store.baseUrl?.let { dk.ternedal.modelrig.net.ConversationClient(it, token) }, removed,
                                    dk.ternedal.modelrig.logic.ConversationSync.rigKey(token),
                                )
                            }
                            if (!gone) {
                                ioStatus = dk.ternedal.modelrig.logic.DeleteConversationText.RIG_LATER
                            }
                        }
                    }
                    .onFailure { ioStatus = dk.ternedal.modelrig.logic.DeleteConversationText.FAILED }
            },
        )
    }

    Column(Modifier.fillMaxSize().background(KalivTheme.colors.background)) {
        Column(
            Modifier.fillMaxWidth()
                .windowInsetsPadding(WindowInsets.statusBars)
                .padding(horizontal = 8.dp),
        ) {
            dk.ternedal.modelrig.ui.chat.ConversationsTopBar(
                onBack = onBack,
                onNew = onNew,
                onMenu = { topMenu = true },
                menuContent = {
                    DropdownMenu(expanded = topMenu, onDismissRequest = { topMenu = false }) {
                        DropdownMenuItem(
                            text = { Text("\u2b07 Eksport\u00e9r alt", fontSize = 13.sp) },
                            onClick = {
                                topMenu = false
                                val d = SimpleDateFormat("yyyy-MM-dd", Locale.getDefault()).format(java.util.Date())
                                exportLauncher.launch("kaliv-samtaler-$d.json")
                            },
                        )
                        DropdownMenuItem(
                            text = { Text("\u2b06 Import\u00e9r", fontSize = 13.sp) },
                            onClick = { topMenu = false; importLauncher.launch(arrayOf("application/json")) },
                        )
                    }
                },
            )
            dk.ternedal.modelrig.ui.chat.ConversationsSearchField(
                query = history.typed,
                onQuery = history::type,
                modifier = Modifier.padding(horizontal = 7.dp),
            )
            ioStatus?.let {
                Text(
                    it,
                    color = if (it.startsWith("\u2713")) KalivTheme.colors.success
                    else if (it.endsWith("\u2026")) KalivTheme.colors.textMuted
                    else KalivTheme.colors.danger,
                    fontSize = 12.sp,
                    modifier = Modifier.padding(start = 9.dp, top = 6.dp),
                )
            }
            // Inline-omdoebning (aabnes fra raekkens langtryks-menu)
            renamingId?.let { rid ->
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = 7.dp, vertical = 8.dp)
                        .background(KalivTheme.colors.surface, RoundedCornerShape(KalivTokens.Radius.card))
                        .border(KalivTokens.Layout.hairline, KalivTheme.colors.hairline, RoundedCornerShape(KalivTokens.Radius.card))
                        .padding(horizontal = 12.dp, vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    androidx.compose.foundation.text.BasicTextField(
                        value = renameText, onValueChange = { renameText = it },
                        singleLine = true, modifier = Modifier.weight(1f),
                        textStyle = TextStyle(fontFamily = KalivType.Inter, fontSize = 16.sp, color = KalivTheme.colors.textHigh),
                        cursorBrush = SolidColor(KalivTheme.colors.accent),
                    )
                    TextButton(
                        enabled = renameText.isNotBlank(),
                        onClick = {
                            runCatching { db.renameConversation(rid, renameText.trim()) }
                                .onSuccess { history.rename(rid, renameText.trim().take(80)); renamingId = null }
                                .onFailure { ioStatus = dk.ternedal.modelrig.ui.chat.ConversationHistory.RENAME_FAILED }
                        },
                    ) { Text("Gem", color = if (renameText.isNotBlank()) KalivTheme.colors.signal else KalivTheme.colors.textMuted) }
                    TextButton(onClick = { renamingId = null }) { Text("\u2715", color = KalivTheme.colors.textMuted) }
                }
            }
        }
        history.notice?.let {
            Text(it, color = KalivTheme.colors.danger, fontSize = 12.sp, modifier = Modifier.padding(start = 17.dp, top = 6.dp))
        }
        if (visible.isEmpty()) {
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                Text(
                    history.emptyText,
                    color = KalivTheme.colors.textMuted, fontSize = 14.sp,
                )
            }
        } else {
            dk.ternedal.modelrig.ui.chat.ConversationsList(
                today = visible.filter { it.updatedAt >= startOfTodayMs }.map { rowOf(it) },
                earlier = visible.filter { it.updatedAt < startOfTodayMs }.map { rowOf(it) },
                onOpen = { onOpen(it) },
                onLongPress = { rowMenuFor = it },
                modifier = Modifier.weight(1f).padding(horizontal = 15.dp),
                rowMenu = { id ->
                    DropdownMenu(expanded = rowMenuFor == id, onDismissRequest = { rowMenuFor = null }) {
                        DropdownMenuItem(
                            text = { Text("\u270e Omd\u00f8b", fontSize = 13.sp) },
                            onClick = {
                                rowMenuFor = null
                                val c = history.convos.firstOrNull { it.id == id } ?: return@DropdownMenuItem
                                renamingId = id; renameText = c.title
                            },
                        )
                        DropdownMenuItem(
                            text = { Text("Del", fontSize = 13.sp) },
                            onClick = {
                                rowMenuFor = null
                                val c = history.convos.firstOrNull { it.id == id } ?: return@DropdownMenuItem
                                val md = buildString {
                                    appendLine("# ${c.title.ifBlank { "Kaliv-samtale" }}")
                                    appendLine()
                                    db.loadMessages(c.id).forEach { (role, content) ->
                                        appendLine(if (role == "user") "**Du:**" else "**Assistent:**")
                                        appendLine(content)
                                        appendLine()
                                    }
                                }
                                val intent = Intent(Intent.ACTION_SEND).apply {
                                    type = "text/plain"
                                    putExtra(Intent.EXTRA_SUBJECT, c.title.ifBlank { "Kaliv-samtale" })
                                    putExtra(Intent.EXTRA_TEXT, md)
                                }
                                context.startActivity(Intent.createChooser(intent, "Del samtale"))
                            },
                        )
                        DropdownMenuItem(
                            text = { Text("Slet", color = KalivTheme.colors.danger, fontSize = 13.sp) },
                            onClick = {
                                rowMenuFor = null
                                val c = history.convos.firstOrNull { it.id == id } ?: return@DropdownMenuItem
                                runCatching { dk.ternedal.modelrig.logic.DeleteConversationText.body(c.title, db.bindingOf(id)) }
                                    .onSuccess { body ->
                                        if (body != null) deleting = id to body
                                        else {
                                            history.remove(id)
                                            ioStatus = dk.ternedal.modelrig.logic.DeleteConversationText.ALREADY_GONE
                                        }
                                    }
                                    .onFailure { ioStatus = dk.ternedal.modelrig.logic.DeleteConversationText.FAILED }
                            },
                        )
                    }
                },
            )
        }
    }
}


/**
 * Model administration: installed models (with size + delete), currently
 * running models (VRAM usage), and pulling a new model with live progress.
 * Only meaningful against the rig — Ollama Cloud doesn't expose these
 * management endpoints, and this screen isn't shown as a cloud-mode option.
 */
@Composable
private fun SplashScreen(onDone: () -> Unit) {
    // The textured launch screen. The design guide calls for texture in the
    // splash; the OS SplashScreen API only permits a flat colour plus a centred
    // icon, so the texture is drawn here, in Compose, over the brand ground the
    // OS splash already faded in. Shown briefly, then hands off to the app.
    val dark = KalivTheme.colors.isDark
    LaunchedEffect(Unit) {
        delay(900)
        onDone()
    }
    Box(Modifier.fillMaxSize().background(KalivTheme.colors.background)) {
        // full-bleed brand texture, dimmed so the mark stays legible
        Image(
            painter = painterResource(
                if (dark) R.drawable.kaliv_splash_texture_dark
                else R.drawable.kaliv_splash_texture_light,
            ),
            contentDescription = null,
            contentScale = ContentScale.Crop,
            alpha = if (dark) 0.55f else 0.40f,
            modifier = Modifier.fillMaxSize(),
        )
        Column(
            Modifier.fillMaxSize().padding(32.dp),
            verticalArrangement = Arrangement.Center,
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Image(
                painter = painterResource(R.drawable.ic_launcher_foreground),
                contentDescription = null,
                modifier = Modifier.size(160.dp),
            )
            Text(
                "KALIV",
                fontFamily = androidx.compose.ui.text.font.FontFamily.Serif,
                fontSize = 34.sp, fontWeight = FontWeight.Bold,
                color = KalivTheme.colors.textHigh, letterSpacing = 10.sp,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                "Lokal intelligens. Privat.",
                color = KalivTheme.colors.textMuted, fontSize = 16.sp, letterSpacing = 1.sp,
            )
        }
    }
}

@Composable
private fun KnowledgeScreen(store: TokenStore, onBack: () -> Unit) {
    // "Knowledge" as its own section (design guide navigation list). Shows the
    // rig's RAG sources -- the documents Kaliv can draw on -- and adds to them
    // with the same ingest contract the chat composer uses.
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var details by remember { mutableStateOf<List<ModelRigClient.RagSource>>(emptyList()) }
    val sources = details.map { it.name }
    var loading by remember { mutableStateOf(true) }
    var status by remember { mutableStateOf<String?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var deleting by remember { mutableStateOf<ModelRigClient.RagSource?>(null) }

    fun refresh() {
        loading = true
        scope.launch {
            val r = withContext(Dispatchers.IO) {
                runCatching { ModelRigClient(store.baseUrl ?: "", store.token).listRagSourceDetails() }
            }
            loading = false
            details = r.getOrDefault(emptyList())
            error = r.exceptionOrNull()?.let { friendlyError(it) }
        }
    }
    LaunchedEffect(Unit) { refresh() }

    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        status = "Læser fil…"; error = null
        scope.launch {
            val r = withContext(Dispatchers.IO) {
                runCatching {
                    val resolver = context.contentResolver
                    var name = uri.lastPathSegment ?: "dokument"
                    resolver.query(uri, null, null, null, null)?.use { c ->
                        val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                        if (idx >= 0 && c.moveToFirst()) name = c.getString(idx)
                    }
                    val mime = resolver.getType(uri) ?: ""
                    val lower = name.lowercase()
                    val bytes = resolver.openInputStream(uri)?.use { it.readBytes() }
                        ?: throw UserFacingException("kunne ikke læse filen")
                    if (bytes.isEmpty()) throw UserFacingException("filen er tom")
                    val client = ModelRigClient(store.baseUrl ?: "", store.token)
                    when {
                        mime == "application/pdf" || lower.endsWith(".pdf") -> name to client.ingestPdf(name, bytes)
                        lower.endsWith(".docx") -> name to client.ingestDocx(name, bytes)
                        lower.endsWith(".pptx") -> name to client.ingestPptx(name, bytes)
                        lower.endsWith(".html") || lower.endsWith(".htm") -> name to client.ingestHtml(name, bytes)
                        else -> name to client.ingestText(name, bytes.toString(Charsets.UTF_8))
                    }
                }
            }
            r.onSuccess { (name, res) -> status = "Ingesteret: $name (${res.chunksAdded} chunks)"; refresh() }
            r.onFailure { status = null; error = friendlyError(it) }
        }
    }

    Column(Modifier.fillMaxSize().background(KalivTheme.colors.background)) {
        Column(Modifier.fillMaxWidth().windowInsetsPadding(WindowInsets.statusBars).padding(horizontal = 8.dp)) {
            dk.ternedal.modelrig.ui.chat.ConversationsTopBar(
                title = "Viden",
                onBack = onBack,
                onNew = { pick.launch(arrayOf("*/*")) },
            )
            dk.ternedal.modelrig.ui.chat.KnowledgeIntroNote(Modifier.padding(bottom = 15.dp))
        }
        status?.let {
            Text(it, color = KalivTheme.colors.signal, fontSize = 14.sp,
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
        }
        error?.let {
            Text(it, color = KalivTheme.colors.danger, fontSize = 14.sp,
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
        }
        when {
            loading -> Text("Henter\u2026", color = KalivTheme.colors.textMuted, fontSize = 16.sp,
                modifier = Modifier.padding(20.dp))
            sources.isEmpty() -> Column(Modifier.weight(1f).fillMaxWidth().padding(32.dp),
                horizontalAlignment = Alignment.CenterHorizontally) {
                Text("Ingen dokumenter endnu.", color = KalivTheme.colors.textHigh, fontSize = 16.sp)
                Spacer(Modifier.height(6.dp))
                Text("Tilf\u00f8j PDF, DOCX, PPTX, HTML eller tekst, s\u00e5 kan Kaliv tr\u00e6kke p\u00e5 dem.",
                    color = KalivTheme.colors.textMuted, fontSize = 16.sp,
                    textAlign = androidx.compose.ui.text.style.TextAlign.Center)
                Spacer(Modifier.height(20.dp))
                dk.ternedal.modelrig.ui.chat.KnowledgeList(
                    docs = emptyList(),
                    onAdd = { pick.launch(arrayOf("*/*")) },
                )
            }
            else -> dk.ternedal.modelrig.ui.chat.KnowledgeList(
                docs = details.map {
                    dk.ternedal.modelrig.ui.chat.KnowledgeDocUi(
                        name = it.name,
                        badge = dk.ternedal.modelrig.ui.chat.knowledgeBadgeFor(it.name),
                        statsLine = dk.ternedal.modelrig.ui.chat.knowledgeStatsLine(it.chunks, it.lastIngestedAt),
                        enabled = it.enabled,
                    )
                },
                onAdd = { pick.launch(arrayOf("*/*")) },
                onDelete = { doc -> deleting = details.firstOrNull { it.name == doc.name } },
                onToggle = { doc, want ->
                    val base = store.baseUrl
                    val tok = store.token
                    if (base != null && tok != null) {
                        scope.launch {
                            val res = withContext(Dispatchers.IO) {
                                runCatching { ModelRigClient(base, tok).setRagSourceEnabled(doc.name, want) }
                            }
                            res.onSuccess { actual ->
                                // RIGGENS svar vinder — ikke det vi håbede på.
                                details = details.map { d ->
                                    if (d.name == doc.name) d.copy(enabled = actual) else d
                                }
                                status = if (actual) "\u201c${doc.name}\u201d bruges igen"
                                         else "\u201c${doc.name}\u201d bruges ikke l\u00e6ngere \u2014 teksten er der stadig"
                            }.onFailure { error = "Kunne ikke \u00e6ndre kilden." }
                        }
                    }
                },
                modifier = Modifier.weight(1f).padding(horizontal = 17.dp),
            )
        }
        deleting?.let { target ->
            dk.ternedal.modelrig.ui.chat.KnowledgeDeleteConfirm(
                name = target.name,
                chunks = target.chunks,
                busy = loading,
                onConfirm = {
                    scope.launch {
                        val r = withContext(Dispatchers.IO) {
                            runCatching {
                                ModelRigClient(store.baseUrl ?: "", store.token).deleteRagSource(target.name)
                            }
                        }
                        deleting = null
                        r.onSuccess { removed ->
                            status = "Fjernet \u00b7 $removed udsnit slettet"
                            error = null
                            refresh()
                        }.onFailure { error = friendlyError(it) }
                    }
                },
                onCancel = { deleting = null },
                modifier = Modifier.padding(horizontal = 17.dp, vertical = 8.dp),
            )
        }
        if (details.isNotEmpty()) {
            dk.ternedal.modelrig.ui.chat.KnowledgeCorpusFooter(
                sourceCount = details.size,
                chunkCount = details.sumOf { it.chunks },
                modifier = Modifier.padding(horizontal = 17.dp, vertical = 6.dp),
            )
        }
        dk.ternedal.modelrig.ui.chat.KnowledgeFooterNote(
            Modifier.padding(horizontal = 17.dp, vertical = 10.dp),
        )
    }
}


@Composable
private fun AuditScreen(store: TokenStore, onBack: () -> Unit) {
    val scope = rememberCoroutineScope()
    var rows by remember { mutableStateOf<List<dk.ternedal.modelrig.net.AuditEntry>>(emptyList()) }
    var error by remember { mutableStateOf<String?>(null) }
    var loading by remember { mutableStateOf(true) }
    var filter by remember { mutableStateOf<String?>(null) }  // null = alle
    var filterMenu by remember { mutableStateOf(false) }

    fun refresh() {
        loading = true; error = null
        scope.launch {
            val r = withContext(Dispatchers.IO) {
                runCatching { ModelRigClient(store.baseUrl ?: "", store.token).toolsAudit(100) }
            }
            rows = r.getOrDefault(emptyList())
            error = r.exceptionOrNull()?.let { friendlyError(it) }
            loading = false
        }
    }
    LaunchedEffect(Unit) { refresh() }

    fun parseTs(ts: String): Long =
        runCatching { java.time.OffsetDateTime.parse(ts).toInstant().toEpochMilli() }
            .getOrElse {
                runCatching {
                    java.time.LocalDateTime.parse(ts.replace(" ", "T"))
                        .atZone(java.time.ZoneId.systemDefault()).toInstant().toEpochMilli()
                }.getOrElse { 0L }
            }
    fun badgeFor(outcome: String): Pair<String, dk.ternedal.modelrig.ui.chat.AuditBadgeKind> = when (outcome) {
        "executed" -> "Udf\u00f8rt" to dk.ternedal.modelrig.ui.chat.AuditBadgeKind.Ok
        "denied" -> "Afvist" to dk.ternedal.modelrig.ui.chat.AuditBadgeKind.Warn
        "blocked" -> "Blokeret" to dk.ternedal.modelrig.ui.chat.AuditBadgeKind.Warn
        "expired" -> "Udl\u00f8bet" to dk.ternedal.modelrig.ui.chat.AuditBadgeKind.Warn
        "error" -> "Fejl" to dk.ternedal.modelrig.ui.chat.AuditBadgeKind.Error
        else -> outcome to dk.ternedal.modelrig.ui.chat.AuditBadgeKind.Neutral
    }
    fun rowOf(e: dk.ternedal.modelrig.net.AuditEntry): dk.ternedal.modelrig.ui.chat.AuditRowUi {
        val ms = parseTs(e.ts)
        val time = if (ms > 0L) SimpleDateFormat("HH:mm", Locale.getDefault()).format(Date(ms)) else e.ts
        val (b, k) = badgeFor(e.outcome)
        return dk.ternedal.modelrig.ui.chat.AuditRowUi(
            title = e.summary.ifBlank { e.tool },
            sub = buildString {
                append("V\u00e6rkt\u00f8j: ${e.tool} \u00b7 $time")
                if (e.risk.isNotBlank()) append(" \u00b7 ${e.risk}")
            },
            badge = b,
            kind = k,
            cloud = e.origin == "cloud",
            tool = e.tool,
        )
    }

    val startOfToday = remember {
        val cal = java.util.Calendar.getInstance()
        cal.set(java.util.Calendar.HOUR_OF_DAY, 0); cal.set(java.util.Calendar.MINUTE, 0)
        cal.set(java.util.Calendar.SECOND, 0); cal.set(java.util.Calendar.MILLISECOND, 0)
        cal.timeInMillis
    }
    val visible = rows.filter { e ->
        when (filter) {
            "ok" -> e.outcome == "executed"
            "warn" -> e.outcome in setOf("denied", "blocked", "expired")
            "error" -> e.outcome == "error"
            else -> true
        }
    }

    Column(Modifier.fillMaxSize().background(KalivTheme.colors.background)) {
        Column(Modifier.fillMaxWidth().windowInsetsPadding(WindowInsets.statusBars).padding(horizontal = 8.dp)) {
            dk.ternedal.modelrig.ui.chat.ConversationsTopBar(
                title = "Handlingslog",
                onBack = onBack,
                onMenu = { filterMenu = true },
                menuIcon = R.drawable.ic_kaliv_filter,
                menuContent = {
                    DropdownMenu(expanded = filterMenu, onDismissRequest = { filterMenu = false }) {
                        listOf(
                            null to "Alle",
                            "ok" to "Udf\u00f8rt",
                            "warn" to "Afvist / blokeret / udl\u00f8bet",
                            "error" to "Fejl",
                        ).forEach { (key, label) ->
                            DropdownMenuItem(
                                text = { Text(if (filter == key) "\u2713 $label" else label, fontSize = 13.sp) },
                                onClick = { filter = key; filterMenu = false },
                            )
                        }
                    }
                },
            )
            dk.ternedal.modelrig.ui.chat.KnowledgeIntroNote(
                Modifier.padding(bottom = 13.dp),
                text = "Alt hvad v\u00e6rkt\u00f8jer og agent udf\u00f8rer, logges her. Kun p\u00e5 din rig.",
            )
        }
        error?.let {
            Text(it, color = KalivTheme.colors.danger, fontSize = 14.sp,
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
        }
        when {
            loading -> Text("Henter\u2026", color = KalivTheme.colors.textMuted, fontSize = 16.sp,
                modifier = Modifier.padding(20.dp))
            visible.isEmpty() -> Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                Text(
                    if (rows.isEmpty()) "Ingen handlinger registreret endnu"
                    else "Ingen handlinger matcher filtret",
                    color = KalivTheme.colors.textMuted, fontSize = 14.sp,
                )
            }
            else -> dk.ternedal.modelrig.ui.chat.AuditGroupedList(
                today = visible.filter { parseTs(it.ts) >= startOfToday }.map { rowOf(it) },
                earlier = visible.filter { parseTs(it.ts) < startOfToday }.map { rowOf(it) },
                modifier = Modifier.weight(1f).padding(horizontal = 20.dp),
            )
        }
        Spacer(Modifier.windowInsetsPadding(WindowInsets.navigationBars))
    }
}

@Composable
private fun ModelsScreen(store: TokenStore, onBack: () -> Unit) {
    val scope = rememberCoroutineScope()
    val client = remember { ModelRigClient(store.baseUrl ?: "", store.token) }

    var installed by remember { mutableStateOf<List<ModelRigClient.ModelInfo>>(emptyList()) }
    var running by remember { mutableStateOf<List<ModelRigClient.RunningModel>>(emptyList()) }
    var loadError by remember { mutableStateOf<String?>(null) }
    var loading by remember { mutableStateOf(false) }

    var pullName by remember { mutableStateOf("") }
    var pulling by remember { mutableStateOf(false) }
    var pullStatus by remember { mutableStateOf<String?>(null) }
    var pullError by remember { mutableStateOf<String?>(null) }

    var confirmDelete by remember { mutableStateOf<String?>(null) }

    fun refresh() {
        loading = true; loadError = null
        scope.launch {
            val res = withContext(Dispatchers.IO) {
                runCatching { client.listModelsDetailed() to client.listRunningModels() }
            }
            res.onSuccess { (i, r) -> installed = i; running = r }
                .onFailure { loadError = safeErrorText(it, "Kunne ikke hente modeller.") }
            loading = false
        }
    }
    LaunchedEffect(Unit) { refresh() }

    var pullDone by remember { mutableStateOf(0L) }
    var pullTotal by remember { mutableStateOf(0L) }
    var showPull by remember { mutableStateOf(false) }
    var rowMenuFor by remember { mutableStateOf<String?>(null) }

    Column(Modifier.fillMaxSize().background(KalivTheme.colors.background)) {
        Column(Modifier.fillMaxWidth().windowInsetsPadding(WindowInsets.statusBars).padding(horizontal = 8.dp)) {
            dk.ternedal.modelrig.ui.chat.ConversationsTopBar(
                title = "Modeller",
                onBack = onBack,
                onNew = { showPull = true },
            )
            val vramInUse = running.sumOf { it.sizeVramBytes }
            dk.ternedal.modelrig.ui.chat.ModelsVramLine(
                text = if (vramInUse > 0)
                    "Din rig \u00b7 %.1f GB VRAM i brug".format(vramInUse / 1_000_000_000.0)
                else "Din rig \u00b7 ingen modeller i hukommelsen",
                onReload = { refresh() },
                modifier = Modifier.padding(bottom = 13.dp),
            )
        }

        if (!store.hasRig) {
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                Text("Kr\u00e6ver rig-forbindelse", color = KalivTheme.colors.textMuted, fontSize = 14.sp)
            }
        } else {
            loadError?.let {
                Text("Fejl: ${friendlyError(it)}", color = KalivTheme.colors.danger, fontSize = 13.sp,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
            }
            pullError?.let {
                Text("Fejl: ${friendlyError(it)}", color = KalivTheme.colors.danger, fontSize = 13.sp,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
            }
            pullStatus?.let {
                if (!pulling) Text(it, color = KalivTheme.colors.signal, fontSize = 13.sp,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
            }
            if (showPull && !pulling) {
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = 17.dp, vertical = 6.dp)
                        .background(KalivTheme.colors.surface, RoundedCornerShape(KalivTokens.Radius.card))
                        .border(KalivTokens.Layout.hairline, KalivTheme.colors.hairline, RoundedCornerShape(KalivTokens.Radius.card))
                        .padding(horizontal = 15.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    BasicTextField(
                        value = pullName, onValueChange = { pullName = it },
                        singleLine = true, modifier = Modifier.weight(1f),
                        textStyle = TextStyle(fontFamily = KalivType.Inter, fontSize = 16.sp, color = KalivTheme.colors.textHigh),
                        cursorBrush = SolidColor(KalivTheme.colors.accent),
                        decorationBox = { inner ->
                            if (pullName.isEmpty()) Text("fx llama3.2:3b",
                                style = TextStyle(fontFamily = KalivType.Inter, fontSize = 16.sp),
                                color = KalivTheme.colors.faint)
                            inner()
                        },
                    )
                    TextButton(
                        enabled = pullName.isNotBlank(),
                        onClick = {
                            val name = pullName.trim()
                            pulling = true; pullError = null; pullStatus = null
                            pullDone = 0L; pullTotal = 0L
                            scope.launch {
                                val err = withContext(Dispatchers.IO) {
                                    runCatching {
                                        client.pullModel(name) { _, completed, total ->
                                            scope.launch { pullDone = completed; pullTotal = total }
                                        }
                                    }.exceptionOrNull()
                                }
                                pulling = false
                                if (err != null) { pullError = safeErrorText(err, "Pull fejlede.") }
                                else {
                                    pullStatus = "F\u00e6rdig og verificeret: $name"
                                    pullName = ""; showPull = false
                                    refresh()
                                }
                            }
                        },
                    ) { Text("Hent", color = if (pullName.isNotBlank()) KalivTheme.colors.signal else KalivTheme.colors.textMuted) }
                }
            }
            androidx.compose.foundation.lazy.LazyColumn(
                Modifier.weight(1f).padding(horizontal = 17.dp),
                verticalArrangement = Arrangement.spacedBy(11.dp),
            ) {
                if (pulling) {
                    item {
                        dk.ternedal.modelrig.ui.chat.PullProgressCard(
                            name = pullName.trim().ifEmpty { "model" },
                            progressText = if (pullTotal > 0)
                                "Henter \u00b7 %.1f af %.1f GB".format(pullDone / 1e9, pullTotal / 1e9)
                            else "Henter \u2026",
                            fraction = if (pullTotal > 0) pullDone.toFloat() / pullTotal else 0f,
                        )
                    }
                }
                items(installed.size, key = { installed[it].name }) { i ->
                    val m = installed[i]
                    val loadedVram = running.firstOrNull { it.name == m.name }?.sizeVramBytes
                    androidx.compose.foundation.layout.Box {
                        dk.ternedal.modelrig.ui.chat.InstalledModelCard(
                            m = dk.ternedal.modelrig.ui.chat.InstalledModelUi(
                                name = m.name,
                                standard = m.name == store.model,
                                loaded = loadedVram != null,
                                metaLabel = buildString {
                                    append("%.1f GB".format(m.sizeBytes / 1e9))
                                    val p = dk.ternedal.modelrig.ui.chat.paramsLabelFor(m.name)
                                    if (p.isNotEmpty()) append(" \u00b7 $p")
                                    if (loadedVram != null) append(" \u00b7 %.1f GB VRAM".format(loadedVram / 1e9))
                                },
                            ),
                            onLongPress = { rowMenuFor = m.name },
                        )
                        DropdownMenu(expanded = rowMenuFor == m.name, onDismissRequest = { rowMenuFor = null }) {
                            if (m.name != store.model) {
                                DropdownMenuItem(
                                    text = { Text("S\u00e6t som standard", fontSize = 13.sp) },
                                    onClick = { rowMenuFor = null; store.model = m.name },
                                )
                            }
                            DropdownMenuItem(
                                text = { Text("Slet", color = KalivTheme.colors.danger, fontSize = 13.sp) },
                                onClick = { rowMenuFor = null; confirmDelete = m.name },
                            )
                        }
                    }
                }
                item {
                    dk.ternedal.modelrig.ui.chat.KalivOutlineActionCard("Hent ny model", { showPull = true })
                }
            }
        }
        Spacer(Modifier.windowInsetsPadding(WindowInsets.navigationBars))
    }

    confirmDelete?.let { name ->
        AlertDialog(
            onDismissRequest = { confirmDelete = null },
            title = { Text("Slet $name?") },
            text = { Text("Dette kan ikke fortrydes \u2014 modellen skal hentes igen for at bruges.", fontSize = 13.sp) },
            confirmButton = {
                TextButton(onClick = {
                    confirmDelete = null
                    scope.launch {
                        val err = withContext(Dispatchers.IO) { runCatching { client.deleteModel(name) }.exceptionOrNull() }
                        if (err == null) refresh() else loadError = safeErrorText(err, "Handlingen fejlede.")
                    }
                }) { Text("Slet", color = KalivTheme.colors.danger) }
            },
            dismissButton = { TextButton(onClick = { confirmDelete = null }) { Text("Annull\u00e9r", color = KalivTheme.colors.textMuted) } },
        )
    }
}


/**
 * Fullscreen cloud model picker -- replaces the old cramped dropdown that
 * couldn't scroll a 20+ model list. Same shape as ModelsScreen (top bar +
 * back). The currently-selected default is pinned at the top with a check;
 * the rest are listed alphabetically below a search field that filters as you
 * type. Picking one persists it as store.cloudModel (the default used on every
 * open) and returns to chat. Auto-loads the list on entry if empty.
 */
@Composable
private fun CloudModelPickerScreen(store: TokenStore, forVoice: Boolean = false, onPicked: () -> Unit, onBack: () -> Unit) {
    val scope = rememberCoroutineScope()
    var models by remember { mutableStateOf(listOf<String>()) }
    var query by remember { mutableStateOf("") }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val selected = if (forVoice) store.voiceCloudModel else store.cloudModel

    fun reload() {
        val key = store.cloudKey
        if (key == null) {
            error = "Ingen API-nøgle sat. Gem en nøgle i ☁-menuen (ollama.com/settings/keys) først."
            return
        }
        loading = true; error = null
        scope.launch {
            val res = withContext(Dispatchers.IO) { runCatching { CloudClient(key).listModels() } }
            res.onSuccess {
                models = it.sorted(); loading = false
                if (it.isEmpty()) error = "Nøglen virker, men kontoen viser ingen cloud-modeller. Skriv modelnavnet manuelt (fx gpt-oss:120b) i ☁-menuen."
            }.onFailure { error = friendlyError(it); loading = false }
        }
    }
    LaunchedEffect(Unit) { if (models.isEmpty()) reload() }

    val shown = remember(models, query) {
        val others = models.filter { it != selected }
        (if (query.isBlank()) others else others.filter { it.contains(query, ignoreCase = true) })
    }

    Column(Modifier.fillMaxSize()) {
        Surface(color = KalivTheme.colors.surface, tonalElevation = 2.dp) {
            Column(
                Modifier.fillMaxWidth().windowInsetsPadding(WindowInsets.statusBars)
                    .padding(horizontal = 8.dp, vertical = 8.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextButton(onClick = onBack) { Text("←", color = KalivTheme.colors.textHigh, fontSize = 18.sp) }
                    Text(if (forVoice) "Cloud-model til tale" else "Vælg cloud-model", fontSize = 18.sp, fontWeight = FontWeight.Bold, color = KalivTheme.colors.textHigh)
                    Spacer(Modifier.weight(1f))
                    TextButton(onClick = { reload() }) { Text("↻", color = KalivTheme.colors.signal, fontSize = 16.sp) }
                }
                OutlinedTextField(
                    value = query, onValueChange = { query = it },
                    placeholder = { Text("Søg i modeller…", fontSize = 13.sp) },
                    singleLine = true, modifier = Modifier.fillMaxWidth().padding(top = 4.dp),
                )
            }
        }
        error?.let { Text(it, color = KalivTheme.colors.danger, fontSize = 12.sp, modifier = Modifier.padding(12.dp)) }
        if (loading && models.isEmpty()) {
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                Text("Henter modeller…", color = KalivTheme.colors.textMuted, fontSize = 14.sp)
            }
        } else {
            LazyColumn(Modifier.weight(1f).fillMaxWidth(), contentPadding = PaddingValues(vertical = 8.dp)) {
                // pinned selected/default
                item {
                    Text("Nuværende standard", color = KalivTheme.colors.textMuted, fontSize = 11.sp,
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
                    Row(
                        Modifier.fillMaxWidth().clickable { onBack() }
                            .padding(horizontal = 16.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text("✓", color = KalivTheme.colors.signal, fontSize = 15.sp, modifier = Modifier.width(24.dp))
                        Text(selected, color = KalivTheme.colors.signal, fontWeight = FontWeight.Bold, fontSize = 15.sp)
                    }
                    if (shown.isNotEmpty()) {
                        HorizontalDivider()
                        Text("Alle modeller", color = KalivTheme.colors.textMuted, fontSize = 11.sp,
                            modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
                    }
                }
                items(shown, key = { it }) { m ->
                    Row(
                        Modifier.fillMaxWidth()
                            .clickable { if (forVoice) store.voiceCloudModel = m else store.cloudModel = m; onPicked() }
                            .padding(horizontal = 16.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Spacer(Modifier.width(24.dp))
                        Text(m, color = KalivTheme.colors.textHigh, fontSize = 15.sp)
                    }
                }
                if (shown.isEmpty() && query.isNotBlank()) {
                    item {
                        Text("Ingen match på \"$query\"", color = KalivTheme.colors.textMuted, fontSize = 14.sp,
                            modifier = Modifier.padding(16.dp))
                    }
                }
            }
        }
        Spacer(Modifier.windowInsetsPadding(WindowInsets.navigationBars))
    }
}

@Composable
private fun SourceBadge(mode: String) {
    val (label, color, onColor) = when (mode) {
        "cloud" -> Triple("☁ Cloud", KalivTheme.colors.amber, KalivTheme.colors.onSignal)
        "rag" -> Triple("⌕ RAG", KalivTheme.colors.signal, KalivTheme.colors.onSignal)
        else -> Triple("◈ Rig", KalivTheme.colors.signal, KalivTheme.colors.onSignal)
    }
    Surface(shape = RoundedCornerShape(999.dp), color = color) {
        Text(
            label, color = onColor,
            fontSize = 11.sp, fontWeight = FontWeight.SemiBold,
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp),
        )
    }
}

@Composable
private fun Field(label: String, value: String, onChange: (String) -> Unit) {
    OutlinedTextField(
        value = value, onValueChange = onChange,
        label = { Text(label, fontSize = 12.sp) },
        singleLine = true, modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp),
    )
}
