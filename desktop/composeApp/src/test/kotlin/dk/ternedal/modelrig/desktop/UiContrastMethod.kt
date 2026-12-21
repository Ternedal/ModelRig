package dk.ternedal.modelrig.desktop

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.text.font.FontWeight

/**
 * How [UiContrastTest] measures one text node (#2656 review N2; ChatGPT 6437695152 P2-N2a/b and
 * the #2657 delta review: P2-N2a.1, P2-N2a.2, P2-N2b.1).
 *
 * The measurement is bound to the glyphs. [coverage] is the text layout's own glyphs rasterised
 * over the node's box (1 = pixel fully inside a glyph, 0 = outside), so which pixels are text is
 * known, not guessed from colours.
 *  - Background, per column: the median of the ring pixels (distance [RING_FROM]..[RING_TO] from
 *    any glyph) in the columns within [NEAR] px, over the box's height. It is the background right
 *    behind that part of the text, so a light patch under one letter is measured there
 *    (P2-N2a.1), while one stray pixel among the ring pixels around it does not decide a median.
 *  - Ink, per glyph pixel at least [CORE] covered, as drawn: c·ink + (1 − c)·background, so
 *    ink = (drawn − (1 − c)·background) / c. Small text has almost no fully covered pixel; a layer
 *    that fades the text is measured as drawn, whatever colour the layout declares.
 *  - Each such pixel gives a contrast. They are grouped in vertical windows of [window] px (the
 *    test uses single columns); a window's contrast is its median, the node's is the worst window.
 *  - Every window that holds glyph pixels must be measured (P2-N2b.1): a window with fewer than
 *    [MIN_CORE] measurable pixels is joined to its neighbour; if the text still has such a
 *    window, or a window where most glyph pixels have no background around them, the node is
 *    reported as partly unmeasured, not as measured.
 */
internal data class GlyphMeasure(val contrast: Float?, val measuredWindows: Int, val unmeasuredWindows: Int) {
    val complete: Boolean get() = contrast != null && unmeasuredWindows == 0
}

internal fun glyphContrast(colors: Array<Color>, coverage: FloatArray, w: Int, h: Int, window: Int): GlyphMeasure {
    require(colors.size == w * h && coverage.size == w * h)
    val dist = distanceToGlyphs(coverage, w, h)
    // The local background of each column: the median of the ring pixels in the columns within
    // [NEAR] px of it, over the box's height (the background varies along a line, not across it).
    val ringByColumn = Array(w) { ArrayList<Color>() }
    for (y in 0 until h) for (x in 0 until w) if (dist[y * w + x] in RING_FROM..RING_TO) ringByColumn[x] += colors[y * w + x]
    val backgroundAt = Array(w) { x ->
        val ring = (maxOf(0, x - NEAR)..minOf(w - 1, x + NEAR)).flatMap { ringByColumn[it] }
        if (ring.size < MIN_RING) null else ring.sortedBy { it.luminance() }[ring.size / 2]
    }
    // One contrast per glyph pixel against its local background; null for one without.
    class Px(val x: Int, val contrast: Float?)
    val pixels = ArrayList<Px>()
    for (y in 0 until h) for (x in 0 until w) {
        val i = y * w + x
        val c = coverage[i]
        if (c < CORE) continue
        val background = backgroundAt[x]
        if (background == null) { pixels += Px(x, null); continue }
        val d = colors[i]
        fun unmix(drawn: Float, bg: Float) = ((drawn - (1 - c) * bg) / c).coerceIn(0f, 1f)
        val ink = Color(unmix(d.red, background.red), unmix(d.green, background.green), unmix(d.blue, background.blue))
        pixels += Px(x, contrastRatio(ink, background))
    }
    // Windows of glyph pixels, left to right; a thin window joins the next (or, last, the previous).
    val windows = pixels.groupBy { it.x / window }.toSortedMap().values.map { it.toMutableList() }.toMutableList()
    var k = 0
    while (k < windows.size && windows.size > 1) {
        if (windows[k].count { it.contrast != null } < MIN_CORE) {
            val into = if (k + 1 < windows.size) k + 1 else k - 1
            windows[into].addAll(windows[k]); windows.removeAt(k)
            if (into < k) k-- else continue
        }
        k++
    }
    var worst: Float? = null
    var measured = 0
    var unmeasured = 0
    for (win in windows) {
        val values = win.mapNotNull { it.contrast }
        if (values.size < MIN_CORE || values.size * 2 < win.size) { unmeasured++; continue }
        val median = values.sorted()[values.size / 2]
        measured++
        worst = if (worst == null) median else minOf(worst, median)
    }
    return GlyphMeasure(worst, measured, unmeasured)
}

/** Distance (Chebyshev, capped at [RING_TO] + 1) from each pixel to the nearest pixel touched by a glyph. */
private fun distanceToGlyphs(coverage: FloatArray, w: Int, h: Int): IntArray {
    val dist = IntArray(w * h) { if (coverage[it] > 0f) 0 else Int.MAX_VALUE }
    repeat(RING_TO) {
        val next = dist.copyOf()
        for (y in 0 until h) for (x in 0 until w) {
            val i = y * w + x
            if (dist[i] != Int.MAX_VALUE) continue
            var best = Int.MAX_VALUE
            for (dy in -1..1) for (dx in -1..1) {
                val nx = x + dx; val ny = y + dy
                if (nx in 0 until w && ny in 0 until h) best = minOf(best, dist[ny * w + nx])
            }
            if (best != Int.MAX_VALUE) next[i] = best + 1
        }
        System.arraycopy(next, 0, dist, 0, dist.size)
    }
    return dist
}

