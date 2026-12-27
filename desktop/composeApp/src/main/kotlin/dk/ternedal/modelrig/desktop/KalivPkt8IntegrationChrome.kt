package dk.ternedal.modelrig.desktop

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.input.key.*
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** Routes in the regular desktop window. The unavailable computer pilot has no live destination. */
internal enum class WorkspacePage(val title: String, val icon: StudioIcon) {
    Chat("Chat", StudioIcon.Chat), Conversations(CONVERSATION_BROWSER_LABEL, StudioIcon.History),
    Documents("Dokumenter", StudioIcon.Documents), Agent("Agent", StudioIcon.Agent),
    Models("Modeller", StudioIcon.Models), Settings("Indstillinger", StudioIcon.Settings)
}

@Composable
internal fun KalivNavRail(
    page: WorkspacePage, status: KalivSidebarStatus,
    onSelect: (WorkspacePage) -> Unit, canStart: Boolean, onNew: () -> Unit,
    onMemories: () -> Unit, onAudit: () -> Unit, onControl: () -> Unit, onTheme: () -> Unit,
    presence: KalivPresence, motion: Boolean,
) {
    val c = KalivTheme.colors
    val wide = Modifier.fillMaxWidth()
    Column(Modifier.width(224.dp).fillMaxHeight().background(c.ShellRail)
        .verticalScroll(rememberScrollState()).padding(horizontal = 15.dp, vertical = 22.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(Modifier.padding(start = 1.dp, bottom = 18.dp), verticalAlignment = Alignment.CenterVertically) {
            // #2646 Opfølgning A: the ankh shows what Kaliv is doing, in every page and turn.
            KalivPresenceMark(48, presence, motion)
            Spacer(Modifier.width(10.dp))
            Text("KALIV", color = c.TextHigh, letterSpacing = 4.sp, fontWeight = FontWeight.SemiBold, fontSize = 22.sp,
                fontFamily = KalivSerif)
        }
        StudioAction("Ny samtale", StudioIcon.Plus, wide.border(1.dp, c.Signal.copy(alpha = .46f), RoundedCornerShape(10.dp)),
            enabled = canStart, onClick = onNew)
        Spacer(Modifier.height(16.dp))
        for (target in WorkspacePage.entries) {
            if (target == WorkspacePage.Settings) continue
            StudioAction(target.title, target.icon, wide, active = target == page) { onSelect(target) }
        }
        Spacer(Modifier.weight(1f).heightIn(min = 16.dp))
        StudioAction(PersonalMemoryText.TITLE, StudioIcon.Memory, wide, onClick = onMemories)
        StudioAction("Handlingslog", StudioIcon.Log, wide, onClick = onAudit)
        StudioAction("Kontrolcenter", StudioIcon.Control, wide, onClick = onControl)
        StudioAction("Indstillinger", StudioIcon.Settings, wide, active = page == WorkspacePage.Settings) {
            onSelect(WorkspacePage.Settings)
        }
        StudioAction(if (c.isDark) "Lyst tema" else "Mørkt tema", if (c.isDark) StudioIcon.Sun else StudioIcon.Moon, wide,
            onClick = onTheme)
        Spacer(Modifier.height(10.dp))
        HorizontalDivider(color = c.Border)
        Spacer(Modifier.height(10.dp))
        Row(Modifier.padding(horizontal = 8.dp), horizontalArrangement = Arrangement.spacedBy(9.dp)) {
            LineIcon(if (status.localOnly) StudioIcon.Shield else StudioIcon.Control,
                if (status.localOnly) c.Signal else c.Warning)
            Column {
                Text(status.privacyTitle, color = c.TextHigh, fontWeight = FontWeight.Medium, fontSize = 13.sp)
                Text(status.privacyDetail, color = c.TextMuted, fontSize = 12.sp, lineHeight = 17.sp)
            }
        }
    }
}

@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
internal fun KalivTitleBar(page: WorkspacePage, status: KalivSidebarStatus, trailing: @Composable () -> Unit) {
    val c = KalivTheme.colors
    // The title bar is glass over the backdrop, so its small text keeps AA (BackdropContrastTest).
    Row(Modifier.fillMaxWidth().background(c.ShellTitleBar).padding(horizontal = 26.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
        if (page == WorkspacePage.Chat) {
            Column(Modifier.weight(1f)) {
                Text(status.modelAuthority, color = c.TextMuted, fontSize = 12.sp)
                val full = status.modelName.ifBlank { "Ingen model valgt" }
                androidx.compose.foundation.TooltipArea(tooltip = {
                    Text(full, color = c.TextHigh, fontSize = 12.sp,
                        modifier = Modifier.background(c.SurfaceHigh, RoundedCornerShape(8.dp)).padding(8.dp))
                }) {
                    Text(friendlyModelName(full), color = c.TextHigh, fontSize = 15.sp,
                        fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        } else {
            Text(page.title, color = c.TextHigh, fontSize = 26.sp, fontWeight = FontWeight.Medium,
                fontFamily = KalivSerif, modifier = Modifier.weight(1f))
        }
        trailing()
    }
}

@Composable
internal fun PanelSurface(content: @Composable ColumnScope.() -> Unit) {
    val c = KalivTheme.colors
    val shape = RoundedCornerShape(18.dp)
    Column(Modifier.fillMaxWidth().clip(shape).background(c.Surface)
        .border(1.dp, c.Border, shape).padding(22.dp), content = content)
}

@Composable
internal fun ConnectionHint(message: String, onSettings: () -> Unit, onRetry: (() -> Unit)? = null) {
    val c = KalivTheme.colors
    Row(Modifier.fillMaxWidth().background(c.SurfaceHigh, RoundedCornerShape(14.dp)).padding(16.dp),
        horizontalArrangement = Arrangement.spacedBy(14.dp), verticalAlignment = Alignment.CenterVertically) {
        LineIcon(StudioIcon.Log, c.Warning, Modifier.size(24.dp))
        Text(message, color = c.TextHigh, fontSize = 14.sp, lineHeight = 21.sp, modifier = Modifier.weight(1f))
        if (onRetry != null) TextButton(onClick = onRetry) { Text("Prøv igen") }
        TextButton(onClick = onSettings) { Text("Åbn indstillinger") }
    }
}

@Composable
internal fun EmptyPanel(icon: StudioIcon, title: String, detail: String) {
    val c = KalivTheme.colors
    Column(Modifier.fillMaxWidth().padding(vertical = 50.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Box(Modifier.size(60.dp).background(c.Signal.copy(alpha = .10f), CircleShape), contentAlignment = Alignment.Center) {
            LineIcon(icon, c.Signal, Modifier.size(28.dp))
        }
        Spacer(Modifier.height(16.dp))
        Text(title, color = c.TextHigh, fontSize = 18.sp, fontWeight = FontWeight.SemiBold)
        Spacer(Modifier.height(6.dp))
        Text(detail, color = c.TextMuted, fontSize = 14.sp)
    }
}

internal sealed interface DocumentList {
    data object Loading : DocumentList
    data object Failed : DocumentList
    data class Ready(val names: List<String>) : DocumentList
}

@Composable
internal fun KalivContextPanel(
    sources: DocumentList, selected: String?, ragOn: Boolean, toolsOn: Boolean, selectionCurrent: Boolean,
    onRefresh: () -> Unit, onSettings: () -> Unit, onSelect: (String?) -> Unit,
    onDisable: () -> Unit, onChat: () -> Unit,
) {
    val c = KalivTheme.colors
    var query by remember { mutableStateOf("") }
    PanelSurface {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Kilder på riggen", color = c.TextHigh, fontWeight = FontWeight.SemiBold, fontSize = 18.sp,
                modifier = Modifier.weight(1f))
            if (sources is DocumentList.Ready) TextButton(onClick = onRefresh) { Text("Genindlæs") }
        }
        Text("Vælg, hvor Kaliv skal søge, næste gang du skriver i chatten.", color = c.TextMuted, fontSize = 14.sp)
        Spacer(Modifier.height(14.dp))
        if (toolsOn) {
            Text("Slå værktøjer fra i chatten for at bruge dokumenter.", color = c.Warning)
            TextButton(onClick = onChat) { Text("Til chat") }
        }
        if (ragOn) {
            Text(if (selectionCurrent) "Valgt til chat · " + (selected ?: "Alle kilder") else "Vælg kilder til den nye forbindelse.",
                color = if (selectionCurrent) c.Signal else c.Warning, maxLines = 2,
                overflow = TextOverflow.Ellipsis)
            TextButton(onClick = onDisable) { Text("Slå dokumentsøgning fra") }
        }
        when (sources) {
            DocumentList.Loading -> LinearProgressIndicator(Modifier.fillMaxWidth())
            DocumentList.Failed -> ConnectionHint("Kunne ikke hente dokumentlisten. Kontrollér forbindelsen til riggen.", onSettings, onRefresh)
            is DocumentList.Ready -> if (sources.names.isEmpty()) {
                EmptyPanel(StudioIcon.Documents, "Ingen kilder endnu", "Dokumenter vises her, når de er tilføjet på riggen.")
            } else {
                OutlinedTextField(query, { query = it }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                    placeholder = { Text("Søg i dokumentnavne") })
                Spacer(Modifier.height(12.dp))
                StudioAction("Alle kilder", StudioIcon.Documents, Modifier.fillMaxWidth(),
                    active = ragOn && selectionCurrent && selected == null, enabled = !toolsOn) { onSelect(null) }
                val matching = sources.names.filter { it.contains(query.trim(), ignoreCase = true) }
                if (matching.isEmpty()) Text("Ingen dokumenter matcher søgningen.", color = c.TextMuted)
                matching.forEach { source ->
                    StudioAction(source, StudioIcon.Documents, Modifier.fillMaxWidth(),
                        active = ragOn && selectionCurrent && selected == source, enabled = !toolsOn) { onSelect(source) }
                }
            }
        }
    }
}

@Composable
internal fun ChatComposer(
    value: String, onValue: (String) -> Unit, enabled: Boolean, canSend: Boolean, readOnly: Boolean,
    ragOn: Boolean, source: String?, onDocuments: () -> Unit, onClearDocuments: () -> Unit,
    toolsOn: Boolean, toolsReady: Boolean, onTools: () -> Unit, onSettings: () -> Unit, onSend: () -> Unit,
) {
    val c = KalivTheme.colors
    val shape = RoundedCornerShape(22.dp)
    var focused by remember { mutableStateOf(false) }
    val blue = if (c.isDark) LaserSignal.core else LaserSignal.deep
    val rim = Brush.linearGradient(listOf(c.Signal, KalivTokens.Brand.bronze, blue.copy(alpha = if (focused) 1f else .7f), c.Signal))
    Column(Modifier.widthIn(max = 744.dp).fillMaxWidth()
        .drawBehind {
            // A halo: Ember on one side, Signal on the other, stronger while typing.
            val strength = if (focused) 1f else .6f
            for (k in 1..4) {
                val grow = k * 3.dp.toPx()
                drawRoundRect(Brush.linearGradient(listOf(c.Signal, blue)), Offset(-grow, -grow),
                    Size(size.width + 2 * grow, size.height + 2 * grow), CornerRadius(22.dp.toPx() + grow),
                    alpha = (if (c.isDark) .10f else .06f) * strength / k, style = Stroke(3.dp.toPx()))
            }
        }
        .clip(shape).background(c.Surface).border(1.5.dp, rim, shape).padding(13.dp)) {
        if (readOnly) Text("Samtalen er slettet på riggen. Computeren fjerner den herfra, når samtalerne åbnes, og Kaliv ikke er i gang med et svar.", color = c.Warning,
            modifier = Modifier.padding(8.dp))
        BasicTextField(
            value = value, onValueChange = onValue, enabled = enabled, maxLines = 5,
            textStyle = TextStyle(color = c.TextHigh, fontSize = 17.sp, lineHeight = 24.sp),
            cursorBrush = SolidColor(c.Signal),
            modifier = Modifier.fillMaxWidth().padding(10.dp).heightIn(min = 42.dp)
                .semantics { contentDescription = "Skriv til Kaliv" }
                .onFocusChanged { focused = it.isFocused }
                .onPreviewKeyEvent {
                    if (canSend && it.type == KeyEventType.KeyDown && it.key == Key.Enter && it.isCtrlPressed && !it.isShiftPressed) {
                        onSend()
                        true
                    } else false
                },
            decorationBox = { field ->
                Box {
                    if (value.isEmpty() && !readOnly) Text("Skriv til Kaliv …", fontSize = 17.sp, color = c.TextMuted)
                    field()
                }
            },
        )
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(Modifier.weight(1f), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                StudioAction(if (ragOn) source ?: "Alle kilder" else "Dokumenter", StudioIcon.Documents,
                    Modifier.weight(1f, fill = false).widthIn(max = 270.dp), active = ragOn, onClick = onDocuments)
                if (ragOn) StudioAction("Fravælg", onClick = onClearDocuments)
                StudioAction(if (toolsOn) "Værktøjer til" else "Værktøjer", StudioIcon.Tools, active = toolsOn,
                    enabled = !ragOn, onClick = if (toolsReady || toolsOn) onTools else onSettings)
            }
            val sendLabel = "Send besked (Ctrl+Enter)"
            Box(Modifier.size(42.dp).clip(CircleShape)
                .background(if (canSend) c.Signal else c.SurfaceHigh)
                .semantics { contentDescription = sendLabel }
                .clickable(enabled = canSend, role = Role.Button, onClick = onSend), contentAlignment = Alignment.Center) {
                LineIcon(StudioIcon.Arrow, if (canSend) c.Graphite else c.TextMuted, Modifier.size(23.dp))
            }
        }
    }
}
