package dk.ternedal.modelrig.desktop

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.text.font.FontWeight
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/** #2656 review N2: the contrast method itself, on synthetic boxes with known answers. */
class UiContrastMethodTest {
    private val canvas = Color(0xFF0B0A09)
    private val cream = Color(0xFFF7F3EC)

    /** A 100×20 box: [glyph] pixels of [ink], the rest [background], plus [extra] at the end. */
    private fun box(background: Color, ink: Color, glyph: Int, extra: List<Color> = emptyList()): List<Color> {
        val pixels = MutableList(2000) { background }
        for (i in 0 until glyph) pixels[i * 7 % 2000] = ink
        extra.forEachIndexed { i, c -> pixels[1999 - i] = c }
        return pixels
    }

    @Test
    fun oneStrayPixelDoesNotStandInForFaintText() {
        // Faint text (about 1.6:1) with one white star in the box. The old method (the pixel
        // furthest from the median) reported the star, about 19:1, and passed.
        val faint = Color(0xFF3A3632)
        val ratio = assertNotNull(textContrast(box(canvas, faint, 300, listOf(Color.White)), faint))
        assertEquals(contrastRatio(faint, canvas), ratio, 0.01f)
        assertTrue(ratio < 2f)
    }

    @Test
    fun aBorderAndAntialiasedEdgesDoNotPullDarkTextOnCream() {
        // "Ny samtale": dark text, a tan border and grey edge pixels in the same box.
        val ink = Color(0xFF1C1915)
        val pixels = box(cream, ink, 150, List(470) { Color(0xFFC9B58F) } + List(300) { Color(0xFF8A847C) })
        assertEquals(contrastRatio(ink, cream), assertNotNull(textContrast(pixels, ink)), 0.01f)
    }

    @Test
    fun denseGlyphsDoNotPullTheBackground() {
        val ink = Color(0xFFF2ECE3)
        assertEquals(contrastRatio(ink, canvas), assertNotNull(textContrast(box(canvas, ink, 900), ink)), 0.01f)
    }

    @Test
    fun translucentInkIsCompositedOverTheLocalBackground() {
        val ink = Color(0xFFF2ECE3).copy(alpha = .5f)
        val ratio = assertNotNull(textContrast(box(canvas, ink.compositeOver(canvas), 300), ink))
        assertEquals(contrastRatio(ink.compositeOver(canvas), canvas), ratio, 0.01f)
    }

    @Test
    fun textDrawnFainterThanDeclaredIsMeasuredAsDrawn() {
        // Declared near-white, but a layer fades it to grey: what is drawn decides.
        val declared = Color(0xFFF2ECE3)
        val drawn = Color(0xFF4A4642)
        val ratio = assertNotNull(textContrast(box(canvas, drawn, 300), declared))
        assertEquals(contrastRatio(drawn, canvas), ratio, 0.01f)
    }

    @Test
    fun largeTextComesFromSizeAndWeightNotFromTheBox() {
        assertTrue(isLargeText(24f, FontWeight.Normal))
        assertTrue(isLargeText(19f, FontWeight.Bold))
        assertFalse(isLargeText(19f, FontWeight.SemiBold))
        assertFalse(isLargeText(15f, FontWeight.Normal)) // a 15 px label in a 40 px tall button
    }
}
