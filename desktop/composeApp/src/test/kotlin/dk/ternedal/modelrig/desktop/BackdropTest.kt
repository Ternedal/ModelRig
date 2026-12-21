@file:OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)

package dk.ternedal.modelrig.desktop

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.unit.Density
import org.jetbrains.skia.Bitmap
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * #2656 review P2: contrast measured on composite colours over the rendered backdrop, not on
 * token colours alone; and the backdrop's cost (geometry built once per size, no animation
 * when motion is off).
 */
class BackdropTest {
    private fun contrast(a: Color, b: Color): Float {
        val hi = maxOf(a.luminance(), b.luminance())
        val lo = minOf(a.luminance(), b.luminance())
        return (hi + .05f) / (lo + .05f)
    }

    /**
     * The backdrop as rendered at four phases, averaged in 8x8 boxes: a glyph stroke covers
     * several pixels, so a single star pixel is not a text background, but every glow, ribbon
     * and cloud is.
     */
    private fun backdrop(dark: Boolean, calm: Boolean, box: Int = 8, stride: Int = 8): List<Color> {
        val out = ArrayList<Color>()
        // .18 is the phase the product shows whenever it is not animating (#2656 review).
        for (phase in listOf(0f, .18f, .25f, .5f, .75f)) {
            val scene = ImageComposeScene(1240, 820, Density(1f)) {
                DesktopExperienceTheme(dark) { KalivBackdrop(motion = false, calm = calm, fixedPhase = phase) {} }
            }
            try {
                repeat(2) { scene.render().close() }
                val image = scene.render()
                val bitmap = Bitmap.makeFromImage(image)
                val n = (box * box).toFloat()
                for (by in 0 until 820 - box step stride) for (bx in 0 until 1240 - box step stride) {
                    var r = 0f; var g = 0f; var b = 0f
                    for (y in by until by + box) for (x in bx until bx + box) {
                        val p = Color(bitmap.getColor(x, y)); r += p.red; g += p.green; b += p.blue
                    }
                    out += Color(r / n, g / n, b / n)
                }
                image.close()
            } finally {
                scene.close()
            }
        }
        return out
    }

    @Test
    fun textKeepsAaOnGlassAndOnTheCalmBackdropInBothThemes() {
        for (dark in listOf(true, false)) {
            val c = if (dark) midnight else daylight
            val inks = mapOf("TextHigh" to c.TextHigh, "TextMuted" to c.TextMuted, "Signal" to c.Signal,
                "Warning" to c.Warning, "Danger" to c.Danger, "ShellInactiveText" to c.ShellInactiveText)
            val glass = mapOf("Surface" to c.Surface, "SurfaceHigh" to c.SurfaceHigh,
                "ShellRail" to c.ShellRail, "ShellTitleBar" to c.ShellTitleBar)
            // Small, overlapping fields (4x4, stride 2), so a small hot spot is not averaged away.
            val full = backdrop(dark, calm = false, box = 4, stride = 2)
            val calm = backdrop(dark, calm = true, box = 4, stride = 2)
            val theme = if (dark) "dark" else "light"
            for ((inkName, ink) in inks) {
                for ((surfaceName, surface) in glass) for (under in listOf(full, calm)) {
                    val worst = under.minOf { contrast(ink, surface.compositeOver(it)) }
                    assertTrue(worst >= 4.5f, "$theme $inkName on $surfaceName over the backdrop: %.2f".format(worst))
                }
            }
            // A conversation: the text drawn straight on the calm backdrop is the meta line
            // (TextMuted), labels (ShellInactiveText) and body text (TextHigh). Warning and
            // danger lines always get kalivReadingBacking; UiContrastTest measures them as drawn.
            for ((inkName, ink) in listOf("TextHigh" to c.TextHigh, "TextMuted" to c.TextMuted,
                    "ShellInactiveText" to c.ShellInactiveText)) {
                val calmWorst = calm.minOf { contrast(ink, it) }
                assertTrue(calmWorst >= 4.5f, "$theme $inkName on the calm backdrop: %.2f".format(calmWorst))
            }
            // The start screen: its labels and the large headline sit directly on the full
            // backdrop. Here the 8x8 field applies anywhere on the screen (a moving spark can sit
            // under any 4x4 patch for a frame); UiContrastTest measures the real labels where they
            // are drawn.
            val fullWide = backdrop(dark, calm = false)
            for (ink in listOf(c.TextHigh, c.ShellInactiveText)) {
                val worst = fullWide.minOf { contrast(ink, it) }
                assertTrue(worst >= 4.5f, "$theme start label on the full backdrop: %.2f".format(worst))
            }
            val headline = fullWide.minOf { contrast(c.Signal, it) }
            assertTrue(headline >= 3f, "$theme headline (large text, AA 3:1) on the full backdrop: %.2f".format(headline))
        }
    }

    @Test
    fun theNetworkIsBuiltOncePerSizeNotPerFrameOrRecomposition() {
        var tick by mutableStateOf(0)
        val scene = ImageComposeScene(1240, 820, Density(1f)) {
            DesktopExperienceTheme(true) {
                KalivBackdrop(motion = true, calm = false, focusOverride = true) {
                    // A child that recomposes on every tick, like typing in the composer.
                    androidx.compose.material3.Text("t$tick")
                }
            }
        }
        try {
            val before = BackdropNetwork.builds
            var time = 0L
            repeat(30) { i ->
                time += 16_000_000
                if (i % 3 == 0) tick++
                scene.render(time).close()
            }
            assertTrue(scene.hasInvalidations(), "the start screen should animate with motion on and focus")
            assertEquals(1, BackdropNetwork.builds - before, "network rebuilt during animation or recomposition")
            scene.constraints = androidx.compose.ui.unit.Constraints.fixed(1100, 700)
            time += 16_000_000
            scene.render(time).close()
            assertEquals(2, BackdropNetwork.builds - before, "a new size builds the network once more")
        } finally {
            scene.close()
        }
    }

    @Test
    fun withMotionOffNothingAnimatesNotEvenTheCalmChange() {
        var calm by mutableStateOf(false)
        val scene = ImageComposeScene(1240, 820, Density(1f)) {
            DesktopExperienceTheme(true) { KalivBackdrop(motion = false, calm = calm, focusOverride = true) {} }
        }
        try {
            repeat(2) { scene.render().close() }
            assertFalse(scene.hasInvalidations(), "motion off but the backdrop animates")
            calm = true
            scene.render(16_000_000).close()
            scene.render(32_000_000).close()
            assertFalse(scene.hasInvalidations(), "motion off but the calm change animates")
        } finally {
            scene.close()
        }
    }

    @Test
    fun losingFocusMidFadeEndsTheFadeAtOnce() {
        var calm by mutableStateOf(false)
        var focused by mutableStateOf(true)
        val scene = ImageComposeScene(1240, 820, Density(1f)) {
            DesktopExperienceTheme(true) {
                // calm is set on the start screen after a first frame, so the start screen's own
                // animation is not running and only the fade can invalidate.
                KalivBackdrop(motion = true, calm = calm, fixedPhase = .18f, focusOverride = focused) {}
            }
        }
        try {
            scene.render(0).close()
            calm = true
            scene.render(16_000_000).close()
            assertTrue(scene.hasInvalidations(), "the calm change should fade with motion on and focus")
            focused = false
            scene.render(32_000_000).close()
            scene.render(48_000_000).close()
            assertFalse(scene.hasInvalidations(), "the fade continued without window focus")
        } finally {
            scene.close()
        }
    }
}
