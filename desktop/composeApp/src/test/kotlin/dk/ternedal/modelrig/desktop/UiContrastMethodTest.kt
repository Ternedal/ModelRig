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

    private fun measure(colors: Array<Color>): Float? =
        glyphContrast(colors, coverage(), w, h, window = 1).let { if (it.complete) it.contrast else null }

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
        val ratio = assertNotNull(glyphContrast(colors, cov, w, h, window = 1).contrast)
        assertEquals(contrastRatio(ink, canvas), ratio, .3f)
    }

    @Test
    fun aBoxWithoutGlyphsIsNotMeasured() {
        val m = glyphContrast(Array(w * h) { canvas }, FloatArray(w * h), w, h, window = 1)
        assertNull(m.contrast); assertFalse(m.complete)
    }

    @Test
    fun largeTextComesFromSizeAndWeightNotFromTheBox() {
        assertTrue(isLargeText(24f, FontWeight.Normal))
        assertTrue(isLargeText(19f, FontWeight.Bold))
        assertFalse(isLargeText(19f, FontWeight.SemiBold))
        assertFalse(isLargeText(15f, FontWeight.Normal)) // a 15 px label in a 40 px tall button
    }

    // ---- #2657 delta review (P2-N2a.1, P2-N2a.2, P2-N2b.1): ChatGPT's counterexamples.

    @Test
    fun aLightPatchUnderOneLetterFailsWithinOneWindowOfTheOldMethod() {
        // Text #F2F2F2 on #101010, with a 6 px wide #A0A0A0 patch under one stem: locally 2.34:1.
        // The old method (one median background per 24 px window) gave 17:1, a false PASS.
        val ink = Color(0xFFF2F2F2); val dark = Color(0xFF101010); val light = Color(0xFFA0A0A0)
        val m = glyphContrast(scene({ x -> if (x in 30..35) light else dark }, ink), coverage(), w, h, window = 1)
        assertTrue(m.complete)
        assertEquals(contrastRatio(ink, light), assertNotNull(m.contrast), .1f)
        assertTrue(m.contrast!! < 4.5f)
    }

    @Test
    fun visibleGlyphsWithoutABackgroundMakeTheNodePartlyUnmeasured() {
        // A measurable start, then glyphs too dense to have any background around them: the node
        // is not reported as measured (P2-N2b.1).
        val ink = Color(0xFFF2ECE3)
        val cov = FloatArray(w * h) { i ->
            val x = i % w; val y = i / w
            when {
                x < 40 -> if (y in 6..17 && x % 6 in 2..3) 1f else 0f
                else -> if (y in 1..h - 2) 1f else 0f // solid glyph block: no ring pixels near it
            }
        }
        val colors = Array(w * h) { i -> if (cov[i] > 0f) ink else canvas }
        val m = glyphContrast(colors, cov, w, h, window = 1)
        assertTrue(m.measuredWindows > 0, "the measurable part was not measured")
        assertTrue(m.unmeasuredWindows > 0, "the unmeasurable glyphs were not reported")
        assertFalse(m.complete)
    }

    @Test
    fun aFieldsDimTextIsLocatedNotABrighterLabelOfTheSameShape() {
        // The field's own text is dim (its declared colour); a brighter label with the same glyph
        // shape sits elsewhere in the field. The alignment must pick the dim text (P2-N2a.2).
        val bg = Color(0xFF16130F); val dim = Color(0xFF8A847C); val bright = Color(0xFFFFFFFF)
        val fw = 200; val fh = 60; val lw = 40; val lh = 12
        // Irregular glyphs, as text is: a periodic pattern would match itself one period over.
        val rnd = java.util.Random(7)
        val glyphs = FloatArray(lw * lh) { if (rnd.nextInt(10) < 3) 1f else 0f }
        val colors = Array(fw * fh) { bg }
        fun draw(atX: Int, atY: Int, ink: Color) {
            for (g in glyphs.indices) if (glyphs[g] > 0f) colors[(atY + g / lw) * fw + atX + g % lw] = ink
        }
        draw(10, 4, bright)   // the label, top left
        draw(30, 38, dim)     // the field's own text
        val at = alignGlyphs(colors, fw, fh, glyphs, lw, lh, 0, 0, 0..64, 0..44, dim)
        assertEquals(30 to 38, at)
    }

    @Test
    fun aFieldWhoseTextCannotBeLocatedIsNotMeasured() {
        // Nothing in the field matches the declared colour: no placement, not a guess.
        val bg = Color(0xFF16130F)
        val fw = 120; val fh = 40; val lw = 30; val lh = 10
        val glyphs = FloatArray(lw * lh) { i -> if (i % lw % 5 in 1..2) 1f else 0f }
        val colors = Array(fw * fh) { i -> if (i % 7 == 0) Color.White else bg }
        assertNull(alignGlyphs(colors, fw, fh, glyphs, lw, lh, 0, 0, 0..64, 0..20, Color(0xFF8A847C)))
    }

    @Test
    fun linesScrolledOutOfAFieldAreNotShownAndNotMeasured() {
        // Two lines of a field's text: the first is drawn, the second lies in the box but the
        // field shows plain background there (scrolled out). Only the first is shown.
        val bg = Color(0xFF16130F); val ink = Color(0xFFF3EFE6)
        val fw = 80; val fh = 40; val lw = 60; val lh = 24
        val rnd = java.util.Random(3)
        val glyphs = FloatArray(lw * lh) { i -> if (i / lw % 12 in 2..9 && rnd.nextInt(10) < 4) 1f else 0f }
        val colors = Array(fw * fh) { i ->
            val x = i % fw; val y = i / fw
            val g = (y - 4) * lw + (x - 6)
            if (y in 4 until 16 && x in 6 until 66 && glyphs[g] > 0f) ink else bg
        }
        val shown = shownLines(colors, fw, fh, glyphs, lw, 6 to 4, 0, 0, ink, listOf(0 until 12, 12 until 24))
        assertEquals(listOf(true, false), shown)
    }
}
