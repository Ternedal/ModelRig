@file:OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)

package dk.ternedal.modelrig.desktop

import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.isSpecified
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Density
import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import org.jetbrains.skia.Bitmap
import kotlin.test.Test
import kotlin.math.abs
import kotlin.test.assertEquals
import androidx.compose.ui.graphics.luminance
import kotlin.test.assertTrue
import androidx.compose.ui.graphics.asComposeCanvas
import org.jetbrains.skia.Surface

/**
 * #2656 review P2-kontrast-b: contrast bound to the real UI. The actual workspace is rendered
 * (start screen and a conversation, every page, both themes, calm phase as the product shows
 * it), and every text node is measured in the rendered pixels inside its own bounds. A
 * removed glass backing, a changed panel role or a new overlay is measured as it is drawn.
 *
 * #2656 review N2 (NO ACCEPT 6437695152, P2-N2a/b): the measurement is [glyphContrast], bound
 * to the glyphs: the node's own text layout is rasterised to find which pixels are text, and ink
 * and background are measured per window at the glyphs. Large text comes from the layout's font
 * size and weight. Every page and tab must be reached and show measured text of its own, and a
 * text node that cannot be measured fails the test instead of being skipped.
 * [UiContrastMethodTest] pins the method on synthetic boxes.
 */
class UiContrastTest {
    private fun tree(n: SemanticsNode): List<SemanticsNode> = listOf(n) + n.children.flatMap(::tree)
    private var clock = 0L
    private fun ImageComposeScene.settle() = repeat(8) { clock += 50_000_000; render(clock).close(); Thread.sleep(25) }
    private fun ImageComposeScene.click(label: String): Boolean {
        val node = tree(semanticsOwners.first().rootSemanticsNode).firstOrNull {
            it.config.getOrNull(SemanticsProperties.Text)?.firstOrNull()?.text == label &&
                it.config.getOrNull(SemanticsActions.OnClick) != null
        } ?: return false
        node.config.getOrNull(SemanticsActions.OnClick)!!.action!!.invoke()
        settle()
        return true
    }

    /**
     * Measures every text node on the current screen and returns the texts measured. Every node
     * that shows text is either measured or listed in [unmeasured]: only a node clipped entirely
     * off screen (empty visible bounds) is not on screen and is not counted.
     */
    private fun ImageComposeScene.measure(where: String, failures: MutableList<String>): Set<String> {
        clock += 50_000_000
        val image = render(clock)
        val bitmap = Bitmap.makeFromImage(image)
        val seen = mutableSetOf<String>()
        try {
            // A disabled control is exempt from AA (WCAG 1.4.3), so it and its children are skipped.
            fun enabled(n: SemanticsNode): List<SemanticsNode> =
                if (n.config.getOrNull(SemanticsProperties.Disabled) != null) emptyList()
                else listOf(n) + n.children.flatMap(::enabled)
            // The unmerged tree: each Text has its own node, bounds and layout, so a button's
            // icon and border are not in the box measured for its label.
            for (node in enabled(semanticsOwners.first().unmergedRootSemanticsNode)) {
                val shown = node.config.getOrNull(SemanticsProperties.Text).orEmpty().joinToString(" ") { it.text } +
                    (node.config.getOrNull(SemanticsProperties.EditableText)?.text ?: "")
                if (shown.isBlank()) continue
                val b = node.boundsInRoot // clipped by the ancestors
                val x0 = b.left.toInt().coerceAtLeast(0); val y0 = b.top.toInt().coerceAtLeast(0)
                val x1 = b.right.toInt().coerceAtMost(bitmap.width); val y1 = b.bottom.toInt().coerceAtMost(bitmap.height)
                if (x1 <= x0 || y1 <= y0) continue // clipped entirely off screen: nothing is drawn
                val label = "$where: \"${shown.take(40)}\""
                val layout = mutableListOf<TextLayoutResult>()
                node.config.getOrNull(SemanticsActions.GetTextLayoutResult)?.action?.invoke(layout)
                val result = layout.firstOrNull()
                if (result == null) { unmeasured += "$label (no text layout)"; continue }
                val style = result.layoutInput.style
                val w = x1 - x0; val h = y1 - y0
                val colors = Array(w * h) { Color(bitmap.getColor(x0 + it % w, y0 + it / w)) }
                val cov = glyphCoverage(result, node, colors, x0, y0, w, h)
                if (cov == null) { unmeasured += "$label (the field's text could not be located)"; continue }
                // Single columns (P2-N2a.1): one letter on a lighter patch decides; thin columns join.
                val m = glyphContrast(colors, cov, w, h, window = 1)
                if (!m.complete) { unmeasured += "$label (${m.unmeasuredWindows} of ${m.measuredWindows + m.unmeasuredWindows} glyph windows not measurable)"; continue }
                val ratio = m.contrast!!
                measured++
                seen += shown
                if (shown.startsWith("Værktøjer kræver parring")) noticeSeen = true
                // Large text (WCAG: 18 pt, or 14 pt bold) may use 3:1. Size and weight come from the
                // text layout; at Density(1f) one sp is one px.
                val need = if (isLargeText(style.fontSize.value, style.fontWeight ?: FontWeight.Normal)) 3f else 4.5f
                if (ratio < need) failures += "$label %.2f < $need".format(ratio)
            }
        } finally {
            image.close()
        }
        return seen
    }

