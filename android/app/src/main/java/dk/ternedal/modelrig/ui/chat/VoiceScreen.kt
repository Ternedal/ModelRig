package dk.ternedal.modelrig.ui.chat

import android.animation.ValueAnimator
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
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
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dk.ternedal.modelrig.R
import dk.ternedal.modelrig.ui.theme.KalivTheme
import dk.ternedal.modelrig.ui.theme.KalivTokens
import dk.ternedal.modelrig.ui.theme.KalivType
import kotlinx.coroutines.delay
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

/** What the voice screen says. Each one follows what the chat is doing; none is a guess. */
enum class VoiceState(val title: String, val button: String) {
    READY("Klar", "Tryk for at tale"),
    LISTENING("Lytter", "Tryk for at sende"),
    THINKING("Tænker", "Tryk for at afbryde"),
    SPEAKING("Taler", "Tryk for at afbryde");

    companion object {
        /** The open microphone first: nothing else may be said while it is on. */
        fun of(recording: Boolean, busy: Boolean, speaking: Boolean): VoiceState = when {
            recording -> LISTENING
            speaking -> SPEAKING
            busy -> THINKING
            else -> READY
        }
    }
}

/**
 * U5-V8b (#2666): the voice screen of the approved design. Stateless; the chat owns the turn.
 * [heard] is what the rig heard in this turn, [saying] the sentence that is being played, and
 * [error] why the last one came to nothing: the chat's own line for it is under this screen.
 */
@Composable
fun VoiceOverlayContent(
    state: VoiceState,
    viaCloud: Boolean,
    heard: String,
    saying: String,
    error: String?,
    onMainTap: () -> Unit,
    onClose: () -> Unit,
    modifier: Modifier = Modifier,
    motion: Boolean = ValueAnimator.areAnimatorsEnabled(),
) {
    // The breath between two sentences is not a new thought: without this the mark, and TalkBack with
    // it, would say "Tænker" and "Taler" again at every full stop. The words are gone meanwhile.
    var spoke by remember { mutableStateOf(false) }
    LaunchedEffect(state) {
        if (state == VoiceState.THINKING && spoke) delay(BREATH_MS)
        spoke = state == VoiceState.SPEAKING
    }
    VoiceScreenAs(
        if (state == VoiceState.THINKING && spoke) VoiceState.SPEAKING else state,
        viaCloud, heard, if (state == VoiceState.SPEAKING) saying else "", error, onMainTap, onClose, modifier, motion,
    )
}

private const val BREATH_MS = 400L

