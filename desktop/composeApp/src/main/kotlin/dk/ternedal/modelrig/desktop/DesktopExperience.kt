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
import androidx.compose.ui.draw.drawBehind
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
    // "Vildere" (Anders 20/12): surfaces are tinted glass over KalivBackdrop. Text sits on
    // the glass, whose alpha keeps the darkest backdrop dominant, so contrast holds.
    Graphite = Color(0xFF04060F), Surface = Color(0xD90C1428), SurfaceHigh = Color(0xE6172440),
    CodeSurface = Color(0xF0050A16), Border = Color(0x6B5CF2E6),
    Signal = Color(0xFF5CF2E6), Highlight = Color(0xFFA5FFF8), Amber = Color(0xFFFFCE86),
    TextHigh = Color(0xFFF4F8FF), TextMuted = Color(0xFFAEC0D8),
    Danger = Color(0xFFFF939E), Success = Color(0xFF76E7B8), Warning = Color(0xFFFFCF86),
    ShellTitleBar = Color(0x00000000), ShellRail = Color(0xB3070C1C), ShellPanel = Color(0xD90C1428),
    ShellTitleText = Color(0xFFF4F8FF), ShellSubtitleText = Color(0xFFAEC0D8),
    ShellInactiveText = Color(0xFFC3D2E8), ShellLiveText = Color(0xFFFFCF86),
)

