@file:OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)

package dk.ternedal.modelrig.desktop

import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.unit.Density
import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import org.jetbrains.skia.Bitmap
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * #2656 review P2-kontrast-b: contrast bound to the real UI. The actual workspace is rendered
 * (start screen and a conversation, every page, both themes, calm phase as the product shows
 * it), and every text node is measured in the rendered pixels inside its own bounds: the
 * background is the median colour of the box, the ink is the pixel furthest from it. A
 * removed glass backing, a changed panel role or a new overlay is measured as it is drawn.
 */
class UiContrastTest {
    private fun tree(n: SemanticsNode): List<SemanticsNode> = listOf(n) + n.children.flatMap(::tree)
    private var clock = 0L
    private fun ImageComposeScene.settle() = repeat(8) { UiThread.run { clock += 50_000_000; render(clock).close() }; Thread.sleep(25) }
    private fun ImageComposeScene.click(label: String): Boolean {
        val found = UiThread.run {
            val node = tree(semanticsOwners.first().rootSemanticsNode).firstOrNull {
                it.config.getOrNull(SemanticsProperties.Text)?.firstOrNull()?.text == label &&
                    it.config.getOrNull(SemanticsActions.OnClick) != null
            }
            node?.config?.getOrNull(SemanticsActions.OnClick)?.action?.invoke()
            node != null
        }
        if (found) settle()
        return found
    }

    private fun contrast(a: Color, b: Color): Float {
        val hi = maxOf(a.luminance(), b.luminance()); val lo = minOf(a.luminance(), b.luminance())
        return (hi + .05f) / (lo + .05f)
    }

    /** Worst text contrast found on the current screen, with the text that has it. */
    private fun ImageComposeScene.measure(where: String, failures: MutableList<String>) = UiThread.run {
        clock += 50_000_000
        val image = render(clock)
        val bitmap = Bitmap.makeFromImage(image)
        try {
            // A disabled control is exempt from AA (WCAG 1.4.3), so it and its children are skipped.
            fun enabled(n: SemanticsNode): List<SemanticsNode> =
                if (n.config.getOrNull(SemanticsProperties.Disabled) != null) emptyList()
                else listOf(n) + n.children.flatMap(::enabled)
            for (node in enabled(semanticsOwners.first().rootSemanticsNode)) {
                val text = node.config.getOrNull(SemanticsProperties.Text)?.joinToString(" ") { it.text } ?: continue
                if (text.isBlank()) continue
                if (text.startsWith("Værktøjer kræver parring")) noticeSeen = true
                val b = node.boundsInRoot
                val x0 = b.left.toInt().coerceAtLeast(0); val y0 = b.top.toInt().coerceAtLeast(0)
                val x1 = b.right.toInt().coerceAtMost(bitmap.width); val y1 = b.bottom.toInt().coerceAtMost(bitmap.height)
                if (x1 - x0 < 4 || y1 - y0 < 4) continue
                val pixels = ArrayList<Color>()
                for (y in y0 until y1) for (x in x0 until x1) pixels += Color(bitmap.getColor(x, y))
                val background = pixels.sortedBy { it.luminance() }[pixels.size / 2]
                val ink = pixels.maxBy { contrast(it, background) }
                val ratio = contrast(ink, background)
                // Large text (headline, page titles) may use the AA large-text threshold.
                val need = if (y1 - y0 >= 30) 3f else 4.5f
                if (ratio < need) failures += "$where: \"${text.take(40)}\" %.2f < $need".format(ratio)
            }
        } finally {
            image.close()
        }
    }

    private var noticeSeen = false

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
                val scene = UiThread.run {
                    ImageComposeScene(1240, 820, Density(1f), coroutineContext = UiThread) {
                        androidx.compose.runtime.CompositionLocalProvider(LocalBackdropTestPhase provides phase) {
                            DesktopWorkspace(db) { null }
                        }
                    }
                }
                try {
                    scene.settle()
                    val theme = if (dark == "true") "dark" else "light"
                    scene.measure("$theme ${if (seeded) "conversation" else "start"} phase $phase", failures)
                    if (seeded) {
                        for (page in listOf("Samtaler", "Dokumenter", "Agent", "Modeller", "Indstillinger")) {
                            if (scene.click(page)) scene.measure("$theme $page", failures)
                        }
                        for (tab in listOf("Instruktioner", "Cloud", "Avanceret")) {
                            if (scene.click(tab)) scene.measure("$theme Indstillinger/$tab", failures)
                        }
                    }
                } finally {
                    UiThread.run { scene.close() }
                }
            }
        }
        assertTrue(noticeSeen, "the tools notice was not rendered, so it was not measured")
        assertTrue(failures.isEmpty(), "text below AA as rendered:\n" + failures.joinToString("\n"))
    }
}
