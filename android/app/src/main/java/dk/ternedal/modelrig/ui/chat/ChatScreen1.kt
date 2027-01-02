package dk.ternedal.modelrig.ui.chat

import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.Role
import androidx.compose.foundation.clickable
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.key
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.painter.Painter
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import dk.ternedal.modelrig.R
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.ui.components.ChipRow
import dk.ternedal.modelrig.ui.theme.KalivTheme
import dk.ternedal.modelrig.ui.theme.KalivTokens
import dk.ternedal.modelrig.ui.theme.KalivType

/**
 * Skaerm 1 (Tom-tilstand) — 1:1 mod HTML-referencen i
 * assets/design/kaliv-ui-guide/redesign-2026-08/ (kilde-sandhed for eksakte
 * vaerdier), skaleret x393/322 jf. DDR-001/B2. Dokumenterede afvigelser fra
 * mockup-pixels er DDR-001's kontrastjusteringer (svag tekst, ink paa guld) og
 * M3-komponenters indre geometri (B5). Alle composables her er statslose;
 * ChatScreen ejer tilstand og kobler callbacks (naeste slice).
 */

/** What the button at the left opens: the menu on a phone, the folded list on a tablet. */
internal class Leading(val label: String, val icon: Int, val onClick: () -> Unit)

/** The same button, in the same place, whether the conversation is empty or not. */
@Composable
internal fun LeadingButton(leading: Leading?) {
    if (leading == null) return
    IconButton(onClick = leading.onClick) {
        Icon(
            painterResource(leading.icon),
            contentDescription = leading.label,
            tint = KalivTheme.colors.textMuted,
            modifier = Modifier.size(24.dp),
        )
    }
}

/** Topbarens identitetsraekke: menu, ankh-brik 40dp, KALIV-wordmark + samtalens egen menu. */
@Composable
internal fun ChatTopBar(
    leading: Leading?,
    onOverflow: () -> Unit,
    modifier: Modifier = Modifier,
    overflowContent: (@Composable () -> Unit)? = null,
) {
    Row(
        modifier = modifier
            .fillMaxWidth()
            .padding(start = 8.dp, end = 8.dp, top = 2.dp, bottom = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        LeadingButton(leading)
        Spacer(Modifier.width(4.dp))
        Box(
            modifier = Modifier
                .size(KalivTokens.Layout.ankhTopbar)
                .background(KalivTheme.colors.surface, RoundedCornerShape(11.dp))
                .border(KalivTokens.Layout.hairline, KalivTheme.colors.hairline, RoundedCornerShape(11.dp)),
            contentAlignment = Alignment.Center,
        ) {
            Image(
                painter = painterResource(R.drawable.kaliv_ankh_gold),
                contentDescription = null,
                modifier = Modifier.height(22.dp),
            )
        }
        Spacer(Modifier.width(11.dp))
        Text(
            "KALIV",
            style = TextStyle(
                fontFamily = KalivType.EbGaramond,
                fontWeight = FontWeight(KalivTokens.Typography.Wordmarkmobile.weight),
                fontSize = KalivTokens.Typography.Wordmarkmobile.size,
                letterSpacing = KalivTokens.Typography.Wordmarkmobile.trackingEm.em,
            ),
            color = if (KalivTheme.colors.isDark) KalivTheme.colors.textSoft else KalivTheme.colors.textHigh,
        )
        Spacer(Modifier.weight(1f))
        Box {
            IconButton(onClick = onOverflow) {
                Icon(
                    painterResource(R.drawable.ic_kaliv_more_vert),
                    contentDescription = "Mere om samtalen",
                    tint = KalivTheme.colors.textMuted,
                    modifier = Modifier.size(24.dp),
                )
            }
            overflowContent?.invoke()
        }
    }
}

/** En chip i kontekst-raekken: 41dp pille paa surface m. hairline, ikon 16dp. */
@Composable
fun ChatContextChip(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    emphasized: Boolean = false,
    active: Boolean = false,
    leadingIcon: Painter? = null,
    leadingTint: androidx.compose.ui.graphics.Color? = null,
    trailingIcon: Painter? = null,
) {
    Surface(
        onClick = onClick,
        modifier = modifier.height(41.dp),
        shape = RoundedCornerShape(KalivTokens.Radius.round),
        color = if (active) KalivTheme.colors.goldTint else KalivTheme.colors.surface,
        contentColor = when {
            active -> KalivTheme.colors.accentSoft
            emphasized -> KalivTheme.colors.textHigh
            else -> KalivTheme.colors.textMuted
        },
        border = androidx.compose.foundation.BorderStroke(
            KalivTokens.Layout.hairline,
            if (active) KalivTokens.Gold.fill else KalivTheme.colors.hairline,
        ),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 15.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(7.dp),
        ) {
            if (leadingIcon != null) {
                Icon(
                    leadingIcon,
                    contentDescription = null,
                    tint = leadingTint ?: if (active) KalivTheme.colors.accentSoft else KalivTheme.colors.textMuted,
                    modifier = Modifier.size(16.dp),
                )
            }
            Text(
                text,
                style = TextStyle(
                    fontFamily = KalivType.Inter,
                    fontWeight = if (active) FontWeight.SemiBold else FontWeight(KalivTokens.Typography.Chip.weight),
                    fontSize = if (active) 14.5.sp else KalivTokens.Typography.Chip.size,
                ),
            )
            if (trailingIcon != null) {
                Icon(
                    trailingIcon,
                    contentDescription = null,
                    tint = KalivTheme.colors.textMuted,
                    modifier = Modifier.size(15.dp),
                )
            }
        }
    }
}