    /**
     * Which pixels of the visible box (x0, y0, w, h) are text: the node's own laid-out paragraph is
     * painted again, opaque black on a transparent canvas, and the alpha channel is each pixel's
     * glyph coverage. It is the renderer's own glyph rasterisation (same fonts, hinting and
     * antialiasing), so it lines up with the screenshot pixel for pixel.
     *
     * A Text node's paragraph starts at the node's position. A text field's paragraph sits inside
     * its decoration at an offset the semantics do not give: [alignGlyphs] finds the placement
     * where the drawn pixels match the field's own text in its declared colour (P2-N2a.2), and
     * null means it could not be located with confidence: the field is reported, not guessed.
     */
    private fun glyphCoverage(result: TextLayoutResult, node: SemanticsNode, colors: Array<Color>,
                              x0: Int, y0: Int, w: Int, h: Int): FloatArray? {
        // The paragraph is painted where it is drawn, fractional position included: a text at
        // x = 56.5 is masked at 56.5, not 56 (fonts and metrics differ per platform).
        val px = node.positionInRoot.x - x0; val py = node.positionInRoot.y - y0
        fun paint(dx: Float, dy: Float, mw: Int, mh: Int): FloatArray {
            val surface = Surface.makeRasterN32Premul(mw, mh)
            try {
                surface.canvas.translate(dx, dy)
                @Suppress("DEPRECATION")
                result.multiParagraph.paint(surface.canvas.asComposeCanvas(), Color.Black)
                val pixels = Bitmap().apply { allocN32Pixels(mw, mh) }
                check(surface.readPixels(pixels, 0, 0)) { "could not read the glyph coverage" }
                return FloatArray(mw * mh) { (pixels.getColor(it % mw, it / mw) ushr 24) / 255f }
            } finally {
                surface.close()
            }
        }
        if (node.config.getOrNull(SemanticsProperties.EditableText) == null) return paint(px, py, w, h)
        val declared = result.layoutInput.style.color
        if (!declared.isSpecified) return null
        // A field: the paragraph's own glyphs (at its fractional position) are located inside the
        // field's decoration, then painted there exactly.
        val lw = maxOf(1, result.size.width); val lh = maxOf(1, result.size.height)
        val fx = px - kotlin.math.floor(px); val fy = py - kotlin.math.floor(py)
        val glyphs = paint(fx, fy, lw, lh)
        val ox = kotlin.math.floor(px).toInt(); val oy = kotlin.math.floor(py).toInt()
        val at = alignGlyphs(colors, w, h, glyphs, lw, lh, ox, oy, 0..64, minOf(0, h - oy - lh)..64, declared)
            ?: return null
        // Lines of a long text that are in the box but not shown in the field: left out, counted.
        val lines = (0 until result.lineCount).map { result.getLineTop(it).toInt() until result.getLineBottom(it).toInt() }
        val shown = shownLines(colors, w, h, glyphs, lw, at, ox, oy, declared, lines)
        if (shown.none { it }) return null
        hiddenLines += shown.count { !it }
        val mask = paint(px + at.first, py + at.second, w, h)
        lines.forEachIndexed { i, rows -> if (!shown[i]) {
            val top = (py + at.second + rows.first).toInt(); val bottom = (py + at.second + rows.last + 1).toInt()
            for (y in maxOf(0, top) until minOf(h, bottom + 1)) for (x in 0 until w) mask[y * w + x] = 0f
        } }
        return mask
    }

