package dk.ternedal.modelrig.ui.chat

import android.animation.ValueAnimator
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dk.ternedal.modelrig.R
import dk.ternedal.modelrig.logic.TurnStatus
import dk.ternedal.modelrig.ui.theme.KalivTheme
import dk.ternedal.modelrig.ui.theme.KalivTokens
import dk.ternedal.modelrig.ui.theme.KalivType

/** The ankh moves only while a request is out, and only when Android's animations are on. */
internal fun answerMarkMoves(status: String, motion: Boolean): Boolean = motion && TurnStatus.requestIsOut(status)

/**
 * What the turn is doing while its answer has no words yet (U5-V3, #2666): the ankh and the
 * status in words. It replaces an animated WebP that hid the words on Android 9 and later and
 * moved from the moment the user pressed Send, also for a turn that was then refused.
 *
 * Before the request is sent ([TurnStatus.PREPARING]) the ankh is still and gold. While it is
 * out, a Signal-blue arc circles it; with animations off the arc is a still, dashed ring.
 */
@Composable
fun AnswerStatus(
    status: String,
    modifier: Modifier = Modifier,
    motion: Boolean = ValueAnimator.areAnimatorsEnabled(),
) {
    val c = KalivTheme.colors
    val out = TurnStatus.requestIsOut(status)
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        AnswerMark(out, answerMarkMoves(status, motion))
        Spacer(Modifier.width(12.dp))
        Text(
            status,
            style = TextStyle(fontFamily = KalivType.Inter, fontSize = 15.sp, lineHeight = 21.sp),
            color = when {
                !out -> c.textMuted
                c.isDark -> KalivTokens.Signal.soft
                else -> KalivTokens.Signal.ink
            },
            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
        )
    }
}

@Composable
private fun AnswerMark(out: Boolean, moves: Boolean) {
    val dark = KalivTheme.colors.isDark
    val gold = if (dark) KalivTokens.Ember.gold else KalivTokens.Light.accent
    val blue = if (dark) KalivTokens.Signal.core else KalivTokens.Signal.deep
    // Read in the draw phase only: a frame redraws the mark without recomposing it.
    val turn = if (moves) {
        rememberInfiniteTransition(label = "answer-status").animateFloat(
            0f, 360f, infiniteRepeatable(tween(1400, easing = LinearEasing)), label = "answer-status-turn",
        )
    } else {
        null
    }
    Box(Modifier.size(40.dp), contentAlignment = Alignment.Center) {
        Canvas(Modifier.fillMaxSize()) {
            val line = 2.dp.toPx()
            val r = size.minDimension / 2f - line
            when {
                !out -> drawCircle(Brush.radialGradient(listOf(gold.copy(alpha = .22f), Color.Transparent)))
                turn != null -> drawArc(
                    blue, turn.value, 225f, useCenter = false,
                    topLeft = Offset(center.x - r, center.y - r), size = Size(2 * r, 2 * r),
                    style = Stroke(line, cap = StrokeCap.Round),
                )
                else -> drawCircle(
                    blue, r,
                    style = Stroke(line, pathEffect = PathEffect.dashPathEffect(floatArrayOf(4.dp.toPx(), 4.dp.toPx()))),
                )
            }
        }
        Image(painterResource(R.drawable.kaliv_ankh_gold), contentDescription = null, modifier = Modifier.height(22.dp))
    }
}
