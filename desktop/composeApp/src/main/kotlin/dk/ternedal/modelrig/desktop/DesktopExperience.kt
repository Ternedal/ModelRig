package dk.ternedal.modelrig.desktop

import androidx.compose.animation.core.*
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlin.math.*

/** Normal desktop only. Generated mobile tokens and developer surfaces keep their own palettes. */
internal val midnight = KalivDark.copy(
    Graphite = Color(0xFF080D19), Surface = Color(0xFF0F1728), SurfaceHigh = Color(0xFF19253B),
    CodeSurface = Color(0xFF060C16), Border = Color(0xFF293950),
    Signal = Color(0xFF61E4DC), Highlight = Color(0xFF92F5ED), Amber = Color(0xFFFFCE86),
    TextHigh = Color(0xFFF0F5FF), TextMuted = Color(0xFFA6B7CD),
    Danger = Color(0xFFFF939E), Success = Color(0xFF76E7B8), Warning = Color(0xFFFFCF86),
    ShellTitleBar = Color(0xFF0B1221), ShellRail = Color(0xFF0B1221), ShellPanel = Color(0xFF0F1728),
    ShellTitleText = Color(0xFFF0F5FF), ShellSubtitleText = Color(0xFFA6B7CD),
    ShellInactiveText = Color(0xFFB7C7DE), ShellLiveText = Color(0xFFFFCF86),
)

internal val daylight = KalivLight.copy(
    Graphite = Color(0xFFF3F7FC), Surface = Color.White, SurfaceHigh = Color(0xFFE6EFF8),
    CodeSurface = Color(0xFFE5EEF5), Border = Color(0xFFC9D8E9),
    Signal = Color(0xFF00665F), Highlight = Color(0xFF005E65), Amber = Color(0xFF83530C),
    TextHigh = Color(0xFF12223A), TextMuted = Color(0xFF475B74),
    Danger = Color(0xFFA12A40), Success = Color(0xFF126644), Warning = Color(0xFF805308),
    ShellTitleBar = Color(0xFFFDFEFF), ShellRail = Color(0xFFFDFEFF), ShellPanel = Color.White,
    ShellTitleText = Color(0xFF12223A), ShellSubtitleText = Color(0xFF475B74),
    ShellInactiveText = Color(0xFF3F5773), ShellLiveText = Color(0xFF805308),
)

@Composable
internal fun DesktopExperienceTheme(dark: Boolean, content: @Composable () -> Unit) {
    val c = if (dark) midnight else daylight
    val scheme = (if (dark) darkColorScheme() else lightColorScheme()).copy(
        primary = c.Signal, onPrimary = c.Graphite, secondary = c.Highlight, onSecondary = c.Graphite,
        primaryContainer = c.SurfaceHigh, onPrimaryContainer = c.TextHigh,
        secondaryContainer = c.SurfaceHigh, onSecondaryContainer = c.TextHigh,
        surface = c.Surface, onSurface = c.TextHigh, background = c.Graphite, onBackground = c.TextHigh,
        surfaceVariant = c.SurfaceHigh, onSurfaceVariant = c.TextMuted, surfaceTint = c.Signal,
        surfaceContainer = c.Surface, surfaceContainerLow = c.Graphite, surfaceContainerHigh = c.Surface,
        surfaceContainerHighest = c.SurfaceHigh, outline = c.TextMuted, outlineVariant = c.Border, error = c.Danger,
    )
    CompositionLocalProvider(LocalKalivColors provides c) {
        MaterialTheme(colorScheme = scheme, content = content)
    }
}

internal enum class StudioIcon {
    Chat, History, Agent, Documents, Models, Log, Control, Settings, Moon, Sun, Arrow, Plus, Shield, Tools, Down
}

