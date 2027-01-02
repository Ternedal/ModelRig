package dk.ternedal.modelrig.ui.chat

import androidx.activity.compose.BackHandler
import androidx.annotation.DrawableRes
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.paneTitle
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import dk.ternedal.modelrig.R
import dk.ternedal.modelrig.logic.PersonalMemoryText
import dk.ternedal.modelrig.ui.MediaEntry
import dk.ternedal.modelrig.ui.theme.KalivTheme
import dk.ternedal.modelrig.ui.theme.KalivTokens
import dk.ternedal.modelrig.ui.theme.KalivType
import kotlinx.coroutines.flow.drop

/** The places one goes to from the chat, in the order of the approved design (#2666, U5-V6). */
internal enum class KalivMenuItem(val label: String, @param:DrawableRes val icon: Int) {
    CHAT("Chat", R.drawable.ic_kaliv_chat),
    CONVERSATIONS("Samtaler", R.drawable.ic_kaliv_clock),
    DOCUMENTS("Dokumenter", R.drawable.ic_kaliv_doc),
    MEMORY(PersonalMemoryText.TITLE, R.drawable.ic_kaliv_book),
    TASKS("Opgaver", R.drawable.ic_kaliv_agent),
    PLANS("Planer", R.drawable.ic_kaliv_branch),
    MEDIA(MediaEntry.LABEL, R.drawable.ic_kaliv_globe),
    MODELS("Modeller", R.drawable.ic_kaliv_model),
    RIG_STATUS("Rig-status", R.drawable.ic_kaliv_rig_simple),
    DEVICES("Enheder", R.drawable.ic_kaliv_phone),
    AUDIT("Handlingslog", R.drawable.ic_kaliv_shield),
    SETTINGS("Indstillinger", R.drawable.ic_kaliv_tools),
}

/**
 * Memory is the rig's, whichever source answers. Tasks and media need the rig as the chosen source,
 * as they did in the list this replaces. The rest say themselves what they lack.
 */
internal fun kalivMenuItems(hasRig: Boolean, rigChosen: Boolean): List<KalivMenuItem> = KalivMenuItem.entries.filter {
    when (it) {
        KalivMenuItem.MEMORY -> hasRig
        KalivMenuItem.TASKS, KalivMenuItem.MEDIA -> hasRig && rigChosen
        else -> true
    }
}

/** Who answers, and whether the cloud may step in by itself. Both as they are set, neither as a promise. */
internal fun kalivMenuFooter(rigChosen: Boolean, cloudStepsIn: Boolean): Pair<String, String> = when {
    !rigChosen -> "Chat: Ollama Cloud" to "Din besked forlader enheden"
    cloudStepsIn -> "Chat: din rig" to "Kan skifte til cloud, hvis riggen ikke svarer"
    else -> "Chat: din rig" to "Skifter ikke selv til cloud"
}

@Composable
internal fun KalivMenu(
    items: List<KalivMenuItem>,
    footer: Pair<String, String>,
    onPick: (KalivMenuItem) -> Unit,
    modifier: Modifier = Modifier,
) {
    Column(
        modifier
            .fillMaxHeight()
            .widthIn(max = 318.dp)
            .fillMaxWidth()
            .semantics { paneTitle = "Menu" }
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 12.dp, vertical = 20.dp),
    ) {
        Row(Modifier.padding(start = 16.dp, end = 16.dp, bottom = 18.dp), verticalAlignment = Alignment.CenterVertically) {
            Image(painterResource(R.drawable.kaliv_ankh_gold), contentDescription = null, modifier = Modifier.height(30.dp))
            Spacer(Modifier.width(12.dp))
            Text(
                "KALIV",
                style = TextStyle(
                    fontFamily = KalivType.EbGaramond,
                    fontWeight = FontWeight(KalivTokens.Typography.Wordmarkmobile.weight),
                    fontSize = KalivTokens.Typography.Wordmarkmobile.size,
                    letterSpacing = KalivTokens.Typography.Wordmarkmobile.trackingEm.em,
                ),
                color = KalivTheme.colors.textHigh,
            )
        }
        items.forEach { item ->
            val here = item == KalivMenuItem.CHAT
            val shape = RoundedCornerShape(14.dp)
            Row(
                Modifier
                    .fillMaxWidth()
                    .clip(shape)
                    .then(if (here) Modifier.background(KalivTheme.colors.goldTint, shape) else Modifier)
                    .clickable(role = Role.Button) { onPick(item) }
                    .semantics { selected = here }
                    .heightIn(min = 52.dp)
                    .padding(horizontal = 16.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                val tint = if (here) KalivTheme.colors.accent else KalivTheme.colors.textHigh
                Icon(painterResource(item.icon), contentDescription = null, tint = tint, modifier = Modifier.size(22.dp))
                Spacer(Modifier.width(16.dp))
                Text(
                    item.label,
                    style = TextStyle(
                        fontFamily = KalivType.Inter,
                        fontWeight = if (here) FontWeight.SemiBold else FontWeight.Medium,
                        fontSize = 16.sp,
                    ),
                    color = tint,
                )
            }
        }
        HorizontalDivider(Modifier.padding(top = 10.dp), color = KalivTheme.colors.hairline)
        Column(Modifier.padding(horizontal = 16.dp, vertical = 16.dp)) {
            Text(footer.first, color = KalivTheme.colors.textHigh, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
            Text(footer.second, color = KalivTheme.colors.textMuted, fontSize = 13.sp)
        }
    }
}

/**
 * The menu over the chat. It is only there while it is open: a closed one would still be found by
 * TalkBack. It opens by its button alone, since Android has the swipe from the edge for Back.
 */
@Composable
internal fun KalivMenuDrawer(
    open: Boolean,
    onOpenChange: (Boolean) -> Unit,
    items: List<KalivMenuItem>,
    footer: Pair<String, String>,
    onPick: (KalivMenuItem) -> Unit,
    content: @Composable () -> Unit,
) {
    val state = rememberDrawerState(DrawerValue.Closed)
    val changed by rememberUpdatedState(onOpenChange)
    LaunchedEffect(open) { if (open) state.open() else state.close() }
    // Swiped or tapped shut: say so, or the button would not open it again.
    LaunchedEffect(state) {
        snapshotFlow { state.currentValue }.drop(1).collect { if (it == DrawerValue.Closed) changed(false) }
    }
    ModalNavigationDrawer(
        drawerState = state,
        gesturesEnabled = open,
        scrimColor = KalivTheme.colors.scrim,
        drawerContent = {
            val shape = RoundedCornerShape(topEnd = 24.dp, bottomEnd = 24.dp)
            if (open || state.currentValue == DrawerValue.Open || state.isAnimationRunning) {
                BackHandler(enabled = open) { onOpenChange(false) }
                Surface(color = KalivTheme.colors.sheet, shape = shape) {
                    KalivMenu(items, footer, onPick, Modifier.windowInsetsPadding(WindowInsets.safeDrawing))
                }
            } else {
                // Keeps the width the drawer slides by.
                Spacer(Modifier.width(318.dp).fillMaxHeight())
            }
        },
        content = content,
    )
}
