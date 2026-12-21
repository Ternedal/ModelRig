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
 * Every state has a real source in the turn, and no state is shown without one (the dead-button
 * rule). The source is the answering request ([AnswerTurn]; ChatGPT 6439849536/6440059147 P2-A2):
 * not the bubble the chat shows at once, which also stands for a turn that admission or a later
 * local check may still refuse.
 *  - [Thinking]: a request for the answer is out and no answer text is streaming: a sent turn
 *    waiting for its answer, a tools turn, an approved confirmation's continuation (Codex 6439721799);
 *  - [Speaking]: a request for the answer is out and answer text is streaming in;
 *  - [Rest]: no request for the answer is out: before admission, during the binding check and the
 *    rig's preflight, after a refusal, while storing, while a confirmation waits for the user.
 * "Listening" from the design is left out: the desktop has no microphone path, so it would be a
 * state without a source.
 */
internal enum class KalivPresence(val description: String) {
    Rest("Kaliv hviler"),
    Thinking("Kaliv tænker"),
    Speaking("Kaliv svarer"),
}

/**
 * The one lifecycle of "a request for Kaliv's answer is out" (ChatGPT 6439908603 P2-A3,
 * 6440059147 P2-A2). Exactly the answering requests run in [during]: the chat request (local, or
 * the cloud on a cloud route or fallback: Kaliv's activity, not necessarily inference on the rig),
 * the RAG request, the tools turn and a confirmation's continuation. Admission, the binding check,
 * the rig's preflight, the read-only marks and storing are outside it. [answering] is true from
 * the moment one starts until the last has ended, however it ends: an answer, an exception, a
 * cancellation (a blocking request ends when its call returns, not earlier). Requests may overlap
 * (a counter, changed together with the state under one lock), so one ending never clears
 * another still out.
 */
internal class AnswerTurn {
    // P2-A4 (ChatGPT 6440338800): the count and the state change together under one lock, so an
    // ending request can never clear the state while another has just begun.
    private val lock = Any()
    private var active = 0
    private val state = androidx.compose.runtime.mutableStateOf(false)
    val answering: Boolean get() = state.value

    fun <T> during(block: () -> T): T {
        synchronized(lock) { active++; state.value = true }
        try {
            return block()
        } finally {
            synchronized(lock) { active--; state.value = active > 0 }
        }
    }
}

/**
 * The presence while [answering] (a request for the answer is out, [AnswerTurn]) and the newest
 * message is ([role], [streaming], [text]), role null when there is none.
 */
internal fun kalivPresenceOf(answering: Boolean, role: String?, streaming: Boolean, text: String): KalivPresence = when {
    !answering -> KalivPresence.Rest
    role == "assistant" && streaming && text.isNotEmpty() -> KalivPresence.Speaking
    else -> KalivPresence.Thinking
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
    // The phase is read in the draw phase only (ChatGPT 6439849536): an active state redraws the
    // mark each frame without recomposing it.
    val phaseState = if (animate) {
        rememberInfiniteTransition(label = "presence").animateFloat(
            0f, 1f, infiniteRepeatable(tween(if (presence == KalivPresence.Thinking) 1400 else 2200, easing = LinearEasing)),
            label = "presence-phase",
        )
    } else null
    Box(Modifier.size(size.dp).semantics { contentDescription = presence.description }, contentAlignment = Alignment.Center) {
        Canvas(Modifier.fillMaxSize()) {
            val phase = phaseState?.value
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