/** Skaerm 1's chip-raekke: model (gulddiamant + chevron), RAG, Tools. */
@Composable
fun ChatChipRow(
    modelLabel: String,
    onModel: () -> Unit,
    onRag: () -> Unit,
    onTools: () -> Unit,
    modifier: Modifier = Modifier,
    ragActive: Boolean = false,
    toolsActive: Boolean = false,
) {
    ChipRow(
        background = KalivTheme.colors.background,
        modifier = modifier
            .fillMaxWidth()
            .padding(start = 20.dp, bottom = 15.dp),
    ) {
        ChatContextChip(
            text = modelLabel,
            onClick = onModel,
            emphasized = true,
            leadingIcon = painterResource(R.drawable.ic_kaliv_model),
            leadingTint = KalivTheme.colors.accent,
            trailingIcon = painterResource(R.drawable.ic_kaliv_chevron_down),
        )
        ChatContextChip(
            text = if (ragActive) "RAG \u00b7 Til" else "RAG",
            onClick = onRag,
            active = ragActive,
            leadingIcon = painterResource(R.drawable.ic_kaliv_search),
        )
        ChatContextChip(
            text = "Tools",
            onClick = onTools,
            active = toolsActive,
            leadingIcon = painterResource(R.drawable.ic_kaliv_tools),
        )
    }
}

/**
 * Tom-tilstandens midte: ankh 78dp (.85), titel, undertekst, forslagskort.
 *
 * U5-V4b: it fills the space it is given and is centred there. Where the space is too low (the
 * keyboard, a small phone, large text) it scrolls instead of being cut, and below [LOW_START] the
 * ankh gives its place to what can be used.
 */
