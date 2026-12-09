package dk.ternedal.modelrig.desktop

import androidx.compose.ui.graphics.Color
import kotlin.math.pow
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * #910 / #2518: the shell chrome now draws from Shell* tokens. Dark mode must
 * keep the exact values it had as literals, and light-mode shell text must
 * meet WCAG AA (4.5:1) on every light shell surface it can sit on.
 */
class ShellThemeTokensTest {
    @Test
    fun darkShellKeepsItsPreviousLiterals() {
        assertEquals(Color(0x990B0A09), KalivDark.ShellTitleBar)
        assertEquals(Color(0x8C14110E), KalivDark.ShellRail)
        assertEquals(Color(0x8014110E), KalivDark.ShellPanel)
        assertEquals(Color(0xFFE9DFCE), KalivDark.ShellTitleText)
        assertEquals(Color(0xFF6F665C), KalivDark.ShellSubtitleText)
        assertEquals(Color(0xFFC3B8A8), KalivDark.ShellInactiveText)
        assertEquals(Color(0xFFD09A55), KalivDark.ShellLiveText)
    }

    @Test
    fun lightShellTextMeetsWcagAaOnLightShellSurfaces() {
        val surfaces = mapOf(
            "title bar" to KalivLight.ShellTitleBar,
            "rail" to KalivLight.ShellRail,
            "panel" to KalivLight.ShellPanel,
        )
        val inks = mapOf(
            "title" to KalivLight.ShellTitleText,
            "subtitle" to KalivLight.ShellSubtitleText,
            "inactive" to KalivLight.ShellInactiveText,
            "live" to KalivLight.ShellLiveText,
        )
        for ((surfaceName, surface) in surfaces) {
            assertEquals(1f, surface.alpha, "light $surfaceName must be opaque for this check")
            for ((inkName, ink) in inks) {
                val ratio = contrast(ink, surface)
                assertTrue(ratio >= 4.5, "light $inkName on $surfaceName is ${"%.2f".format(ratio)}:1")
            }
        }
    }

    private fun channel(c: Float): Double =
        if (c <= 0.03928f) c / 12.92 else ((c + 0.055) / 1.055).pow(2.4)

    private fun luminance(c: Color): Double =
        0.2126 * channel(c.red) + 0.7152 * channel(c.green) + 0.0722 * channel(c.blue)

    private fun contrast(a: Color, b: Color): Double {
        val (hi, lo) = listOf(luminance(a), luminance(b)).sortedDescending()
        return (hi + 0.05) / (lo + 0.05)
    }
}
