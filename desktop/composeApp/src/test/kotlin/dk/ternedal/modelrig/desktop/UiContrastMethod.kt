package dk.ternedal.modelrig.desktop

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.text.font.FontWeight

/**
 * How [UiContrastTest] measures one text node (#2656 review N2).
 *
 * Ink is the colour the text layout draws with ([declaredInk], composited over the background
 * when it is translucent), not a pixel picked from the box, so a stray pixel (a star, an icon
 * corner, a button border) can neither stand in for the text nor pull it. Background is local:
 * the pixels of the text node's own box (the unmerged Text node, not the whole button), with the
 * pixels closer to the ink than to the first median left out so the glyphs do not pull it.
 *
 * The declared colour can overstate what is drawn when a layer fades the text (graphicsLayer
 * alpha, an overlay), so the result is capped by the most contrasting pixel actually drawn: the
 * rendered text can never be measured as better than any pixel in its box.
 *
 * Returns null when the box is empty.
 */
internal fun textContrast(pixels: List<Color>, declaredInk: Color): Float? {
    if (pixels.isEmpty()) return null
    val first = pixels.sortedBy { it.luminance() }[pixels.size / 2]
    val opaqueFirst = declaredInk.compositeOver(first)
    val kept = pixels.filter { contrastRatio(it, first) < contrastRatio(it, opaqueFirst) }.ifEmpty { pixels }
    val background = kept.sortedBy { it.luminance() }[kept.size / 2]
    val ink = declaredInk.compositeOver(background)
    val declared = contrastRatio(ink, background)
    val drawn = pixels.maxOf { contrastRatio(it, background) }
    return minOf(declared, drawn)
}

internal fun contrastRatio(a: Color, b: Color): Float {
    val hi = maxOf(a.luminance(), b.luminance()); val lo = minOf(a.luminance(), b.luminance())
    return (hi + .05f) / (lo + .05f)
}

/** WCAG large text: at least 18 pt (24 px), or 14 pt (about 18.66 px) and bold. */
internal fun isLargeText(fontSizePx: Float, weight: FontWeight): Boolean =
    fontSizePx >= 24f || (fontSizePx >= 18.66f && weight >= FontWeight.Bold)
