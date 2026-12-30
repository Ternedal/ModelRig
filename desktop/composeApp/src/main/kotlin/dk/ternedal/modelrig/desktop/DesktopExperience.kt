package dk.ternedal.modelrig.desktop

import androidx.compose.animation.core.*
import androidx.compose.animation.core.animateFloatAsState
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
import androidx.compose.ui.draw.drawWithCache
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
/*
 * Kaliv's decided expression (DDR-002, Anders 13/12-2026; kaliv.dk): warm black and gold.
 * Gold is identity, mark and primary action; blue is reserved for what is running ("live")
 * and is not used as decoration. Every value comes from the token file (KalivTokens);
 * the only additions are alpha, so the surfaces read as glass over KalivBackdrop
 * ("vildere", Anders 20/12).
 */
internal val midnight = KalivDark.copy(
    Graphite = KalivTokens.Dark.canvas, Surface = KalivTokens.Dark.surface.copy(alpha = .92f),
    // Opaque: warning and danger text on the lighter elevated surface need all of it (BackdropContrastTest).
    SurfaceHigh = KalivTokens.Dark.elevated, CodeSurface = KalivTokens.Dark.sheet.copy(alpha = .94f),
    Border = Ember.gold.copy(alpha = .34f),
    Signal = Ember.gold, Highlight = KalivTokens.Dark.accentSoft, Amber = KalivTokens.Brand.gold,
    TextHigh = KalivTokens.Dark.text, TextMuted = KalivTokens.Dark.muted,
    Danger = KalivTokens.Dark.danger, Success = KalivTokens.Dark.ok, Warning = KalivTokens.Dark.warn,
    ShellTitleBar = KalivTokens.Dark.canvas.copy(alpha = .88f), ShellRail = KalivTokens.Dark.canvas.copy(alpha = .86f),
    ShellPanel = KalivTokens.Dark.surface.copy(alpha = .92f),
    ShellTitleText = KalivTokens.Dark.text, ShellSubtitleText = KalivTokens.Dark.muted,
    ShellInactiveText = KalivTokens.Dark.textSoft, ShellLiveText = KalivTokens.Dark.accentSoft,
)

internal val daylight = KalivLight.copy(
    Graphite = KalivTokens.Light.canvas, Surface = KalivTokens.Light.surface.copy(alpha = .90f),
    SurfaceHigh = KalivTokens.Light.selectedTint.copy(alpha = .94f), CodeSurface = KalivTokens.Light.surfaceDim.copy(alpha = .95f),
    Border = KalivTokens.Light.border,
    Signal = KalivTokens.Light.accent, Highlight = KalivTokens.Light.accentSoft, Amber = KalivTokens.Light.accentSoft,
    TextHigh = KalivTokens.Light.text, TextMuted = KalivTokens.Light.muted,
    // #2646's darker warning text is kept: the panels here are translucent, and light.warn is
    // measured on solid surfaces only.
    Danger = KalivTokens.Light.danger, Success = KalivTokens.Light.ok, Warning = Color(0xFF805308),
    ShellTitleBar = KalivTokens.Light.canvas.copy(alpha = .80f), ShellRail = KalivTokens.Light.surface.copy(alpha = .74f),
    ShellPanel = KalivTokens.Light.surface.copy(alpha = .90f),
    ShellTitleText = KalivTokens.Light.text, ShellSubtitleText = KalivTokens.Light.muted,
    ShellInactiveText = KalivTokens.Light.text, ShellLiveText = Color(0xFF805308),
)

/**
 * Ember and Signal (DDR-002 B1 option 3, 13/12-2026): gold is who Kaliv is, blue is what Kaliv
 * does. Ember is identity, the mark and user actions; Signal is active AI: inference,
 * streaming, perception, tracking. The values come from the token file (DDR-002 item 10), so
 * Android gets the same ones. Signal is BodyRig's four values on main.
 */
internal object Ember {
    val gold = KalivTokens.Ember.gold
}

internal object LaserSignal {
    val core = KalivTokens.Signal.core
    val soft = KalivTokens.Signal.soft
    val deep = KalivTokens.Signal.deep
    val ink = KalivTokens.Signal.ink
}

