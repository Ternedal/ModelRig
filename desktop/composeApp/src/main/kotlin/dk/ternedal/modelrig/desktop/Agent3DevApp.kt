package dk.ternedal.modelrig.desktop

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import dk.ternedal.modelrig.desktop.net.Agent3Client
import dk.ternedal.modelrig.desktop.net.Agent3PlanPreview
import dk.ternedal.modelrig.desktop.net.Agent3Run
import dk.ternedal.modelrig.desktop.net.Agent3Step
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Developer-only Agent 3.0 UI. MainKt renders this only with `--agent3`.
 * The ordinary desktop App() and its routing are not touched.
 */
@Composable
fun Agent3DevApp() {
    val db = remember { DesktopChatDb() }
    fun setting(key: String, env: String?, default: String): String =
        System.getenv(env ?: "")?.takeIf { it.isNotBlank() }
            ?: db.getSetting(key) ?: default

    var darkMode by remember { mutableStateOf(db.getSetting("darkMode") != "false") }
    KalivTheme(dark = darkMode) {
        val scope = rememberCoroutineScope()
        var baseUrl by remember {
            mutableStateOf(
                System.getenv("MODELRIG_AGENT3_URL")?.takeIf { it.isNotBlank() }
                    ?: setting("localUrl", "MODELRIG_LOCAL_URL", "http://127.0.0.1:8080")
            )
        }
        var token by remember { mutableStateOf(setting("deviceToken", "MODELRIG_TOKEN", "")) }
        var message by remember { mutableStateOf("") }
        var useMemory by remember { mutableStateOf(false) }
        var memorySubjects by remember { mutableStateOf("") }
        var preview by remember { mutableStateOf<Agent3PlanPreview?>(null) }
        var previewConnection by remember { mutableStateOf<Agent3DevConnectionBinding?>(null) }
        var previewIntent by remember { mutableStateOf<Agent3DevPreviewIntent?>(null) }
        var previewDeadlineMillis by remember { mutableStateOf<Long?>(null) }
        var previewExpired by remember { mutableStateOf(false) }
        var run by remember { mutableStateOf<Agent3Run?>(null) }
        var runConnection by remember { mutableStateOf<Agent3DevConnectionBinding?>(null) }
        var consumedConfirmation by remember { mutableStateOf<Agent3ConfirmationAuthority?>(null) }
        var busy by remember { mutableStateOf(false) }
        var error by remember { mutableStateOf<String?>(null) }

        fun currentConnection(): Agent3DevConnectionBinding {
            require(baseUrl.isNotBlank()) { "Base-URL mangler" }
            require(token.isNotBlank()) { "Device-token mangler" }
            return requireNotNull(Agent3DevConnectionBinding.capture(baseUrl, token)) {
                "Forbindelsen er ugyldig"
            }
        }

        fun client(connection: Agent3DevConnectionBinding): Agent3Client =
            Agent3Client(connection.baseUrl, connection.token)

        fun currentIntent(): Agent3DevPreviewIntent? =
            Agent3DevPreviewIntent.capture(message, useMemory, memorySubjects)

        fun clearPreviewAuthority() {
            preview = null
            previewConnection = null
            previewIntent = null
            previewDeadlineMillis = null
            previewExpired = false
        }

        fun previewPlan() {
            val intent = currentIntent() ?: return
            val currentRun = run
            if (!Agent3DevInteractionPolicy.canPreview(
                    message = intent.message,
                    busy = busy,
                    runState = currentRun?.state,
                    activeToolState = currentRun?.termination?.activeTool?.state,
                    activeToolRequestState = currentRun?.termination?.activeTool?.requestState,
                )
            ) return
            val connection = runCatching { currentConnection() }
                .getOrElse {
                    error = desktopSafeErrorText(it, "Forbindelsen er ugyldig")
                    return
                }
            val requestStartedAtMillis = System.nanoTime() / 1_000_000L
            busy = true
            error = null
            scope.launch {
                val result = withContext(Dispatchers.IO) {
                    runCatching {
                        client(connection).previewPlan(
                            message = intent.message,
                            mode = "rig",
                            useMemory = intent.useMemory,
                            memorySubjects = intent.memorySubjects,
                        )
                    }
                }
                busy = false
                result.onSuccess { planned ->
                    if (!Agent3DevInteractionPolicy.canPublishPreview(intent, currentIntent())) {
                        return@onSuccess
                    }
                    // Replace terminal history only after the exact reviewed intent
                    // succeeded. Failure or stale publication keeps prior truth visible.
                    run = null
                    runConnection = null
                    val deadline = Agent3TaskUiPolicy.previewDeadlineMillis(
                        requestStartedAtMillis,
                        planned.expiresInSeconds,
                    )
                    preview = planned
                    previewConnection = connection
                    previewIntent = intent
                    previewDeadlineMillis = deadline
                    previewExpired = !Agent3TaskUiPolicy.isPreviewFresh(
                        deadline,
                        System.nanoTime() / 1_000_000L,
                    )
                }.onFailure { error = desktopSafeErrorText(it, "Planlægning fejlede") }
            }
        }

        fun startPlan() {
            val current = preview ?: return
            val boundConnection = previewConnection
            val boundIntent = previewIntent
            val currentConnection = Agent3DevConnectionBinding.capture(baseUrl, token)
            val currentIntent = currentIntent()
            val nowMillis = System.nanoTime() / 1_000_000L
            val previewFresh = Agent3TaskUiPolicy.isPreviewFresh(previewDeadlineMillis, nowMillis)
            if (!previewFresh) previewExpired = true
            if (!Agent3DevInteractionPolicy.canStart(
                    planId = current.planId,
                    planSize = current.plan.size,
                    capabilityAllowed = current.capabilityReceipt?.allowed,
                    previewFresh = previewFresh,
                    busy = busy,
                    hasRun = run != null,
                    currentConnection = currentConnection,
                    previewConnection = boundConnection,
                    currentIntent = currentIntent,
                    previewIntent = boundIntent,
                )
            ) return
            val id = current.planId ?: return
            val connection = boundConnection ?: return
            busy = true
            error = null
            clearPreviewAuthority()
            scope.launch {
                val result = withContext(Dispatchers.IO) {
                    runCatching { client(connection).startPlan(id) }
                }
                busy = false
                result.onSuccess { started ->
                    run = started
                    runConnection = connection
                }.onFailure {
                    val detail = desktopSafeErrorText(it, "Planen kunne ikke startes")
                    error = "$detail. Plan-preview-authority er forbrugt lokalt; lav et nyt preview før nyt forsøg."
                }
            }
        }

        fun refreshRun() {
            val id = run?.id ?: return
            val connection = runConnection ?: return
            if (busy) return
            busy = true
            error = null
            scope.launch {
                val result = withContext(Dispatchers.IO) {
                    runCatching { client(connection).getRun(id) }
                }
                busy = false
                result.onSuccess { run = it }
                    .onFailure { error = desktopSafeErrorText(it, "Run-status kunne ikke hentes") }
            }
        }

        fun decide(approve: Boolean) {
            val current = run ?: return
            val connection = runConnection ?: return
            val step = current.steps.getOrNull(current.currentStep) ?: return
            val stepId = step.id ?: return
            val digest = step.confirmationDigest ?: return
            val authority = Agent3ConfirmationAuthority.capture(current.id, stepId, digest) ?: return
            val confirmationConsumed = isAgent3ConfirmationAuthorityConsumed(authority, consumedConfirmation)
            if (!Agent3DevInteractionPolicy.canDecide(
                    confirmationDigest = digest,
                    confirmationExpiresAt = step.confirmationExpiresAt,
                    runState = current.state,
                    stepState = step.state,
                    busy = busy,
                    nowEpochSeconds = System.currentTimeMillis() / 1000.0,
                    confirmationConsumed = confirmationConsumed,
                )
            ) return
            busy = true
            error = null
            consumedConfirmation = authority
            scope.launch {
                val result = withContext(Dispatchers.IO) {
                    runCatching { client(connection).confirm(current.id, stepId, digest, approve) }
                }
                busy = false
                result.onSuccess { run = it }
                    .onFailure {
                        val detail = desktopSafeErrorText(it, "Godkendelsen fejlede")
                        error = "$detail. Beslutningen kan allerede være gennemført på serveren; den gamle godkendelse genbruges ikke. Opdatér run-status."
                    }
            }
        }

        fun stopPlan() {
            val current = run ?: return
            val connection = runConnection ?: return
            if (!Agent3DevInteractionPolicy.canStopPlan(
                    runState = current.state,
                    planCanRequest = current.termination?.plan?.canRequest,
                    busy = busy,
                )
            ) return
            busy = true
            error = null
            scope.launch {
                val result = withContext(Dispatchers.IO) {
                    runCatching { client(connection).cancel(current.id) }
                }
                busy = false
                result.onSuccess { run = it }
                    .onFailure {
                        val detail = desktopSafeErrorText(it, "Stop-kaldet gav ikke et autoritativt svar")
                        error = "$detail. Stop-resultatet er ukendt; serveren kan allerede have stoppet planen. Opdatér run-status før du konkluderer eller prøver igen."
                    }
            }
        }

        LaunchedEffect(preview?.planId, previewDeadlineMillis) {
            val planId = preview?.planId ?: return@LaunchedEffect
            val deadline = previewDeadlineMillis
            if (deadline == null) {
                previewExpired = true
                return@LaunchedEffect
            }
            val remaining = deadline - (System.nanoTime() / 1_000_000L)
            if (remaining > 0L) delay(remaining)
            if (preview?.planId == planId && Agent3TaskUiPolicy.isPreviewExpired(
                    deadline,
                    System.nanoTime() / 1_000_000L,
                )
            ) {
                previewExpired = true
            }
        }

        Column(
            Modifier
                .fillMaxSize()
                .background(KalivTheme.colors.Graphite)
                .padding(20.dp)
                .verticalScroll(rememberScrollState()),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(
                        "Agent 3.0",
                        color = KalivTheme.colors.TextHigh,
                        fontSize = 28.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        "Eksperimentel desktop-plan og run-visning · --agent3",
                        color = KalivTheme.colors.TextMuted,
                        fontSize = 12.sp,
                    )
                }
                OutlinedButton(onClick = { darkMode = !darkMode }) {
                    Text(if (darkMode) "Lys" else "Mørk")
                }
            }

            Spacer(Modifier.height(14.dp))
            DevCard {
                Text("Forbindelse", color = KalivTheme.colors.TextHigh, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(
                    value = baseUrl,
                    onValueChange = { baseUrl = it },
                    label = { Text("ModelRig backend-URL") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(
                    value = token,
                    onValueChange = { token = it },
                    label = { Text("Device-token") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Text(
                    "Felterne er midlertidige på denne skærm. Standarderne læses fra desktop-indstillinger/env.",
                    color = KalivTheme.colors.TextMuted,
                    fontSize = 11.sp,
                )
            }

            Spacer(Modifier.height(12.dp))
            DevCard {
                Text("Forespørgsel", color = KalivTheme.colors.TextHigh, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(
                    value = message,
                    onValueChange = { value ->
                        message = value
                        clearPreviewAuthority()
                    },
                    enabled = !busy,
                    label = { Text("Hvad skal agenten planlægge?") },
                    minLines = 3,
                    maxLines = 8,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(10.dp))
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (useMemory) {
                        Button(
                            enabled = !busy,
                            onClick = {
                                useMemory = false
                                memorySubjects = ""
                                clearPreviewAuthority()
                            },
                        ) {
                            Text("Memory: til")
                        }
                    } else {
                        OutlinedButton(
                            enabled = !busy,
                            onClick = {
                                useMemory = true
                                clearPreviewAuthority()
                            },
                        ) {
                            Text("Memory: fra")
                        }
                    }
                    Text(
                        if (useMemory) "Kun bekræftede records sendes til den lokale planner."
                        else "Planner-memory er opt-in og slukket.",
                        color = KalivTheme.colors.TextMuted,
                        fontSize = 11.sp,
                    )
                }
                if (useMemory) {
                    Spacer(Modifier.height(8.dp))
                    OutlinedTextField(
                        value = memorySubjects,
                        onValueChange = { value ->
                            memorySubjects = value
                            clearPreviewAuthority()
                        },
                        enabled = !busy,
                        label = { Text("Valgfrit subject-filter, kommasepareret") },
                        supportingText = { Text("Tomt felt bruger alle eligible memories inden for serverens budget.") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                Spacer(Modifier.height(10.dp))
                val currentRun = run
                val previewEnabled = Agent3DevInteractionPolicy.canPreview(
                    message = message,
                    busy = busy,
                    runState = currentRun?.state,
                    activeToolState = currentRun?.termination?.activeTool?.state,
                    activeToolRequestState = currentRun?.termination?.activeTool?.requestState,
                )
                Button(enabled = previewEnabled, onClick = ::previewPlan) {
                    Text(if (busy) "Arbejder…" else "Lav plan-preview")
                }
            }

            error?.let {
                Spacer(Modifier.height(12.dp))
                DevCard { Text(it, color = KalivTheme.colors.Danger, fontSize = 13.sp) }
            }

            preview?.let {
                Spacer(Modifier.height(12.dp))
                PlanCard(
                    preview = it,
                    busy = busy,
                    hasRun = run != null,
                    currentConnection = Agent3DevConnectionBinding.capture(baseUrl, token),
                    previewConnection = previewConnection,
                    currentIntent = currentIntent(),
                    previewIntent = previewIntent,
                    previewFresh = Agent3TaskUiPolicy.isPreviewFresh(
                        previewDeadlineMillis,
                        System.nanoTime() / 1_000_000L,
                    ),
                    previewExpired = previewExpired,
                    onStart = ::startPlan,
                )
            }

            run?.let {
                Spacer(Modifier.height(12.dp))
                RunCard(
                    run = it,
                    busy = busy,
                    consumedConfirmation = consumedConfirmation,
                    onRefresh = ::refreshRun,
                    onApprove = { decide(true) },
                    onDeny = { decide(false) },
                    onStopPlan = ::stopPlan,
                )
            }
            Spacer(Modifier.height(24.dp))
        }
    }
}

@Composable
private fun DevCard(content: @Composable ColumnScope.() -> Unit) {
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(KalivTheme.colors.Surface)
            .padding(14.dp),
        content = content,
    )
}

@Composable
private fun PlanCard(
    preview: Agent3PlanPreview,
    busy: Boolean,
    hasRun: Boolean,
    currentConnection: Agent3DevConnectionBinding?,
    previewConnection: Agent3DevConnectionBinding?,
    currentIntent: Agent3DevPreviewIntent?,
    previewIntent: Agent3DevPreviewIntent?,
    previewFresh: Boolean,
    previewExpired: Boolean,
    onStart: () -> Unit,
) {
    DevCard {
        Text("Plan-preview", color = KalivTheme.colors.TextHigh, fontSize = 18.sp, fontWeight = FontWeight.Bold)
        Text(
            "Route: ${preview.route.kind.ifBlank { "ukendt" }}",
            color = KalivTheme.colors.TextMuted,
            fontSize = 12.sp,
        )
        if (preview.rationale.isNotBlank()) {
            Spacer(Modifier.height(6.dp))
            Text(preview.rationale, color = KalivTheme.colors.TextHigh, fontSize = 13.sp)
        }
        if (preview.memoryContext.requested) {
            Spacer(Modifier.height(10.dp))
            Column(
                Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(9.dp))
                    .background(KalivTheme.colors.SurfaceHigh)
                    .padding(10.dp),
            ) {
                Text("Memory receipt", color = KalivTheme.colors.TextHigh, fontWeight = FontWeight.SemiBold)
                Text(
                    if (preview.memoryContext.sentToModel) "Sendt til planner · ${preview.memoryContext.target}"
                    else "Anmodet, men ingen eligible memory blev sendt",
                    color = if (preview.memoryContext.sentToModel) KalivTheme.colors.Signal else KalivTheme.colors.TextMuted,
                    fontSize = 11.sp,
                )
                Text(
                    "inkluderet=${preview.memoryContext.includedIds.size} · udelukket=${preview.memoryContext.excludedIds.size} · tegn=${preview.memoryContext.characterCount}",
                    color = KalivTheme.colors.TextMuted,
                    fontSize = 10.sp,
                )
                if (preview.memoryContext.includedIds.isNotEmpty()) {
                    Text(
                        "ids: ${preview.memoryContext.includedIds.joinToString(", ")}",
                        color = KalivTheme.colors.TextMuted,
                        fontSize = 9.sp,
                    )
                }
                preview.memoryContext.sha256?.let {
                    Text("sha256: $it", color = KalivTheme.colors.TextMuted, fontSize = 9.sp)
                }
            }
        }
        preview.capabilityReceipt?.let {
            Spacer(Modifier.height(10.dp))
            Agent3CapabilityReceiptCard(it)
        }
        Spacer(Modifier.height(10.dp))
        if (preview.plan.isEmpty()) {
            Text("Ingen tool-steps.", color = KalivTheme.colors.TextMuted)
        } else {
            preview.plan.forEachIndexed { index, step ->
                StepCard(index + 1, step)
                if (index != preview.plan.lastIndex) Spacer(Modifier.height(7.dp))
            }
        }
        Spacer(Modifier.height(12.dp))
        Button(
            enabled = Agent3DevInteractionPolicy.canStart(
                planId = preview.planId,
                planSize = preview.plan.size,
                capabilityAllowed = preview.capabilityReceipt?.allowed,
                previewFresh = previewFresh,
                busy = busy,
                hasRun = hasRun,
                currentConnection = currentConnection,
                previewConnection = previewConnection,
                currentIntent = currentIntent,
                previewIntent = previewIntent,
            ),
            onClick = onStart,
        ) { Text("Start den viste plan") }
        if (previewExpired) {
            Text(
                "Plan-previewet er udløbet eller mangler gyldig TTL. Lav et nyt preview.",
                color = KalivTheme.colors.Danger,
                fontSize = 11.sp,
            )
        } else {
            preview.expiresInSeconds?.let {
                Text("Plan-id udløber om ca. $it sek.", color = KalivTheme.colors.TextMuted, fontSize = 11.sp)
            }
        }
    }
}

@Composable
private fun RunCard(
    run: Agent3Run,
    busy: Boolean,
    consumedConfirmation: Agent3ConfirmationAuthority?,
    onRefresh: () -> Unit,
    onApprove: () -> Unit,
    onDeny: () -> Unit,
    onStopPlan: () -> Unit,
) {
    val current = run.steps.getOrNull(run.currentStep)
    val currentAuthority = Agent3ConfirmationAuthority.capture(run.id, current?.id, current?.confirmationDigest)
    val confirmationConsumed = isAgent3ConfirmationAuthorityConsumed(currentAuthority, consumedConfirmation)
    var confirmationNow by remember(
        run.state,
        current?.id,
        current?.state,
        current?.confirmationDigest,
        current?.confirmationExpiresAt,
    ) { mutableStateOf(System.currentTimeMillis() / 1000.0) }

    LaunchedEffect(
        run.state,
        current?.id,
        current?.state,
        current?.confirmationDigest,
        current?.confirmationExpiresAt,
    ) {
        val expiry = current?.confirmationExpiresAt
        if (
            current?.confirmationDigest != null &&
            expiry != null &&
            expiry.isFinite() &&
            !isTerminal(current.state) &&
            isAgent3CockpitWaitingForConfirmation(run.state)
        ) {
            while (true) {
                val now = System.currentTimeMillis() / 1000.0
                confirmationNow = now
                if (now >= expiry) break
                val remainingMillis = ((expiry - now) * 1000.0)
                    .toLong()
                    .coerceIn(1L, 1_000L)
                delay(remainingMillis)
            }
        }
    }

    val confirmation = Agent3DevInteractionPolicy.confirmation(
        confirmationDigest = current?.confirmationDigest,
        confirmationExpiresAt = current?.confirmationExpiresAt,
        runState = run.state,
        stepState = current?.state,
        busy = busy,
        nowEpochSeconds = confirmationNow,
        confirmationConsumed = confirmationConsumed,
    )
    val termination = run.termination
    val stopPlanVisible = termination?.plan?.canRequest == true && !isTerminal(run.state)
    val canStopPlan = Agent3DevInteractionPolicy.canStopPlan(
        runState = run.state,
        planCanRequest = termination?.plan?.canRequest,
        busy = busy,
    )
    DevCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text("Run", color = KalivTheme.colors.TextHigh, fontSize = 18.sp, fontWeight = FontWeight.Bold)
                Text(run.id, color = KalivTheme.colors.TextMuted, fontSize = 10.sp)
            }
            Text(run.state, color = KalivTheme.colors.Signal, fontSize = 12.sp)
        }
        Spacer(Modifier.height(8.dp))
        run.steps.forEachIndexed { index, step ->
            StepCard(index + 1, step, active = index == run.currentStep)
            if (index != run.steps.lastIndex) Spacer(Modifier.height(7.dp))
        }
        run.answer?.takeIf { it.isNotBlank() }?.let {
            Spacer(Modifier.height(10.dp)); HorizontalDivider(); Spacer(Modifier.height(8.dp))
            Text(it, color = KalivTheme.colors.TextHigh)
        }
        run.error?.takeIf { it.isNotBlank() }?.let {
            Spacer(Modifier.height(8.dp)); Text(it, color = KalivTheme.colors.Danger, fontSize = 13.sp)
        }
        when (confirmation.state) {
            Agent3CockpitConfirmationState.LIVE -> {
                Spacer(Modifier.height(12.dp))
                Text(current?.summary.orEmpty(), color = KalivTheme.colors.Amber, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.height(8.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(enabled = confirmation.actionEnabled, onClick = onApprove) { Text("Godkend") }
                    OutlinedButton(enabled = confirmation.actionEnabled, onClick = onDeny) { Text("Afvis") }
                }
            }
            Agent3CockpitConfirmationState.CONSUMED -> {
                Spacer(Modifier.height(12.dp))
                Text(current?.summary.orEmpty(), color = KalivTheme.colors.Amber, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.height(6.dp))
                Text(
                    "Beslutningen er allerede sendt. Samme godkendelse genbruges ikke; opdatér run-status for serverens aktuelle sandhed.",
                    color = KalivTheme.colors.Warning,
                    fontSize = 11.5.sp,
                )
            }
            Agent3CockpitConfirmationState.EXPIRED -> {
                Spacer(Modifier.height(12.dp))
                Text(current?.summary.orEmpty(), color = KalivTheme.colors.Amber, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.height(6.dp))
                Text(
                    "Bekræftelsen er udløbet. Ingen beslutning sendes på den gamle godkendelse; opdatér run-status.",
                    color = KalivTheme.colors.Warning,
                    fontSize = 11.5.sp,
                )
            }
            Agent3CockpitConfirmationState.INVALID -> {
                Spacer(Modifier.height(12.dp))
                Text(current?.summary.orEmpty(), color = KalivTheme.colors.Amber, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.height(6.dp))
                Text(
                    "Bekræftelsen mangler en gyldig udløbstid. Godkend/Afvis er låst fail-closed.",
                    color = KalivTheme.colors.Warning,
                    fontSize = 11.5.sp,
                )
            }
            Agent3CockpitConfirmationState.HIDDEN -> Unit
        }
        Spacer(Modifier.height(10.dp))
        TerminationCard(termination, run.state)
        Spacer(Modifier.height(12.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(enabled = !busy, onClick = onRefresh) { Text("Opdatér") }
            if (stopPlanVisible) {
                OutlinedButton(enabled = canStopPlan, onClick = onStopPlan) { Text("Stop plan") }
            }
        }
    }
}

@Composable
private fun TerminationCard(
    receipt: dk.ternedal.modelrig.desktop.net.Agent3TerminationReceipt?,
    runState: String,
) {
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(9.dp))
            .background(KalivTheme.colors.SurfaceHigh)
            .padding(10.dp),
    ) {
        Text("Stopstatus", color = KalivTheme.colors.TextHigh, fontWeight = FontWeight.SemiBold)
        if (receipt == null) {
            Text(
                if (runState in setOf("completed", "failed", "cancelled")) {
                    "Run er afsluttet."
                } else {
                    "Serveren sendte ingen verificeret stopstatus. Ingen stopkontrol vises."
                },
                color = KalivTheme.colors.TextMuted,
                fontSize = 11.sp,
            )
            return@Column
        }
        Text(
            when (receipt.plan.effect) {
                "prevent_future_steps_active_tool_continues" ->
                    "Stop plan forhindrer kommende trin. Det aktive tool fortsætter uden et bundet stop-handle."
                else -> "Stop plan forhindrer kommende trin."
            },
            color = KalivTheme.colors.TextMuted,
            fontSize = 11.sp,
        )
        receipt.activeTool?.let { active ->
            Spacer(Modifier.height(4.dp))
            Text(
                if (active.canRequest && active.handlePresent) {
                    "Aktivt tool: ${active.tool} · direkte stop er tilgængeligt."
                } else {
                    "Aktivt tool: ${active.tool} · direkte tool-stop er ikke tilgængeligt (${active.reason})."
                },
                color = if (active.canRequest && active.handlePresent) {
                    KalivTheme.colors.Amber
                } else {
                    KalivTheme.colors.TextMuted
                },
                fontSize = 10.sp,
            )
        }
    }
}

@Composable
private fun StepCard(number: Int, step: Agent3Step, active: Boolean = false) {
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(9.dp))
            .background(if (active) KalivTheme.colors.SurfaceHigh else KalivTheme.colors.Graphite)
            .padding(10.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                "$number. ${step.tool}",
                color = KalivTheme.colors.TextHigh,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.weight(1f),
            )
            Text(step.state ?: step.risk, color = KalivTheme.colors.TextMuted, fontSize = 11.sp)
        }
        if (step.summary.isNotBlank()) {
            Spacer(Modifier.height(3.dp)); Text(step.summary, color = KalivTheme.colors.TextHigh, fontSize = 12.sp)
        }
        Spacer(Modifier.height(3.dp))
        Text(
            "risiko=${step.risk} · følsomhed=${step.sensitivity} · egress=${step.egress}",
            color = KalivTheme.colors.TextMuted,
            fontSize = 10.sp,
        )
        if (step.args.isNotEmpty()) {
            Text(step.args.toString(), color = KalivTheme.colors.TextMuted, fontSize = 10.sp)
        }
        step.error?.takeIf { it.isNotBlank() }?.let {
            Text(it, color = KalivTheme.colors.Danger, fontSize = 11.sp)
        }
    }
}
