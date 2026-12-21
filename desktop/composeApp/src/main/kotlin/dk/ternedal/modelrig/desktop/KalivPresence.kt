package dk.ternedal.modelrig.desktop

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import kotlin.math.PI
import kotlin.math.sin

/**
 * What Kaliv is doing, as the rail's ankh shows it (#2646 Opfølgning A).
 *
 * Every state has a real source in the conversation's own turn, and no state is shown without
 * one (the dead-button rule):
 *  - [Thinking]: a turn is in flight and no answer text is streaming: a sent message waiting for
 *    its answer, a tools turn, and the rig working on after an approved tool confirmation
 *    (Codex review 6439721799);
 *  - [Speaking]: answer text is streaming in;
 *  - [Rest]: no turn is in flight, also while a tool confirmation waits for the user.
 * "Listening" from the design is left out: the desktop has no microphone path, so it would be a
 * state without a source.
 */
internal enum class KalivPresence(val description: String) {
    Rest("Kaliv hviler"),
    Thinking("Kaliv tænker"),
    Speaking("Kaliv svarer"),
}

/**
 * The presence while the workspace's turn flag is [busy] (set for the whole of a send and of a
 * tool confirmation's continuation) and its newest message is ([role], [streaming], [text]),
 * role null when there is none. A streaming assistant message is a turn in flight too. Without
 * either, it is rest: a user message alone, a finished answer, an error, a waiting confirmation.
 */
internal fun kalivPresenceOf(busy: Boolean, role: String?, streaming: Boolean, text: String): KalivPresence {
    val answering = role == "assistant" && streaming
    return when {
        answering && text.isNotEmpty() -> KalivPresence.Speaking
        busy || answering -> KalivPresence.Thinking
        else -> KalivPresence.Rest
    }
}

/**
 * The ankh with its state. Rest draws a still, faint Ember glow and never animates, so an idle
 * window draws no frames for it. Thinking circles a Signal-blue arc; Speaking lets an Ember and
 * Signal ring breathe with the answer. They move only with motion on and the window focused;
 * otherwise each state has its own still form (a dashed blue ring, a solid gold ring), so the
 * state stays readable with reduced motion.
 */
@Composable
internal fun KalivPresenceMark(
    size: Int,
    presence: KalivPresence,
    motion: Boolean,
    focused: Boolean = LocalWindowInfo.current.isWindowFocused,
) {
    val c = KalivTheme.colors
    val gold = if (c.isDark) Ember.gold else KalivTokens.Light.accent
    val blue = if (c.isDark) LaserSignal.core else LaserSignal.deep
    val animate = motion && focused && presence != KalivPresence.Rest
    val phase = if (animate) {
        rememberInfiniteTransition(label = "presence").animateFloat(
            0f, 1f, infiniteRepeatable(tween(if (presence == KalivPresence.Thinking) 1400 else 2200, easing = LinearEasing)),
            label = "presence-phase",
        ).value
    } else null
    Box(Modifier.size(size.dp).semantics { contentDescription = presence.description }, contentAlignment = Alignment.Center) {
        Canvas(Modifier.fillMaxSize()) {
            val r = this.size.minDimension / 2f
            val ring = 1.6.dp.toPx()
            when (presence) {
                KalivPresence.Rest ->
                    drawCircle(Brush.radialGradient(listOf(gold.copy(alpha = .22f), Color.Transparent), center, r), r)
                KalivPresence.Thinking -> if (phase != null) {
                    drawArc(Brush.sweepGradient(listOf(blue.copy(alpha = 0f), blue), center), phase * 360f, 270f,
                        useCenter = false, topLeft = Offset(ring, ring),
                        size = androidx.compose.ui.geometry.Size(2 * (r - ring), 2 * (r - ring)),
                        style = Stroke(ring, cap = StrokeCap.Round))
                } else {
                    drawCircle(blue, r - ring, style = Stroke(ring,
                        pathEffect = PathEffect.dashPathEffect(floatArrayOf(3.dp.toPx(), 3.dp.toPx()))))
                }
                KalivPresence.Speaking -> {
                    val breath = if (phase != null) (.5f + .5f * sin(2 * PI * phase).toFloat()) else .5f
                    drawCircle(blue.copy(alpha = .25f + .35f * breath), r - ring / 2, style = Stroke(ring * (1f + breath)))
                    drawCircle(gold, r - 2.5f * ring, style = Stroke(ring))
                }
            }
        }
        WorkspaceMark((size * .72f).toInt())
    }
}