/** One stroke weight in device-independent units. Labels live on the controls. */
@Composable
internal fun LineIcon(icon: StudioIcon, tint: Color, modifier: Modifier = Modifier) {
    Canvas(modifier.size(19.dp)) {
        scale(size.minDimension / 24f, pivot = Offset.Zero) {
            val stroke = Stroke(1.7f, cap = StrokeCap.Round, join = StrokeJoin.Round)
            fun line(vararg p: Int) {
                val path = Path().apply {
                    moveTo(p[0].toFloat(), p[1].toFloat())
                    for (i in 2 until p.size step 2) lineTo(p[i].toFloat(), p[i + 1].toFloat())
                }
                drawPath(path, tint, style = stroke)
            }
            fun ring(x: Int, y: Int, r: Float) = drawCircle(tint, r, Offset(x.toFloat(), y.toFloat()), style = stroke)
            fun rect(x: Float, y: Float, w: Float, h: Float, r: Float = 2f) =
                drawRoundRect(tint, Offset(x, y), Size(w, h), CornerRadius(r), style = stroke)
            when (icon) {
                StudioIcon.Chat -> {
                    drawPath(Path().apply {
                        moveTo(4f, 20f); lineTo(5f, 15f)
                        cubicTo(-2f, 2f, 21f, -2f, 21f, 11f)
                        cubicTo(21f, 17f, 15f, 20f, 9f, 18f); close()
                    }, tint, style = stroke)
                    line(9,11,15,11)
                }
                StudioIcon.History -> {
                    drawArc(tint, 205f, 285f, false, Offset(3f,3f), Size(18f,18f), style = stroke)
                    line(3,4,3,9,8,9); line(12,7,12,12,15,14)
                }
                StudioIcon.Agent -> {
                    line(10,4,12,10,18,12,12,14,10,20,8,14,2,12,8,10,10,4)
                    line(18,2,18,8); line(15,5,21,5)
                }
                StudioIcon.Documents -> { rect(5f,3f,14f,18f); line(9,8,15,8); line(9,12,15,12); line(9,16,12,16) }
                StudioIcon.Models -> {
                    line(2,8,12,3,22,8,12,13,2,8); line(2,12,12,17,22,12); line(2,16,12,21,22,16)
                }
                StudioIcon.Log -> { line(2,12,7,12,10,4,14,20,17,12,22,12) }
                StudioIcon.Control -> { for (x in listOf(3f,14f)) for (y in listOf(3f,14f)) rect(x,y,7f,7f) }
                StudioIcon.Settings -> {
                    line(3,7,7,7); ring(10,7,3f); line(13,7,21,7)
                    line(3,17,11,17); ring(14,17,3f); line(17,17,21,17)
                }
                StudioIcon.Moon -> drawPath(Path().apply {
                    moveTo(20f,15f); cubicTo(10f,25f,-2f,9f,11f,3f)
                    cubicTo(9f,10f,13f,16f,20f,15f); close()
                }, tint, style = stroke)
                StudioIcon.Sun -> {
                    ring(12,12,4f)
                    repeat(8) { rotate(it*45f, Offset(12f,12f)) { line(12,2,12,4) } }
                }
                StudioIcon.Arrow -> { line(5,11,12,4,19,11); line(12,4,12,20) }
                StudioIcon.Plus -> { line(5,12,19,12); line(12,5,12,19) }
                StudioIcon.Shield -> { line(12,2,20,5,20,12,17,18,12,22,7,18,4,12,4,5,12,2); line(9,12,11,14,15,10) }
                StudioIcon.Tools -> { rect(3f,7f,18f,13f); line(9,7,9,4,15,4,15,7); line(3,12,21,12); line(12,12,12,15) }
                StudioIcon.Down -> line(6,9,12,15,18,9)
            }
        }
    }
}