internal val daylight = KalivLight.copy(
    Graphite = Color(0xFFF2F6FD), Surface = Color(0xE6FFFFFF), SurfaceHigh = Color(0xEDE7EFFA),
    CodeSurface = Color(0xF2E5EEF5), Border = Color(0x8C7FA6C9),
    Signal = Color(0xFF00665F), Highlight = Color(0xFF005E65), Amber = Color(0xFF83530C),
    TextHigh = Color(0xFF0F1E36), TextMuted = Color(0xFF41566F),
    Danger = Color(0xFFA12A40), Success = Color(0xFF126644), Warning = Color(0xFF805308),
    ShellTitleBar = Color(0x00FFFFFF), ShellRail = Color(0xB8FFFFFF), ShellPanel = Color(0xE6FFFFFF),
    ShellTitleText = Color(0xFF0F1E36), ShellSubtitleText = Color(0xFF41566F),
    ShellInactiveText = Color(0xFF3B526E), ShellLiveText = Color(0xFF805308),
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
    val glow = if (c.isDark) Brush.horizontalGradient(listOf(c.Signal.copy(alpha = .26f), Color(0x339680FF), Color.Transparent))
        else Brush.horizontalGradient(listOf(c.Signal.copy(alpha = .16f), Color(0x147061D9), Color.Transparent))
    Row(
        modifier.clip(RoundedCornerShape(10.dp))
            .then(if (active) Modifier.background(glow).drawBehind {
                drawRoundRect(c.Signal, Offset(0f, size.height * .2f), Size(3.dp.toPx(), size.height * .6f),
                    CornerRadius(2.dp.toPx()))
                if (c.isDark) drawRoundRect(c.Signal.copy(alpha = .35f), Offset(0f, size.height * .1f),
                    Size(7.dp.toPx(), size.height * .8f), CornerRadius(4.dp.toPx()))
            } else Modifier)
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


/**
 * The whole-window backdrop behind the glass surfaces ("vildere", Anders 20/12): deep space
 * with drifting aurora, a star field and a neon horizon grid in the dark theme; pearl with
 * holographic light in the light theme. Decorative only: no state is implied. Motion stops
 * with the same switch as KalivField and whenever the window is not focused.
 */
@Composable
internal fun KalivBackdrop(motion: Boolean, modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    val c = KalivTheme.colors
    val focused = androidx.compose.ui.platform.LocalWindowInfo.current.isWindowFocused
    val phase = if (motion && focused) {
        rememberInfiniteTransition(label = "Backdrop").animateFloat(
            0f, 1f, infiniteRepeatable(tween(60000, easing = LinearEasing)), label = "Drift",
        ).value
    } else .18f
    val stars = remember {
        val rnd = java.util.Random(2646)
        List(240) { floatArrayOf(rnd.nextFloat(), rnd.nextFloat() * .78f, .4f + rnd.nextFloat() * 1.3f, rnd.nextFloat()) }
    }
    Box(modifier.fillMaxSize().drawBehind {
        val w = size.width
        val h = size.height
        val t = (2 * PI * phase).toFloat()
        if (c.isDark) {
            drawRect(Brush.verticalGradient(listOf(Color(0xFF02030A), Color(0xFF060B1E), Color(0xFF0B0724))))
            fun aurora(color: Color, x: Float, y: Float, r: Float) =
                drawCircle(Brush.radialGradient(listOf(color, Color.Transparent), Offset(x, y), r), r, Offset(x, y))
            aurora(Color(0x5534F5E8), w * (.18f + .05f * sin(t)), h * (.16f + .04f * cos(t)), w * .42f)
            aurora(Color(0x4D8A5CFF), w * (.82f + .04f * cos(t * 2)), h * (.22f + .05f * sin(t)), w * .38f)
            aurora(Color(0x33FF4FD8), w * (.58f + .06f * sin(t * 3)), h * (.96f), w * .35f)
            aurora(Color(0x2238A8FF), w * .4f, h * .45f, w * .5f)
            // Aurora ribbons.
            for (band in 0..2) {
                val ribbon = Path()
                for (i in 0..120) {
                    val x = i / 120f
                    val y = h * (.12f + band * .06f) + h * .05f * sin(x * 7f + t + band) + h * .025f * cos(x * 13f - t * 2)
                    if (i == 0) ribbon.moveTo(0f, y) else ribbon.lineTo(x * w, y)
                }
                drawPath(ribbon, Brush.horizontalGradient(listOf(Color.Transparent, Color(0xFF48FAEF), Color(0xFF9680FF),
                    Color(0xFFFF5FD2), Color.Transparent)), alpha = .10f, style = Stroke((18 - band * 5).dp.toPx(),
                    cap = StrokeCap.Round))
            }
            // Stars, twinkling.
            for (s in stars) {
                val a = (.25f + .55f * (.5f + .5f * sin(t * 6 + s[3] * 40f))).coerceIn(0f, 1f)
                drawCircle(if (s[3] > .85f) Color(0xFFB9A8FF) else Color(0xFFDDFBFF), s[2], Offset(s[0] * w, s[1] * h), alpha = a)
            }
            // Neon horizon grid in perspective.
            val horizon = h * .74f
            val grid = Color(0xFF5CF2E6)
            for (i in 0..10) {
                val k = ((i + phase * 10f) % 10f) / 10f
                val y = horizon + (h - horizon) * k * k
                drawLine(grid, Offset(0f, y), Offset(w, y), 1f, alpha = .05f + .16f * k)
            }
            for (i in -14..14) {
                val x0 = w / 2 + i * w * .018f
                val x1 = w / 2 + i * w * .16f
                drawLine(grid, Offset(x0, horizon), Offset(x1, h), 1f, alpha = .10f)
            }
            drawRect(Brush.verticalGradient(listOf(Color.Transparent, Color(0x9902030A)), horizon, h), Offset(0f, horizon),
                Size(w, h - horizon))
        } else {
            drawRect(Brush.verticalGradient(listOf(Color(0xFFF7FAFF), Color(0xFFEEF3FD), Color(0xFFF5F0FF))))
            fun glow(color: Color, x: Float, y: Float, r: Float) =
                drawCircle(Brush.radialGradient(listOf(color, Color.Transparent), Offset(x, y), r), r, Offset(x, y))
            glow(Color(0x5C7BEFE6), w * (.16f + .05f * sin(t)), h * .14f, w * .42f)
            glow(Color(0x4DB8A6FF), w * (.86f + .04f * cos(t)), h * .2f, w * .38f)
            glow(Color(0x40FFB8E6), w * (.6f + .05f * sin(t * 2)), h * .98f, w * .36f)
            for (band in 0..2) {
                val ribbon = Path()
                for (i in 0..120) {
                    val x = i / 120f
                    val y = h * (.1f + band * .07f) + h * .05f * sin(x * 6f + t + band)
                    if (i == 0) ribbon.moveTo(0f, y) else ribbon.lineTo(x * w, y)
                }
                drawPath(ribbon, Brush.horizontalGradient(listOf(Color.Transparent, Color(0xFF00B8B0), Color(0xFF8D7BFF),
                    Color(0xFFFF7AC8), Color.Transparent)), alpha = .08f, style = Stroke((16 - band * 4).dp.toPx(),
                    cap = StrokeCap.Round))
            }
            val horizon = h * .76f
            for (i in 0..8) {
                val k = ((i + phase * 8f) % 8f) / 8f
                drawLine(Color(0xFF7061D9), Offset(0f, horizon + (h - horizon) * k * k), Offset(w, horizon + (h - horizon) * k * k),
                    1f, alpha = .04f + .08f * k)
            }
        }
    }) { content() }
}