@Composable
fun ChatEmptyState(
    // Where answers come from, by the user's own choices: logic.AnswerSource. No default,
    // so a caller cannot promise "Alt kører på din rig" by leaving it out.
    source: String,
    suggestions: List<String>,
    onSuggestion: (String) -> Unit,
    modifier: Modifier = Modifier,
    /** The conversation to go on with, or null when there is none. */
    last: ChatDb.Continue? = null,
    /** Gets the conversation that the pressed card showed, whatever [last] has become since. */
    onContinue: (ChatDb.Continue) -> Unit = {},
) {
    BoxWithConstraints(modifier.fillMaxWidth()) {
        val low = maxHeight < if (last == null) LOW_START else LOW_START + CONTINUE_ROOM
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .heightIn(min = maxHeight)
                .padding(horizontal = 32.dp),
            verticalArrangement = Arrangement.Center,
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            if (!low) {
                Image(
                    painter = painterResource(R.drawable.kaliv_ankh_gold),
                    contentDescription = null,
                    modifier = Modifier.height(KalivTokens.Layout.ankhEmpty).testTag(START_ANKH),
                    alpha = 0.85f,
                )
                Spacer(Modifier.height(37.dp))
            }
            Text(
                "Hvad kan jeg hj\u00e6lpe med?",
                style = TextStyle(
                    fontFamily = KalivType.EbGaramond,
                    fontWeight = FontWeight(KalivTokens.Typography.Emptytitle.weight),
                    fontSize = KalivTokens.Typography.Emptytitle.size,
                    lineHeight = KalivTokens.Typography.Emptytitle.lineHeightSp.sp,
                ),
                color = KalivTheme.colors.textHigh,
                textAlign = TextAlign.Center,
                modifier = Modifier.widthIn(max = 281.dp),
            )
            Spacer(Modifier.height(10.dp))
            Text(
                source,
                style = KalivType.Secondary.copy(fontSize = 15.sp),
                color = KalivTheme.colors.faint,
            )
            Spacer(Modifier.height(if (low) 16.dp else 34.dp))
            Column(
                modifier = Modifier.widthIn(max = 308.dp).fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(11.dp),
            ) {
                if (last != null) {
                    // One card per conversation: a press begun on one never ends on another.
                    key(last.id) {
                        StartCard(last.title.ifBlank { "(uden titel)" }, { onContinue(last) }, label = "Forts\u00e6t")
                    }
                }
                suggestions.forEach { s -> StartCard(s, { onSuggestion(s) }) }
            }
        }
    }
}

/** Below this the ankh and its air would push the cards out of sight. */
private val LOW_START = 400.dp
/** What the conversation to go on with takes on top of that. */
private val CONTINUE_ROOM = 80.dp
internal const val START_ANKH = "start-ankh"