    private var noticeSeen = false
    /** Lines of text fields that are in the box but scrolled out of the field: not drawn, not measured. */
    private var hiddenLines = 0
    private val unmeasured = mutableListOf<String>()
    private var measured = 0
    private var screens = 0
    private val pageProblems = mutableListOf<String>()

    @Test
    fun everyTextOnEveryPageReachesAaAsRendered() {
        val failures = mutableListOf<String>()
        // The start screen at every phase its backdrop can show; the rest at the still phase.
        val runs = listOf(false to .18f, true to .18f) +
            listOf(0f, .25f, .5f, .75f).map { false to it }
        for (dark in listOf("true", "false")) for ((seeded, phase) in runs) {
            DesktopChatDb(":memory:").use { db ->
                db.putSetting("localUrl", "http://127.0.0.1:9")
                db.putSetting("darkMode", dark)
                // Tools on without a pairing: the warning notice above the composer is shown.
                db.putSetting("toolsMode", "true")
                if (seeded) {
                    val id = db.newConversation("tools", "qwen3", "Lang samtale med en meget lang titel til test af afskæring")
                    db.addMessage(id, "user", "Kan du lave en plan for backup?")
                    db.addMessage(id, "assistant", "Ja.\n\n1. Kontrollér disken.\n2. Kopiér med verifikation.\n\nSkal jeg skrive kommandoerne?")
                }
                val scene = ImageComposeScene(1240, 820, Density(1f)) {
                    androidx.compose.runtime.CompositionLocalProvider(LocalBackdropTestPhase provides phase) {
                        DesktopWorkspace(db) { null }
                    }
                }
                try {
                    scene.settle()
                    val theme = if (dark == "true") "dark" else "light"
                    val home = scene.measure("$theme ${if (seeded) "conversation" else "start"} phase $phase", failures)
                    if (home.size < 5) pageProblems += "$theme start: only ${home.size} texts measured"
                    if (seeded) {
                        // Every page and tab must be reached and must show text of its own, measured.
                        var previous = home
                        for (page in listOf("Samtaler", "Dokumenter", "Agent", "Modeller", "Indstillinger") +
                            listOf("Instruktioner", "Cloud", "Avanceret")) {
                            assertTrue(scene.click(page), "$theme: $page not reachable")
                            val texts = scene.measure("$theme $page", failures)
                            if ((texts - previous).isEmpty()) pageProblems += "$theme $page: no text of its own was measured (${texts.size} measured)"
                            screens++
                            previous = texts
                        }
                    }
                } finally {
                    scene.close()
                }
            }
        }
        assertTrue(noticeSeen, "the tools notice was not rendered, so it was not measured")
        println("UiContrastTest: measured $measured text nodes on ${screens + 12} screens; $hiddenLines field lines not shown (scrolled out)")
        assertEquals(2 * 8, screens, "pages and tabs measured")
        assertTrue(pageProblems.isEmpty(), "pages not measured:\n" + pageProblems.joinToString("\n"))
        assertTrue(unmeasured.isEmpty(), "text that could not be measured:\n" + unmeasured.joinToString("\n"))
        assertTrue(failures.isEmpty(), "text below AA as rendered:\n" + failures.joinToString("\n"))
    }
}
