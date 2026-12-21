package dk.ternedal.modelrig.desktop

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * #2656 review N2 (NO ACCEPT 6437695152, P2-N2a): the contrast method on synthetic boxes with
 * known answers, including ChatGPT's two counterexamples to the previous method.
 */
class UiContrastMethodTest {
    private val canvas = Color(0xFF0B0A09)
    private val w = 120
    private val h = 24

    /** Glyphs: vertical stems 2 px wide every 6 px, rows 6..17, fully covered, 1 px soft edge. */
    private fun coverage(): FloatArray = FloatArray(w * h) { i ->
        val x = i % w; val y = i / w
        when {
            y !in 6..17 -> 0f
            x % 6 in 2..3 -> 1f
            x % 6 == 1 || x % 6 == 4 -> .4f
            else -> 0f
        }
    }

    private fun scene(background: (Int) -> Color, ink: Color, edge: (Color, Color) -> Color = { i, b -> mix(i, b) }): Array<Color> {
        val cov = coverage()
        return Array(w * h) { i ->
            val bg = background(i % w)
            when {
                cov[i] >= 1f -> ink
                cov[i] > 0f -> edge(ink, bg)
                else -> bg
            }
        }
    }

    private fun mix(a: Color, b: Color) = Color((a.red + b.red) / 2, (a.green + b.green) / 2, (a.blue + b.blue) / 2)

    private fun measure(colors: Array<Color>) = glyphContrast(colors, coverage(), w, h, window = 24)

    @Test
    fun dimmedTextWithOneWhiteStrayPixelFails() {
        // ChatGPT's first counterexample: text drawn dimmed (about 1.95:1), one unrelated white
        // pixel in the box. The previous method reported about 17:1 (a false PASS).
        val dimmed = Color(0xFF444039)
        val colors = scene({ canvas }, dimmed)
        colors[2 * w + 5] = Color.White       // above the glyphs
        colors[20 * w + 50] = Color.White     // below, inside the background ring
        val ratio = assertNotNull(measure(colors))
        assertEquals(contrastRatio(dimmed, canvas), ratio, .01f)
        assertTrue(ratio < 2.5f)
    }

    @Test
    fun textOverAVaryingBackgroundIsMeasuredWhereItIsWeakest() {
        // ChatGPT's second counterexample: the background brightens along the row; on the light
        // part the text reaches only about 3.2:1. The worst window decides.
        val ink = Color(0xFFF2ECE3)
        val light = Color(0xFF8C7A5E)
        val ratio = assertNotNull(measure(scene({ x -> if (x < 60) canvas else light }, ink)))
        assertEquals(contrastRatio(ink, light), ratio, .05f)
        assertTrue(ratio < 4.5f)
    }

    @Test
    fun readableTextPassesWithAntialiasedEdgesAndAStrayPixel() {
        val ink = Color(0xFFF2ECE3)
        val colors = scene({ canvas }, ink)
        colors[20 * w + 70] = Color(0xFF48C7FF) // a blue star near the glyphs
        val ratio = assertNotNull(measure(colors))
        assertEquals(contrastRatio(ink, canvas), ratio, .01f)
    }

    @Test
    fun textFadedByALayerIsMeasuredAsDrawn() {
        // Whatever colour the layout declares, the drawn glyph pixels decide.
        val faded = Color(0xFF5A554E)
        assertEquals(contrastRatio(faded, canvas), assertNotNull(measure(scene({ canvas }, faded))), .01f)
    }

    @Test
    fun thinTextWithoutAFullyCoveredPixelIsReconstructed() {
        // 12 px text: every glyph pixel is only 60 % covered. The drawn pixels are a mix of ink
        // and background; the ink is recovered from the known coverage.
        val ink = Color(0xFFF2ECE3)
        val cov = FloatArray(w * h) { i -> if (i / w in 6..17 && i % w % 6 == 2) .6f else 0f }
        val colors = Array(w * h) { i ->
            val c = cov[i]
            if (c > 0f) Color(c * ink.red + (1 - c) * canvas.red, c * ink.green + (1 - c) * canvas.green, c * ink.blue + (1 - c) * canvas.blue)
            else canvas
        }
        val ratio = assertNotNull(glyphContrast(colors, cov, w, h, window = 24))
        assertEquals(contrastRatio(ink, canvas), ratio, .3f)
    }

    @Test
    fun aBoxWithoutGlyphsIsNotMeasured() {
        assertNull(glyphContrast(Array(w * h) { canvas }, FloatArray(w * h), w, h, window = 24))
    }

    @Test
    fun largeTextComesFromSizeAndWeightNotFromTheBox() {
        assertTrue(isLargeText(24f, FontWeight.Normal))
        assertTrue(isLargeText(19f, FontWeight.Bold))
        assertFalse(isLargeText(19f, FontWeight.SemiBold))
        assertFalse(isLargeText(15f, FontWeight.Normal)) // a 15 px label in a 40 px tall button
    }
}