/**
 * Where a text field's paragraph sits inside the field (P2-N2a.2). Its glyphs ([glyphs], lw × lh)
 * are tried at every offset in [dxs] × [dys] from (ox, oy). A placement is scored on the glyphs'
 * fully covered pixels only (coverage ≥ [ALIGN_CORE]: antialiased edges follow the renderer's text
 * gamma, the core is the ink): the drawn pixel must be the field's own text colour [declaredInk]
 * (composited over the field's background). A lighter label or a border of a similar shape does
 * not match dimmer text of the declared colour, and a placement on plain background does not
 * match either. A placement's score is the share of its visible core pixels within [PIXEL_MATCH]
 * of that colour (robust to lines of a long text that sit in the box but are scrolled out of the
 * field). The result is null, and the field reported as not measurable, unless the best placement
 * shows at least [MIN_ALIGN_PIXELS] core pixels, matches at least [MIN_MATCH] of them, and beats
 * every placement more than 2 px away by [ALIGN_MARGIN].
 */
internal fun alignGlyphs(
    colors: Array<Color>, w: Int, h: Int, glyphs: FloatArray, lw: Int, lh: Int,
    ox: Int, oy: Int, dxs: IntRange, dys: IntRange, declaredInk: Color,
): Pair<Int, Int>? {
    val background = colors.sortedBy { it.luminance() }[colors.size / 2]
    val ink = declaredInk.compositeOver(background)
    val core = glyphs.indices.filter { glyphs[it] >= ALIGN_CORE }
    if (core.isEmpty()) return null
    // Robust to lines of a long text that are in the box but scrolled out of the field: the
    // share of visible core pixels that are the declared colour, not a mean that they pull.
    class Placement(val dx: Int, val dy: Int, val matched: Double)
    val placements = ArrayList<Placement>()
    for (dy in dys) for (dx in dxs) {
        var n = 0; var hits = 0
        for (g in core) {
            val x = ox + dx + g % lw; val y = oy + dy + g / lw
            if (x !in 0 until w || y !in 0 until h) continue
            val d = colors[y * w + x]
            val error = (kotlin.math.abs(d.red - ink.red) + kotlin.math.abs(d.green - ink.green) + kotlin.math.abs(d.blue - ink.blue)) / 3
            if (error <= PIXEL_MATCH) hits++
            n++
        }
        if (n >= MIN_ALIGN_PIXELS) placements += Placement(dx, dy, hits.toDouble() / n)
    }
    val best = placements.maxByOrNull { it.matched } ?: return null
    if (best.matched < MIN_MATCH) return null
    val rival = placements.filter { kotlin.math.abs(it.dx - best.dx) > 2 || kotlin.math.abs(it.dy - best.dy) > 2 }
        .maxOfOrNull { it.matched }
    if (rival != null && rival > best.matched - ALIGN_MARGIN) return null
    return best.dx to best.dy
}

/**
 * Which lines ([lines], glyph rows per layout line) of a located text field are shown in the field
 * (P2-N2b.1): a long text can sit in the field's box with lines scrolled out of its viewport.
 * A line is shown when at least half of its core pixels in view are the declared colour; the
 * others are a geometric exception (not drawn), reported by the caller, never measured as text.
 */
internal fun shownLines(
    colors: Array<Color>, w: Int, h: Int, glyphs: FloatArray, lw: Int,
    at: Pair<Int, Int>, ox: Int, oy: Int, declaredInk: Color, lines: List<IntRange>,
): List<Boolean> {
    val background = colors.sortedBy { it.luminance() }[colors.size / 2]
    val ink = declaredInk.compositeOver(background)
    return lines.map { rows ->
        var n = 0; var hits = 0
        for (gy in rows) for (gx in 0 until lw) {
            val g = gy * lw + gx
            if (g !in glyphs.indices || glyphs[g] < ALIGN_CORE) continue
            val x = ox + at.first + gx; val y = oy + at.second + gy
            if (x !in 0 until w || y !in 0 until h) continue
            val d = colors[y * w + x]
            if ((kotlin.math.abs(d.red - ink.red) + kotlin.math.abs(d.green - ink.green) + kotlin.math.abs(d.blue - ink.blue)) / 3 <= PIXEL_MATCH) hits++
            n++
        }
        n > 0 && hits * 2 >= n
    }
}

internal const val CORE = .5f
internal const val RING_FROM = 2
internal const val RING_TO = 3
internal const val NEAR = 4
internal const val MIN_CORE = 3
internal const val MIN_RING = 6
internal const val ALIGN_CORE = .9f
internal const val MIN_ALIGN_PIXELS = 40
internal const val ALIGN_MARGIN = .3
internal const val PIXEL_MATCH = .15f
internal const val MIN_MATCH = .75

internal fun contrastRatio(a: Color, b: Color): Float {
    val hi = maxOf(a.luminance(), b.luminance()); val lo = minOf(a.luminance(), b.luminance())
    return (hi + .05f) / (lo + .05f)
}

/** WCAG large text: at least 18 pt (24 px), or 14 pt (about 18.66 px) and bold. */
internal fun isLargeText(fontSizePx: Float, weight: FontWeight): Boolean =
    fontSizePx >= 24f || (fontSizePx >= 18.66f && weight >= FontWeight.Bold)
