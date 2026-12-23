@file:OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)

package dk.ternedal.modelrig.desktop

import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.unit.Density
import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * #2656 review P2-N1, behavioural side: every page and settings tab of the real workspace is
 * rendered with an unreachable rig. Whatever route a change takes (a call, an import alias,
 * a function reference), the live computer-use screen must not appear, and no VRAM or GB
 * figure may be shown when nothing has been measured.
 */
class DesktopChromeSafetyTest {
    private fun tree(n: SemanticsNode): List<SemanticsNode> = listOf(n) + n.children.flatMap(::tree)
    private fun ImageComposeScene.texts() = UiThread.run {
        tree(semanticsOwners.first().rootSemanticsNode).flatMap { node ->
            node.config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text } +
                listOfNotNull(node.config.getOrNull(SemanticsProperties.EditableText)?.text)
        }
    }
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

    private val liveMarkers = listOf("Kaliv styrer skærmen", "Ingen aktiv computer-opgave", "arbejde live", "■ Stop")
    private val figure = Regex("""VRAM[^\n]*\d|\d+(?:[.,]\d+)?\s*GB\b""")

    @Test
    fun noPageShowsLiveComputerUseOrUnmeasuredFigures() {
        DesktopChatDb(":memory:").use { db ->
            db.putSetting("localUrl", "http://127.0.0.1:9")
            for (dark in listOf("true", "false")) {
                db.putSetting("darkMode", dark)
                val scene = UiThread.run { ImageComposeScene(1240, 820, Density(1f), coroutineContext = UiThread) { DesktopWorkspace(db) { null } } }
                try {
                    scene.settle()
                    val seen = mutableListOf<String>()
                    // Each page is also read as one text, so a figure split over several text
                    // nodes ("VRAM " + "24 " + "GB") is seen as well (#2656 review P2-N1b).
                    fun page() = scene.texts().also { seen += it; seen += it.joinToString(" ") }
                    page()
                    for (page in listOf("Samtaler", "Dokumenter", "Agent", "Modeller", "Indstillinger")) {
                        assertTrue(scene.click(page), "page $page not reachable")
                        page()
                    }
                    for (tab in listOf("Forbindelse", "Instruktioner", "Cloud", "Avanceret")) {
                        assertTrue(scene.click(tab), "settings tab $tab not reachable")
                        page()
                    }
                    assertTrue(seen.any { presentComputerUse().title in it }, "computer use is not shown as its fail-closed status")
                    for (text in seen) {
                        for (marker in liveMarkers) assertTrue(marker !in text, "live computer-use text shown: $text")
                        assertTrue(!figure.containsMatchIn(text), "a VRAM/GB figure is shown with nothing measured: $text")
                    }
                } finally {
                    UiThread.run { scene.close() }
                }
            }
        }
    }
}
