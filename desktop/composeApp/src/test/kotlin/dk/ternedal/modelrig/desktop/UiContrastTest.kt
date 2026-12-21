@file:OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)

package dk.ternedal.modelrig.desktop

import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.graphics.Color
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
                val ratio = glyphContrast(colors, cov, w, h,
                    window = maxOf(12, (style.fontSize.value * 2).toInt()))
                if (ratio == null) { unmeasured += "$label (too few glyph or background pixels)"; continue }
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
     * its decoration (padding, label), at an offset the semantics do not give; there the offset is
     * the one where the glyphs line up best with the drawn pixels (the glyph shape is distinctive,
     * the field's border is not glyph-shaped), searched over every position the paragraph can take
     * inside the field.
     */
    private fun glyphCoverage(result: TextLayoutResult, node: SemanticsNode, colors: Array<Color>,
                              x0: Int, y0: Int, w: Int, h: Int): FloatArray {
        val lw = maxOf(1, result.size.width); val lh = maxOf(1, result.size.height)
        val surface = Surface.makeRasterN32Premul(lw, lh)
        val glyphs = try {
            @Suppress("DEPRECATION")
            result.multiParagraph.paint(surface.canvas.asComposeCanvas(), Color.Black)
            val pixels = Bitmap().apply { allocN32Pixels(lw, lh) }
            check(surface.readPixels(pixels, 0, 0)) { "could not read the glyph coverage" }
            FloatArray(lw * lh) { (pixels.getColor(it % lw, it / lw) ushr 24) / 255f }
        } finally {
            surface.close()
        }
        val ox = (node.positionInRoot.x - x0).toInt(); val oy = (node.positionInRoot.y - y0).toInt()
        fun place(dx: Int, dy: Int) = FloatArray(w * h) { i ->
            val gx = i % w - ox - dx; val gy = i / w - oy - dy
            if (gx in 0 until lw && gy in 0 until lh) glyphs[gy * lw + gx] else 0f
        }
        if (node.config.getOrNull(SemanticsProperties.EditableText) == null) return place(0, 0)
        val background = colors.sortedBy { it.luminance() }[colors.size / 2].luminance()
        val distance = FloatArray(w * h) { abs(colors[it].luminance() - background) }
        // Sparse: only the glyph pixels take part in the score, so a tall, wrapped field is cheap.
        val sparse = glyphs.indices.filter { glyphs[it] > .3f }
        val total = sparse.sumOf { glyphs[it].toDouble() }
        var bestDx = 0; var bestDy = 0; var bestScore = -1.0
        // A field's text sits within its padding horizontally; vertically it may also be taller
        // than the field (a wrapped instruction) and start above or below its top edge.
        for (dy in minOf(0, h - oy - lh)..64) for (dx in 0..64) {
            var inView = 0.0; var score = 0.0
            for (g in sparse) {
                val x = ox + dx + g % lw; val y = oy + dy + g / lw
                if (x in 0 until w && y in 0 until h) { inView += glyphs[g]; score += glyphs[g] * distance[y * w + x] }
            }
            if (inView < .3 * total) continue
            if (score / inView > bestScore) { bestScore = score / inView; bestDx = dx; bestDy = dy }
        }
        return place(bestDx, bestDy)
    }

    private var noticeSeen = false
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
        println("UiContrastTest: measured $measured text nodes on ${screens + 12} screens")
        assertEquals(2 * 8, screens, "pages and tabs measured")
        assertTrue(pageProblems.isEmpty(), "pages not measured:\n" + pageProblems.joinToString("\n"))
        assertTrue(unmeasured.isEmpty(), "text that could not be measured:\n" + unmeasured.joinToString("\n"))
        assertTrue(failures.isEmpty(), "text below AA as rendered:\n" + failures.joinToString("\n"))
    }
}
