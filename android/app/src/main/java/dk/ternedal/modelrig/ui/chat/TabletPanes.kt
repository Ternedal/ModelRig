package dk.ternedal.modelrig.ui.chat

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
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
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dk.ternedal.modelrig.R
import dk.ternedal.modelrig.ui.theme.KalivTheme
import dk.ternedal.modelrig.ui.theme.KalivType

/** U5-V7c: how much there is room for beside the conversation. */
internal enum class Panes {
    /** The phone: the menu comes in over the chat, and Samtaler is a screen. */
    ONE,

    /** A tablet upright: the rail stays, the conversations come in over the chat. */
    RAIL,

    /** A tablet on its side: rail, conversations and chat. */
    THREE;

    companion object {
        const val RAIL_WIDTH = 96
        const val LIST_WIDTH = 336

        /** The rail's words have no room to grow; with larger text the menu is the better one. */
        private const val LARGEST_TEXT = 1.15f

        /** A phone on its side is wide, but too low for the rail. */
        fun of(widthDp: Int, heightDp: Int, fontScale: Float): Panes = when {
            widthDp < 600 || heightDp < 600 || fontScale > LARGEST_TEXT -> ONE
            widthDp < 1000 -> RAIL
            else -> THREE
        }
    }
}

/** What the menu, the rail and the list beside the chat need to know about it. The chat writes it. */
internal class ChatPlace {
    var menuOpen by mutableStateOf(false)
    var hasRig by mutableStateOf(false)
    var rigChosen by mutableStateOf(false)
    var cloudStepsIn by mutableStateOf(false)

    /** Asked when it matters: a copy would be as old as the last frame. */
    var atWork: () -> Boolean = { true }

    /** How the chat stands now, kept for the same conversation when it is opened anew. */
    var leave: () -> Unit = {}

    /**
     * Which chat the open conversation belongs to. It changes in the same step as another is chosen,
     * before any frame: the chat that is left lives on until then, and some of its work after that.
     */
    private var visit = 0
    fun another() { visit++ }

    /** For the chat that is here now: runs what it is given until [another], and never after. */
    fun whileHere(): (() -> Unit) -> Unit = visit.let { mine -> { step -> if (visit == mine) step() } }
}

private val RAIL_TOP = listOf(
    KalivMenuItem.CONVERSATIONS, KalivMenuItem.DOCUMENTS, KalivMenuItem.TASKS, KalivMenuItem.PLANS, KalivMenuItem.MODELS,
)

@Composable
internal fun KalivRail(items: List<KalivMenuItem>, onPick: (KalivMenuItem) -> Unit, onMore: () -> Unit, modifier: Modifier = Modifier) {
    Column(
        modifier
            .width(Panes.RAIL_WIDTH.dp)
            .fillMaxHeight()
            .background(KalivTheme.colors.sheet)
            .semantics { paneTitle = "Menu" }
            .windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Vertical + WindowInsetsSides.Start))
            .padding(horizontal = 4.dp, vertical = 12.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Image(painterResource(R.drawable.kaliv_ankh_gold), contentDescription = null, modifier = Modifier.height(37.dp))
            Spacer(Modifier.height(10.dp))
            // The chat is where one is, and its conversations are beside it.
            RAIL_TOP.filter { it in items }.forEach { item ->
                RailItem(item.label, item.icon, here = item == KalivMenuItem.CONVERSATIONS) { onPick(item) }
            }
        }
        RailItem(KalivMenuItem.RIG_STATUS.label, KalivMenuItem.RIG_STATUS.icon) { onPick(KalivMenuItem.RIG_STATUS) }
        Spacer(Modifier.height(4.dp))
        RailItem("Mere", R.drawable.ic_kaliv_menu, onClick = onMore)
    }
}

@Composable
private fun RailItem(label: String, icon: Int, here: Boolean = false, onClick: () -> Unit) {
    val shape = RoundedCornerShape(16.dp)
    val tint = if (here) KalivTheme.colors.accent else KalivTheme.colors.textHigh
    Column(
        Modifier
            .fillMaxWidth()
            .height(62.dp)
            .clip(shape)
            .then(if (here) Modifier.background(KalivTheme.colors.goldTint, shape) else Modifier)
            .clickable(role = Role.Button, onClick = onClick)
            .semantics { selected = here },
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(4.dp, Alignment.CenterVertically),
    ) {
        Icon(painterResource(icon), contentDescription = null, tint = tint, modifier = Modifier.size(22.dp))
        Text(
            label,
            style = TextStyle(fontFamily = KalivType.Inter, fontWeight = FontWeight.Medium, fontSize = 12.sp, textAlign = TextAlign.Center),
            color = tint,
            maxLines = 1,
        )
    }
}

/** The conversations as a pane: beside the chat, or over it with the rest dimmed. */
@Composable
internal fun ConversationsPane(modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    Surface(
        color = KalivTheme.colors.sheet,
        modifier = modifier.width(Panes.LIST_WIDTH.dp).fillMaxHeight().semantics { paneTitle = "Samtaler" },
    ) { content() }
}

@Composable
internal fun ConversationsOverChat(onClose: () -> Unit, content: @Composable () -> Unit) {
    Box(Modifier.fillMaxSize()) {
        Box(
            Modifier
                .fillMaxSize()
                .background(KalivTheme.colors.scrim)
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClickLabel = "Luk samtaler",
                    onClick = onClose,
                ),
        )
        ConversationsPane(content = content)
    }
}