/** A card on the start screen. With a [label] it is the last conversation: one line, and outlined. */
@Composable
private fun StartCard(text: String, onClick: () -> Unit, label: String? = null) {
    Surface(
        onClick = onClick,
        shape = RoundedCornerShape(KalivTokens.Radius.card),
        color = KalivTheme.colors.surfaceDim,
        border = label?.let { androidx.compose.foundation.BorderStroke(KalivTokens.Layout.hairline, KalivTheme.colors.hairline) },
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 17.dp, vertical = 15.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Column(Modifier.weight(1f)) {
                if (label != null) {
                    Text(label, style = KalivType.Secondary, color = KalivTheme.colors.accentSoft)
                    Spacer(Modifier.height(2.dp))
                }
                Text(
                    text,
                    style = TextStyle(
                        fontFamily = KalivType.Inter,
                        fontWeight = FontWeight.Medium,
                        fontSize = 16.sp,
                    ),
                    color = KalivTheme.colors.textSoft,
                    maxLines = if (label != null) 1 else Int.MAX_VALUE,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Icon(
                painterResource(R.drawable.ic_kaliv_chevron_right),
                contentDescription = null,
                tint = KalivTheme.colors.faint,
                modifier = Modifier.size(16.dp),
            )
        }
    }
}

/** Komposeren: felt paa surface m. hairline, vedhaeft/mic + guld send-FAB 46dp. */
@Composable
fun ChatComposer(
    text: String,
    placeholder: String,
    onAttach: (() -> Unit)?,
    onMic: (() -> Unit)?,
    onSend: () -> Unit,
    sendEnabled: Boolean,
    modifier: Modifier = Modifier,
    busy: Boolean = false,
    onStop: (() -> Unit)? = null,
    micSlot: (@Composable () -> Unit)? = null,
    inputField: (@Composable () -> Unit)? = null,
) {
    Column(
        modifier = modifier
            .fillMaxWidth()
            .padding(start = 15.dp, end = 15.dp, top = 7.dp, bottom = 5.dp)
            .background(
                // Ejerbeslutning (Anders, 14/08): composer-fladen skal vaere sort
                // som canvas i moerkt tema — mockuppen viste surface (brun-varm).
                // Lys tilstand beholder surface.
                if (KalivTheme.colors.isDark) KalivTheme.colors.background else KalivTheme.colors.surface,
                RoundedCornerShape(KalivTokens.Radius.composer),
            )
            .border(
                KalivTokens.Layout.hairline,
                KalivTheme.colors.hairline,
                RoundedCornerShape(KalivTokens.Radius.composer),
            )
            .padding(horizontal = 15.dp, vertical = 12.dp),
    ) {
        if (inputField != null) {
            inputField()
        } else {
            Text(
                text.ifEmpty { placeholder },
                style = TextStyle(fontFamily = KalivType.Inter, fontSize = 17.sp),
                color = if (text.isEmpty()) KalivTheme.colors.faint else KalivTheme.colors.textHigh,
            )
        }
        Spacer(Modifier.height(11.dp))
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (onAttach != null) {
                IconButton(onClick = onAttach, modifier = Modifier.size(KalivTokens.Layout.minTouch)) {
                    Icon(
                        painterResource(R.drawable.ic_kaliv_attach),
                        contentDescription = "Vedh\u00e6ft",
                        tint = KalivTheme.colors.textMuted,
                        modifier = Modifier.size(23.dp),
                    )
                }
            }
            Spacer(Modifier.weight(1f))
            if (micSlot != null) {
                micSlot()
                Spacer(Modifier.width(7.dp))
            } else if (onMic != null) {
                ComposerMic(enabled = true, recording = false, busy = false, onClick = onMic)
                Spacer(Modifier.width(7.dp))
            }
            Surface(
                onClick = { if (busy) onStop?.invoke() else onSend() },
                enabled = sendEnabled || busy,
                modifier = Modifier.size(KalivTokens.Layout.fabSend),
                shape = CircleShape,
                // Mockup: FAB'en er guld ogsaa i hvilende tom-tilstand; enabled
                // gater kun interaktionen, ikke udtrykket (skaerm 13 daemper).
                color = KalivTheme.colors.signal,
                contentColor = KalivTheme.colors.onSignal,
            ) {
                Box(contentAlignment = Alignment.Center) {
                    if (busy) {
                        // Stop-tilstand: kvadrat i ink paa guldet (afbryder svaret).
                        Box(
                            Modifier
                                .size(15.dp)
                                .background(KalivTheme.colors.onSignal, RoundedCornerShape(3.dp))
                                .semantics { contentDescription = "Stop svaret" },
                        )
                    } else {
                        Icon(
                            painterResource(R.drawable.ic_kaliv_send),
                            contentDescription = "Send",
                            modifier = Modifier.size(21.dp),
                        )
                    }
                }
            }
        }
    }
}

/**
 * The composer's microphone. It opens the voice screen in every state, so it is always named
 * "Stemme"; only an idle one also starts a recording.
 */
@Composable
fun ComposerMic(enabled: Boolean, recording: Boolean, busy: Boolean, onClick: () -> Unit) {
    Box(
        Modifier
            .size(KalivTokens.Layout.minTouch)
            .clickable(
                enabled = enabled,
                onClickLabel = if (recording || busy) "Åbn stemme" else "Optag tale",
                role = Role.Button,
                onClick = onClick,
            )
            .semantics { contentDescription = "Stemme" },
        contentAlignment = Alignment.Center,
    ) {
        if (busy) {
            Box(Modifier.size(14.dp).background(KalivTheme.colors.danger, RoundedCornerShape(3.dp)))
        } else {
            Icon(
                painterResource(R.drawable.ic_kaliv_mic),
                contentDescription = null,
                tint = if (recording) KalivTheme.colors.accent else KalivTheme.colors.textMuted,
                modifier = Modifier.size(22.dp),
            )
        }
    }
}
