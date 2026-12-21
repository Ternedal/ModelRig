package dk.ternedal.modelrig.desktop

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.luminance
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * #2657: the active StudioAction's label (the palette's Signal) on its own glow, at the gradient's
 * stops, over every surface a StudioAction is drawn on. Computed from the tokens the component
 * draws with, not measured from pixels. The light glow was .14 (4.32:1 on the canvas) and is .06.
 */
class StudioActionContrastTest {
    private fun contrast(a: Color, b: Color): Float {
        val hi = maxOf(a.luminance(), b.luminance()); val lo = minOf(a.luminance(), b.luminance())
        return (hi + .05f) / (lo + .05f)
    }

    @Test
    fun theActiveLabelReachesAaOnItsGlowOnEverySurface() {
        val failures = mutableListOf<String>()
        for ((name, c) in listOf("dark" to midnight, "light" to daylight)) {
            val canvas = c.Graphite
            val surfaces = mapOf(
                "canvas" to canvas,
                "panel" to c.Surface.compositeOver(canvas),
                "raised" to c.SurfaceHigh.compositeOver(canvas),
                "rail" to c.ShellRail.compositeOver(canvas),
                "title bar" to c.ShellTitleBar.compositeOver(canvas),
            )
            val stops = listOf(
                "accent stop" to c.Signal.copy(alpha = studioActionGlowAlpha(c.isDark)),
                "bronze stop" to KalivTokens.Brand.bronze.copy(alpha = if (c.isDark) .12f else .06f),
            )
            for ((surface, bg) in surfaces) for ((stop, glow) in stops) {
                val ratio = contrast(c.Signal, glow.compositeOver(bg))
                if (ratio < 4.5f) failures += "$name $surface $stop: %.2f".format(ratio)
            }
        }
        assertTrue(failures.isEmpty(), "active StudioAction label below AA:\n" + failures.joinToString("\n"))
    }

    @Test
    fun theOldLightGlowWasBelowAaOnTheCanvas() {
        // The finding this pins: at .14 the light label measured 4.32:1 at the glow's edge.
        val bg = daylight.Graphite
        val old = contrast(daylight.Signal, daylight.Signal.copy(alpha = .14f).compositeOver(bg))
        assertTrue(old < 4.5f, "the old glow is not the finding: %.2f".format(old))
        assertTrue(contrast(daylight.Signal, daylight.Signal.copy(alpha = studioActionGlowAlpha(false)).compositeOver(bg)) >= 4.5f)
    }
}