@Composable
internal fun StudioAction(
    label: String, icon: StudioIcon? = null, modifier: Modifier = Modifier,
    active: Boolean = false, enabled: Boolean = true, dropdown: Boolean = false,
    onClick: () -> Unit,
) {
    val c = KalivTheme.colors
    val ink = if (active) c.Signal else c.ShellInactiveText
    Row(
        modifier.clip(RoundedCornerShape(10.dp))
            .background(if (active) c.Signal.copy(alpha = 0.11f) else Color.Transparent)
            .semantics { selected = active }
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .heightIn(min = 40.dp).padding(horizontal = 12.dp, vertical = 6.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (icon != null) LineIcon(icon, if (enabled) ink else c.TextMuted)
        Text(label, color = if (enabled) ink else c.TextMuted, fontWeight = FontWeight.Medium,
            modifier = Modifier.weight(1f, fill = false), fontSize = 14.sp,
            maxLines = 1, softWrap = false, overflow = TextOverflow.Ellipsis)
        if (dropdown) LineIcon(StudioIcon.Down, ink, Modifier.size(14.dp))
    }
}

@Composable
internal fun WorkspaceMark(size: Int) {
    val c = KalivTheme.colors
    kalivSymbolPainter(c.isDark)?.let { painter ->
        Image(painter, contentDescription = null, modifier = Modifier.size(size.dp),
            colorFilter = ColorFilter.tint(if (c.isDark) Color(0xFFA2F9F4) else c.Signal))
    }
}

/** A decorative optical field. No microphone, connection or inference state is implied. */
@Composable
internal fun KalivField(modifier: Modifier = Modifier, motion: Boolean = true) {
    val c = KalivTheme.colors
    val aqua = if (c.isDark) Color(0xFF48FAEF) else Color(0xFF009EAB)
    val iris = if (c.isDark) Color(0xFF9680FF) else Color(0xFF7061D9)
    val phase = if (motion && androidx.compose.ui.platform.LocalWindowInfo.current.isWindowFocused) {
        rememberInfiniteTransition(label = "Kaliv").animateFloat(
            0f, 1f, infiniteRepeatable(tween(19000, easing = LinearEasing)), label = "Orbit",
        )
    } else null
    Box(modifier, contentAlignment = Alignment.Center) {
        Canvas(Modifier.fillMaxSize()) {
            val r = size.height * .32f
            val t = (2 * PI * (phase?.value ?: .06f)).toFloat()
            val center = this.center
            val horizon = Brush.horizontalGradient(listOf(
                aqua.copy(alpha = 0f), aqua, Color(0xFF6BCAFF), iris, iris.copy(alpha = 0f)
            ))
            drawCircle(Brush.radialGradient(listOf(aqua.copy(alpha = .14f), Color.Transparent), center, r * 2.8f), r * 2.8f)
            // Fine wave fronts beneath the lens, in opposing phases.
            for (j in 0..30) {
                val k = j / 30f
                val wave = Path()
                for (i in 0..170) {
                    val x = i / 170f
                    val d = x - .5f
                    val y = center.y + r * (.41f * sin(d * 15f + k * 2.8f + t) +
                        .23f * cos(d * 26f - k * 2f - t) + (k - .5f) * .55f)
                    if (i == 0) wave.moveTo(0f,y) else wave.lineTo(x * size.width,y)
                }
                drawPath(wave, horizon, alpha = .12f + .18f * k, style = Stroke(.65.dp.toPx()))
            }
            val corona = Brush.sweepGradient(listOf(aqua, iris, aqua, iris, aqua), center)
            drawCircle(c.Graphite, r * .98f)
            drawCircle(Brush.radialGradient(listOf(c.Surface, c.Graphite, aqua.copy(alpha = .35f)),
                center - Offset(.13f * r,.14f * r), 1.18f * r), r)
            rotate(t * 57.29578f) {
                repeat(19) { j ->
                    val path = Path()
                    for (i in 0..112) {
                        val a = (i * 2 * PI / 112).toFloat()
                        val rad = r * (1f + .12f * sin(3*a + j*.22f) + .051f * cos(5*a - j*.14f))
                        val v = center + Offset(cos(a),sin(a)) * rad
                        if (i == 0) path.moveTo(v.x,v.y) else path.lineTo(v.x,v.y)
                    }
                    drawPath(path, corona, alpha = .54f, style = Stroke(.82.dp.toPx()))
                }
                repeat(120) { i ->
                    val a = i * .05236f
                    val radius = r * (1.29f + .08f * sin(5*a))
                    drawCircle(if (i % 5 == 0) aqua else iris, if (i%5==0) 1.2.dp.toPx() else .72.dp.toPx(),
                        center + Offset(cos(a),sin(a))*radius, alpha = .69f)
                }
            }
        }
        BoxWithConstraints(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            WorkspaceMark((maxHeight.value * .42f).roundToInt())
        }
    }
}