/** EB Garamond for the wordmark and titles (DDR-002 B4: the Windows client ships it). */
internal val KalivSerif = androidx.compose.ui.text.font.FontFamily(
    androidx.compose.ui.text.platform.Font("fonts/eb_garamond_medium.ttf", FontWeight.Medium),
    androidx.compose.ui.text.platform.Font("fonts/eb_garamond_semibold.ttf", FontWeight.SemiBold),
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
    Chat, History, Agent, Documents, Models, Memory, Log, Control, Settings, Moon, Sun, Arrow, Plus, Shield, Tools, Down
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
                StudioIcon.Memory -> line(6,3,18,3,18,21,12,16,6,21,6,3)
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

/**
 * The active StudioAction's accent glow at its left edge. Light theme: the accent label sits on
 * its own accent glow; at .14 the edge gave 4.32:1 on the canvas (#2657), .06 gives 4.8:1.
 * StudioActionContrastTest pins it.
 */
internal fun studioActionGlowAlpha(dark: Boolean): Float = if (dark) .24f else .06f

@Composable
internal fun StudioAction(
    label: String, icon: StudioIcon? = null, modifier: Modifier = Modifier,
    active: Boolean = false, enabled: Boolean = true, dropdown: Boolean = false,
    onClick: () -> Unit,
) {
    val c = KalivTheme.colors
    val ink = if (active) c.Signal else c.ShellInactiveText
    val glow = Brush.horizontalGradient(listOf(c.Signal.copy(alpha = studioActionGlowAlpha(c.isDark)),
        KalivTokens.Brand.bronze.copy(alpha = if (c.isDark) .12f else .06f), Color.Transparent))
    Row(
        modifier.clip(RoundedCornerShape(10.dp))
            .then(if (active) Modifier.background(glow).drawBehind {
                val laser = if (c.isDark) LaserSignal.core else LaserSignal.ink
                drawRoundRect(laser, Offset(0f, size.height * .2f), Size(3.dp.toPx(), size.height * .6f),
                    CornerRadius(2.dp.toPx()))
                if (c.isDark) drawRoundRect(laser.copy(alpha = .35f), Offset(0f, size.height * .1f),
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
            colorFilter = ColorFilter.tint(if (c.isDark) Ember.gold else c.Signal))
    }
}

/** A decorative optical field. No microphone, connection or inference state is implied. */
@Composable
internal fun KalivField(modifier: Modifier = Modifier, motion: Boolean = true) {
    val c = KalivTheme.colors
    val aqua = if (c.isDark) Ember.gold else KalivTokens.Light.accent
    val iris = if (c.isDark) KalivTokens.Brand.bronze else KalivTokens.Brand.gold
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
                aqua.copy(alpha = 0f), aqua, KalivTokens.Brand.highlight, iris, iris.copy(alpha = 0f)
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
            // God rays of Ember light, turning slowly.
            rotate(t * 8f) {
                repeat(28) { k ->
                    val a = (k * 2 * PI / 28).toFloat()
                    val len = r * (2.6f + .5f * sin(k * 1.7f + t))
                    drawLine(Brush.linearGradient(listOf(aqua.copy(alpha = .22f), Color.Transparent), center,
                        center + Offset(cos(a), sin(a)) * len), center, center + Offset(cos(a), sin(a)) * len,
                        (if (k % 2 == 0) 2.2f else 1f).dp.toPx())
                }
            }
            // Holographic orbitals in Signal blue: tilted rings with travelling sparks.
            val holo = if (c.isDark) LaserSignal.core else LaserSignal.deep
            for (o in 0..2) {
                rotate(o * 60f + t * 57.29578f * (if (o % 2 == 0) .4f else -.3f), center) {
                    val rx = r * (1.55f + o * .22f)
                    val ry = rx * .28f
                    drawOval(holo, center - Offset(rx, ry), Size(rx * 2, ry * 2), alpha = .30f - o * .06f,
                        style = Stroke(1.dp.toPx()))
                    val s = t * (1.6f + o * .5f)
                    drawCircle(holo, 2.4.dp.toPx(), center + Offset(cos(s) * rx, sin(s) * ry), alpha = .9f)
                    drawCircle(holo, 7.dp.toPx(), center + Offset(cos(s) * rx, sin(s) * ry), alpha = .18f)
                }
            }
            val corona = Brush.sweepGradient(listOf(aqua, iris, holo, aqua, iris, aqua), center)
            drawCircle(c.Graphite, r * .98f)
            drawCircle(if (c.isDark) LaserSignal.core else LaserSignal.deep, r * .9f, center,
                alpha = .55f, style = Stroke(1.2.dp.toPx()))
            drawCircle(Brush.radialGradient(listOf(Color.Transparent, (if (c.isDark) LaserSignal.core else LaserSignal.deep)
                .copy(alpha = .22f), Color.Transparent), center, r * .98f), r * .98f, center)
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
internal fun KalivBackdrop(
    motion: Boolean,
    calm: Boolean = false,
    modifier: Modifier = Modifier,
    // Test seams: a fixed phase (static frame) and a forced window focus. Never set in the product.
    fixedPhase: Float? = null,
    focusOverride: Boolean? = null,
    content: @Composable () -> Unit,
) {
    val c = KalivTheme.colors
    val testPhase = LocalBackdropTestPhase.current
    @Suppress("NAME_SHADOWING") val fixedPhase = fixedPhase ?: testPhase
    val focused = focusOverride ?: androidx.compose.ui.platform.LocalWindowInfo.current.isWindowFocused
    // Calm (a conversation is open, or another page): the backdrop steps back to a still,
    // dimmed version of itself, so long work is easy on the eyes and the GPU is left to
    // inference. Full motion only on the start screen, with motion on and the window focused
    // (an unfocused or minimised window never animates).
    val animating = fixedPhase == null && motion && focused && !calm
    val dimTarget = if (calm) BACKDROP_CALM else 1f
    // With motion off or without window focus the calm change is immediate: no animation at
    // all, and a fade already running jumps to its end when focus goes (review P2, #2656).
    val dim: State<Float> = if (motion && focused) {
        animateFloatAsState(dimTarget, tween(KalivTokens.Motion.panelMs * 3), label = "Calm")
    } else rememberUpdatedState(dimTarget)
    // The phase is a State read only inside the draw lambda: a new frame redraws, it never
    // recomposes this function or rebuilds any cached geometry (review P2, #2656).
    val phase: State<Float> = if (animating) {
        rememberInfiniteTransition(label = "Backdrop").animateFloat(
            0f, 1f, infiniteRepeatable(tween(60000, easing = LinearEasing)), label = "Drift",
        )
    } else rememberUpdatedState(fixedPhase ?: .18f)
    val stars = remember {
        val rnd = java.util.Random(2646)
        List(240) { floatArrayOf(rnd.nextFloat(), rnd.nextFloat() * .78f, .4f + rnd.nextFloat() * 1.3f, rnd.nextFloat()) }
    }
    // The network's links depend only on the window size: built once per size, kept outside
    // the draw and composition so neither animation frames nor recompositions rebuild them.
    val network = remember(stars) { BackdropNetwork(stars) }
    Box(modifier.fillMaxSize().drawBehind {
        val (darkLinks, lightLinks) = network.linksFor(size)
        val phase = phase.value
        val dim = dim.value
        val w = size.width
        val h = size.height
        val t = (2 * PI * phase).toFloat()
        val gold = Ember.gold
        val soft = KalivTokens.Brand.highlight
        val bronze = KalivTokens.Brand.bronze
        fun glow(color: Color, x: Float, y: Float, r: Float) =
            drawCircle(Brush.radialGradient(listOf(color, Color.Transparent), Offset(x, y), r), r, Offset(x, y))
        if (c.isDark) {
            drawRect(Brush.verticalGradient(listOf(KalivTokens.Dark.canvas, KalivTokens.Dark.sheet, KalivTokens.Dark.surfaceDim)))
            // Nebula: Ember and Signal clouds in slow, opposing drift.
            glow(gold.copy(alpha = .22f), w * (.16f + .06f * sin(t)), h * (.14f + .05f * cos(t)), w * .46f)
            glow(LaserSignal.deep.copy(alpha = .20f), w * (.86f + .05f * cos(t * 2)), h * (.26f + .06f * sin(t)), w * .42f)
            glow(bronze.copy(alpha = .26f), w * (.72f + .05f * sin(t * 3)), h * (.92f + .03f * cos(t)), w * .40f)
            glow(LaserSignal.core.copy(alpha = .10f), w * (.30f + .07f * cos(t * 2)), h * (.78f + .04f * sin(t * 2)), w * .34f)
            glow(soft.copy(alpha = .08f), w * .52f, h * .42f, w * .30f)
            // Silk: wide ribbons of light, gold into blue.
            for (band in 0..3) {
                val ribbon = Path()
                for (i in 0..140) {
                    val x = i / 140f
                    val y = h * (.10f + band * .07f) + h * .06f * sin(x * 6f + t + band * 1.3f) +
                        h * .03f * cos(x * 11f - t * 2 + band)
                    if (i == 0) ribbon.moveTo(0f, y) else ribbon.lineTo(x * w, y)
                }
                drawPath(ribbon, Brush.horizontalGradient(listOf(Color.Transparent, bronze, gold, soft,
                    LaserSignal.core, Color.Transparent)), alpha = .08f + band * .015f,
                    style = Stroke((26 - band * 6).dp.toPx(), cap = StrokeCap.Round))
            }
            // A living network: stars joined where they are near, nodes pulsing in Signal blue.
            for ((i, j, near) in darkLinks) {
                drawLine(LaserSignal.core, Offset(stars[i][0] * w, stars[i][1] * h), Offset(stars[j][0] * w, stars[j][1] * h),
                    .8f, alpha = .16f * near)
            }
            for ((n, s) in stars.withIndex()) {
                val pulse = .5f + .5f * sin(t * 6 + s[3] * 40f)
                val where = Offset(s[0] * w, s[1] * h)
                if (n < 70) {
                    drawCircle(LaserSignal.core, s[2] * 3.2f, where, alpha = .10f * pulse)
                    drawCircle(LaserSignal.soft, s[2] * 1.1f, where, alpha = .45f + .45f * pulse)
                } else {
                    drawCircle(if (s[3] > .8f) soft else KalivTokens.Dark.text, s[2], where, alpha = .15f + .45f * pulse)
                }
            }
            // Energy streams rising from the horizon, gold at the root, blue at the tip.
            val horizon = h * .76f
            for (k in 0..7) {
                val x0 = w * (.5f + (k - 3.5f) * .03f)
                val path = Path().apply {
                    moveTo(x0, h)
                    cubicTo(x0, horizon, w * (.5f + (k - 3.5f) * .14f + .04f * sin(t + k)), h * .62f,
                        w * (.5f + (k - 3.5f) * .26f), h * (.42f + .04f * cos(t * 2 + k)))
                }
                drawPath(path, Brush.verticalGradient(listOf(LaserSignal.core.copy(alpha = 0f), LaserSignal.core,
                    gold), h * .4f, h), alpha = .10f, style = Stroke(1.4.dp.toPx(), cap = StrokeCap.Round))
            }
            // A faint gold floor grid.
            for (i in 0..10) {
                val k = ((i + phase * 10f) % 10f) / 10f
                val y = horizon + (h - horizon) * k * k
                drawLine(gold, Offset(0f, y), Offset(w, y), 1f, alpha = .03f + .10f * k)
            }
            for (i in -14..14) {
                drawLine(gold, Offset(w / 2 + i * w * .018f, horizon), Offset(w / 2 + i * w * .16f, h), 1f, alpha = .06f)
            }
            drawRect(Brush.verticalGradient(listOf(Color.Transparent, KalivTokens.Dark.canvas.copy(alpha = .55f)), horizon, h),
                Offset(0f, horizon), Size(w, h - horizon))
        } else {
            drawRect(Brush.verticalGradient(listOf(KalivTokens.Light.surface, KalivTokens.Light.canvas, KalivTokens.Light.surfaceDim)))
            glow(soft.copy(alpha = .30f), w * (.18f + .05f * sin(t)), h * .14f, w * .42f)
            glow(KalivTokens.Brand.gold.copy(alpha = .18f), w * (.86f + .04f * cos(t)), h * .2f, w * .38f)
            glow(bronze.copy(alpha = .10f), w * (.6f + .05f * sin(t * 2)), h * .98f, w * .36f)
            glow(LaserSignal.core.copy(alpha = .14f), w * (.80f + .05f * sin(t * 2)), h * (.70f + .04f * cos(t)), w * .34f)
            for ((i, j, near) in lightLinks) {
                drawLine(LaserSignal.deep, Offset(stars[i][0] * w, stars[i][1] * h), Offset(stars[j][0] * w, stars[j][1] * h),
                    .8f, alpha = .10f * near)
            }
            for (s in stars.take(50)) drawCircle(LaserSignal.deep, s[2] * 1.2f, Offset(s[0] * w, s[1] * h), alpha = .35f)
            for (band in 0..2) {
                val ribbon = Path()
                for (i in 0..120) {
                    val x = i / 120f
                    val y = h * (.1f + band * .07f) + h * .05f * sin(x * 6f + t + band)
                    if (i == 0) ribbon.moveTo(0f, y) else ribbon.lineTo(x * w, y)
                }
                drawPath(ribbon, Brush.horizontalGradient(listOf(Color.Transparent, soft, KalivTokens.Brand.gold, bronze,
                    Color.Transparent)), alpha = .10f, style = Stroke((16 - band * 4).dp.toPx(), cap = StrokeCap.Round))
            }
            val horizon = h * .76f
            for (i in 0..8) {
                val k = ((i + phase * 8f) % 8f) / 8f
                drawLine(bronze, Offset(0f, horizon + (h - horizon) * k * k), Offset(w, horizon + (h - horizon) * k * k),
                    1f, alpha = .02f + .05f * k)
            }
        }
            // The calm veil: the same scene, stepped back.
            if (dim < 1f) drawRect((if (c.isDark) KalivTokens.Dark.canvas else KalivTokens.Light.canvas).copy(alpha = 1f - dim))
    }) { content() }
}

internal const val BACKDROP_CALM = .30f

/** Test seam: renders the whole workspace with the backdrop at a chosen phase. Unset in the product. */
internal val LocalBackdropTestPhase = androidx.compose.runtime.staticCompositionLocalOf<Float?> { null }

/** The backdrop's star network, built once per window size (see KalivBackdrop). */
internal class BackdropNetwork(private val stars: List<FloatArray>) {
    private var key: Size? = null
    private var links: Pair<List<Triple<Int, Int, Float>>, List<Triple<Int, Int, Float>>> = emptyList<Triple<Int, Int, Float>>() to emptyList()

    fun linksFor(size: Size): Pair<List<Triple<Int, Int, Float>>, List<Triple<Int, Int, Float>>> {
        if (size != key) {
            builds++
            val w = size.width
            val h = size.height
            val reach = w * .085f
            fun pairsOf(count: Int) = buildList {
                for (i in 0 until count) for (j in i + 1 until count) {
                    val d = (Offset(stars[i][0] * w, stars[i][1] * h) - Offset(stars[j][0] * w, stars[j][1] * h)).getDistance()
                    if (d < reach) add(Triple(i, j, 1f - d / reach))
                }
            }
            links = pairsOf(70) to pairsOf(50)
            key = size
        }
        return links
    }

    internal companion object {
        /** Test seam: how many times any network was built. */
        @Volatile var builds = 0
    }
}


/** Start headline: Ember into pale gold into Signal, as one light. Text contrast stays high. */
@Composable
internal fun kalivHeadlineStyle(): androidx.compose.ui.text.TextStyle {
    val c = KalivTheme.colors
    return androidx.compose.ui.text.TextStyle(brush = Brush.linearGradient(
        if (c.isDark) listOf(Ember.gold, KalivTokens.Dark.text, LaserSignal.soft)
        else listOf(KalivTokens.Light.accent, KalivTokens.Light.text, LaserSignal.ink),
    ))
}

/** Bubbles: what you wrote in Ember, what Kaliv answered in Signal. */
@Composable
internal fun kalivBubbleRim(isUser: Boolean): Brush {
    val c = KalivTheme.colors
    val blue = if (c.isDark) LaserSignal.core else LaserSignal.deep
    return if (isUser) Brush.linearGradient(listOf(c.Signal, KalivTokens.Brand.bronze))
    else Brush.linearGradient(listOf(blue.copy(alpha = .75f), c.Border, blue.copy(alpha = .35f)))
}


/**
 * A readable model name for the title bar: family and size, without tag, quantisation or
 * build suffixes ("qwen3-30b-a3b-instruct-2507-q4_K_M" -> "Qwen3 30B"; "hermes3:8b" ->
 * "Hermes3 8B"). Without a size it shows a name of up to 28 characters as given, and a
 * longer one by its first part only (review note on #2656). Nothing is invented; the full
 * technical name is always one hover away and in the model picker.
 */
internal fun friendlyModelName(raw: String): String {
    val name = raw.substringAfterLast('/').trim()
    if (name.isEmpty()) return raw
    val parts = name.split(':', '-', '_').filter { it.isNotBlank() }
    val at = parts.indexOfFirst { Regex("^[0-9]+(\\.[0-9]+)?[bBmM]$").matches(it) }
    if (at < 1) return if (name.length <= 28) name else parts.first().replaceFirstChar { it.uppercase() }
    val family = parts.subList(0, at).joinToString("-").replaceFirstChar { it.uppercase() }
    return "$family ${parts[at].uppercase()}"
}


/** Small status text that sits directly on the backdrop gets a glass backing (AA, BackdropContrastTest). */
@Composable
internal fun Modifier.kalivReadingBacking(): Modifier {
    val c = KalivTheme.colors
    return this.clip(RoundedCornerShape(8.dp)).background(c.Surface).padding(horizontal = 10.dp, vertical = 5.dp)
}
