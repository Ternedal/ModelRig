package dk.ternedal.modelrig.desktop

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.text.font.FontWeight

/**
 * How [UiContrastTest] measures one text node (#2656 review N2, NO ACCEPT 6437695152 P2-N2a).
 *
 * The measurement is bound to the glyphs. [coverage] is the text layout's own glyph outlines
 * rasterised over the node's box (1 = pixel fully inside a glyph, 0 = outside), so which pixels
 * are text is known, not guessed from colours:
 *  - ink: reconstructed from every pixel at least [CORE] covered by a glyph, as drawn: a pixel
 *    with coverage c shows c·ink + (1 − c)·background, so ink = (drawn − (1 − c)·background) / c,
 *    and the median of those estimates is the ink. Small text has almost no fully covered pixel,
 *    so this is what lets 12 px text be measured at all; a layer that fades the text is measured
 *    as drawn, whatever colour the layout declares;
 *  - background: the median colour of a ring of pixels near the glyphs but outside them
 *    (distance [RING_FROM]..[RING_TO] px), so the background is the one behind this text;
 *  - both per vertical window of [window] px, and the node's contrast is the worst window, so
 *    text over a varying background (a gradient row) is measured where it is weakest.
 * A stray pixel (a star, an icon corner, a border) is neither core nor decides a median.
 *
 * Returns null when no window holds enough core and ring pixels to measure.
 */
internal fun glyphContrast(colors: Array<Color>, coverage: FloatArray, w: Int, h: Int, window: Int): Float? {
    require(colors.size == w * h && coverage.size == w * h)
    // Distance (Chebyshev, capped) from each pixel to the nearest pixel touched by a glyph.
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
    var worst: Float? = null
    var x0 = 0
    while (x0 < w) {
        val x1 = minOf(w, x0 + window)
        val core = ArrayList<Int>(); val ring = ArrayList<Color>()
        for (y in 0 until h) for (x in x0 until x1) {
            val i = y * w + x
            if (coverage[i] >= CORE) core += i
            else if (dist[i] in RING_FROM..RING_TO) ring += colors[i]
        }
        if (core.size >= MIN_CORE && ring.size >= MIN_RING) {
            val background = ring.sortedBy { it.luminance() }[ring.size / 2]
            fun unmix(drawn: Float, bg: Float, c: Float) = ((drawn - (1 - c) * bg) / c).coerceIn(0f, 1f)
            val estimates = core.map { i ->
                val d = colors[i]; val c = coverage[i]
                Color(unmix(d.red, background.red, c), unmix(d.green, background.green, c), unmix(d.blue, background.blue, c))
            }
            val ink = estimates.sortedBy { it.luminance() }[estimates.size / 2]
            val ratio = contrastRatio(ink, background)
            worst = if (worst == null) ratio else minOf(worst, ratio)
        }
        x0 = x1
    }
    return worst
}

internal const val CORE = .5f
internal const val RING_FROM = 2
internal const val RING_TO = 3
internal const val MIN_CORE = 3
internal const val MIN_RING = 6

internal fun contrastRatio(a: Color, b: Color): Float {
    val hi = maxOf(a.luminance(), b.luminance()); val lo = minOf(a.luminance(), b.luminance())
    return (hi + .05f) / (lo + .05f)
}

/** WCAG large text: at least 18 pt (24 px), or 14 pt (about 18.66 px) and bold. */
internal fun isLargeText(fontSizePx: Float, weight: FontWeight): Boolean =
    fontSizePx >= 24f || (fontSizePx >= 18.66f && weight >= FontWeight.Bold)