@Composable
private fun VoiceScreenAs(
    state: VoiceState,
    viaCloud: Boolean,
    heard: String,
    saying: String,
    error: String?,
    onMainTap: () -> Unit,
    onClose: () -> Unit,
    modifier: Modifier,
    motion: Boolean,
) {
    val c = KalivTheme.colors
    val gold = if (c.isDark) KalivTokens.Ember.gold else KalivTokens.Light.accent
    Column(Modifier.fillMaxSize().background(c.background).then(modifier)) {
        Row(Modifier.fillMaxWidth().padding(start = 24.dp, end = 12.dp, top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(
                painterResource(if (viaCloud) R.drawable.ic_kaliv_cloud else R.drawable.ic_kaliv_shield),
                contentDescription = null, tint = if (viaCloud) c.signal else gold, modifier = Modifier.size(17.dp),
            )
            Spacer(Modifier.width(8.dp))
            Text(
                if (viaCloud) "Via cloud" else "Din rig",
                style = TextStyle(fontFamily = KalivType.Inter, fontWeight = FontWeight.Medium, fontSize = 14.sp),
                color = c.textHigh, modifier = Modifier.weight(1f),
            )
            Box(
                Modifier.size(48.dp).clip(CircleShape)
                    .clickable(role = Role.Button, onClick = onClose).semantics { contentDescription = "Luk stemme" },
                contentAlignment = Alignment.Center,
            ) {
                Icon(painterResource(R.drawable.ic_kaliv_close), contentDescription = null, tint = c.textSoft, modifier = Modifier.size(24.dp))
            }
        }

        BoxWithConstraints(Modifier.weight(1f).fillMaxWidth()) {
            val room = maxHeight
            val across = maxWidth
            // Lying down, the words stand beside the mark: below it there is no room for them.
            val beside = room < 320.dp && across > 480.dp
            val mark: @Composable () -> Unit = {
                // 300 dp as drawn; smaller where the words need the room.
                VoiceMark(state, motion, minOf(300.dp, across - 48.dp, room * (if (beside) 1f else .58f)).coerceAtLeast(96.dp))
            }
            val words = Modifier.verticalScroll(rememberScrollState()).heightIn(min = room)
            if (beside) {
                Row(Modifier.fillMaxSize().padding(horizontal = 24.dp), verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.weight(1f), contentAlignment = Alignment.Center) { mark() }
                    Column(words.weight(1f), Arrangement.Center, Alignment.CenterHorizontally) { VoiceWords(state, heard, saying, error) }
                }
            } else {
                Column(words.fillMaxWidth().padding(horizontal = 24.dp), Arrangement.Center, Alignment.CenterHorizontally) {
                    mark()
                    Spacer(Modifier.height(8.dp))
                    VoiceWords(state, heard, saying, error)
                }
            }
        }

        // The words belong to the button: one target, read once.
        Column(
            Modifier.align(Alignment.CenterHorizontally).padding(top = 8.dp, bottom = 16.dp).clip(RoundedCornerShape(24.dp))
                .clickable(role = Role.Button, onClick = onMainTap).padding(horizontal = 24.dp, vertical = 12.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            val ink = KalivTokens.Gold.on
            Box(
                Modifier.size(84.dp).background(if (c.isDark) KalivTokens.Ember.gold else KalivTokens.Gold.fill, CircleShape),
                contentAlignment = Alignment.Center,
            ) {
                when (state) {
                    VoiceState.READY -> Icon(painterResource(R.drawable.ic_kaliv_mic), null, tint = ink, modifier = Modifier.size(36.dp))
                    VoiceState.LISTENING -> Icon(painterResource(R.drawable.ic_kaliv_send), null, tint = ink, modifier = Modifier.size(34.dp))
                    else -> Box(Modifier.size(24.dp).background(ink, RoundedCornerShape(5.dp)))
                }
            }
            Spacer(Modifier.height(12.dp))
            Text(
                state.button, style = TextStyle(fontFamily = KalivType.Inter, fontSize = 15.sp, lineHeight = 20.sp),
                color = c.textMuted, textAlign = TextAlign.Center,
            )
        }
    }
}

@Composable
private fun VoiceWords(state: VoiceState, heard: String, saying: String, error: String?) {
    val c = KalivTheme.colors
    Text(
        state.title,
        style = TextStyle(fontFamily = KalivType.EbGaramond, fontWeight = FontWeight.Medium, fontSize = 38.sp, lineHeight = 44.sp),
        color = c.textHigh, textAlign = TextAlign.Center,
        modifier = Modifier.semantics { heading(); liveRegion = LiveRegionMode.Polite },
    )
    Spacer(Modifier.height(16.dp))
    val (caption, words) = when (state) {
        VoiceState.READY -> "Mikrofonen er slukket" to error.orEmpty()
        VoiceState.LISTENING -> "Sig, hvad du vil vide" to ""
        VoiceState.THINKING -> (if (heard.isBlank()) "" else "Du sagde") to heard
        VoiceState.SPEAKING -> "Kaliv" to saying
    }
    val isError = state == VoiceState.READY && words.isNotEmpty()
    Column(Modifier.widthIn(max = 480.dp).heightIn(min = 96.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        if (caption.isNotEmpty()) Text(
            caption, style = TextStyle(fontFamily = KalivType.Inter, fontSize = 14.sp, lineHeight = 20.sp),
            color = c.textMuted, textAlign = TextAlign.Center,
        )
        if (words.isNotEmpty()) Text(
            words, style = TextStyle(fontFamily = KalivType.Inter, fontSize = 18.sp, lineHeight = 27.sp),
            color = if (isError) c.danger else c.textBody, textAlign = TextAlign.Center,
            modifier = Modifier.padding(top = 4.dp).semantics { if (isError) liveRegion = LiveRegionMode.Polite },
        )
    }
}

private const val TICKS = 75

/**
 * The ankh and what is around it, drawn on the design's 300 units. Klar: a still, faint disc.
 * Lytter: ticks. Tænker: an arc that circles. Taler: rings like a voice. The movement is a sign of
 * the state and does not measure the sound. Without animations each state keeps its own still shape.
 */
@Composable
private fun VoiceMark(state: VoiceState, motion: Boolean, side: Dp) {
    val dark = KalivTheme.colors.isDark
    val gold = if (dark) KalivTokens.Ember.gold else KalivTokens.Light.accent
    val blue = if (dark) KalivTokens.Signal.core else KalivTokens.Signal.deep
    val period = when (state) {
        VoiceState.READY -> null
        VoiceState.LISTENING -> 550
        VoiceState.THINKING -> 1400
        VoiceState.SPEAKING -> 1100
    }
    // Read in the draw phase only: a frame redraws the mark without recomposing the screen.
    val phase = if (motion && period != null) {
        val turns = state == VoiceState.THINKING
        rememberInfiniteTransition(label = "voice").animateFloat(
            0f, 1f,
            infiniteRepeatable(
                tween(period, easing = if (turns) LinearEasing else FastOutSlowInEasing),
                if (turns) RepeatMode.Restart else RepeatMode.Reverse,
            ),
            label = "voice-${state.name}",
        )
    } else null
    Box(
        Modifier.size(side).drawWithCache {
            val u = size.minDimension / 300f
            val mid = Offset(size.width / 2f, size.height / 2f)
            fun around(angle: Double, r: Float) = Offset(mid.x + u * r * cos(angle).toFloat(), mid.y + u * r * sin(angle).toFloat())
            val glow = Brush.radialGradient(listOf(KalivTokens.Signal.deep.copy(alpha = if (dark) .30f else .16f), Color.Transparent), mid, 150f * u)
            val rings = if (state == VoiceState.SPEAKING) List(10) { i -> voiceRing(i, ::around) } else emptyList()
            onDrawBehind {
                if (state == VoiceState.READY) {
                    drawCircle(gold.copy(alpha = .10f), 97f * u, mid)
                    return@onDrawBehind
                }
                drawCircle(glow, 150f * u, mid)
                if (state != VoiceState.SPEAKING) drawCircle(gold.copy(alpha = .7f), 96f * u, mid, style = Stroke(1.2f * u))
                when (state) {
                    VoiceState.LISTENING -> scale(phase?.let { .9f + .14f * it.value } ?: 1f, mid) {
                        repeat(TICKS) { i ->
                            val a = 2 * PI * i / TICKS
                            // Uneven lengths, the same each time: 8 to 36 units.
                            val length = 8f + 28f * (.5f + .5f * sin(7 * a + 2 * sin(3 * a)).toFloat())
                            drawLine(blue, around(a, 106f), around(a, 106f + length), 2.4f * u, StrokeCap.Round)
                        }
                    }
                    VoiceState.THINKING -> {
                        val r = 108f * u
                        if (phase == null) {
                            drawCircle(blue, r, mid, style = Stroke(3f * u, pathEffect = PathEffect.dashPathEffect(floatArrayOf(12f * u, 12f * u))))
                        } else {
                            drawCircle(blue.copy(alpha = .22f), r, mid, style = Stroke(3f * u))
                            drawArc(
                                blue, phase.value * 360f, 122f, useCenter = false, topLeft = Offset(mid.x - r, mid.y - r),
                                size = Size(2 * r, 2 * r), style = Stroke(3f * u, cap = StrokeCap.Round),
                            )
                        }
                    }
                    else -> {
                        val alpha = phase?.let { .45f + .55f * it.value } ?: 1f
                        rings.forEachIndexed { i, ring ->
                            drawPath(ring, (if (i < 5) gold else blue.copy(alpha = .75f)).let { it.copy(alpha = it.alpha * alpha) }, style = Stroke(1.3f * u))
                        }
                    }
                }
            }
        },
        contentAlignment = Alignment.Center,
    ) {
        Image(painterResource(R.drawable.kaliv_ankh_gold), contentDescription = null, modifier = Modifier.height(side * (112f / 300f)))
    }
}

/** One closed, uneven ring. Five in gold and five in blue, each a little off the one before. */
private fun voiceRing(i: Int, around: (Double, Float) -> Offset): Path = Path().apply {
    val shift = (i % 5) * .11 + if (i < 5) 0.0 else 1.3
    val steps = 120
    repeat(steps) { s ->
        val a = 2 * PI * s / steps
        val r = 104f + (7 * sin(3 * a + shift) + 5 * sin(5 * a - 2 * shift) + 3 * sin(8 * a + 3 * shift)).toFloat() + (i % 5) * 1.2f
        val p = around(a, r)
        if (s == 0) moveTo(p.x, p.y) else lineTo(p.x, p.y)
    }
    close()
}
