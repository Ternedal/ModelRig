@file:OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)

package dk.ternedal.modelrig.desktop

import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.unit.Density
import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import java.net.InetSocketAddress
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * #2656 review N1, behavioural side: every gigabyte figure the desktop shows is one the rig
 * reported. A simulated rig (a local fake Ollama on 127.0.0.1) answers the Modeller page with
 * sizes chosen for this test, twice with different values; the figures on screen must be exactly
 * those, nothing else, and each next to the model it belongs to (#2657 review 6437695152). A figure written into the code, however it is spelled (a
 * named argument, a constant, arithmetic), shows up as a figure the rig did not send.
 */
class TelemetryFromRigTest {
    private fun tree(n: SemanticsNode): List<SemanticsNode> = listOf(n) + n.children.flatMap(::tree)
    private fun ImageComposeScene.texts() = UiThread.run {
        tree(semanticsOwners.first().rootSemanticsNode).flatMap { node ->
            node.config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text }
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

    private val figure = Regex("""(\d+(?:[.,]\d+)?)\s*GB\b""")

    private data class Rig(val installed: Map<String, Long>, val running: Map<String, Long>)

    /** The Modeller page's texts, in order, while [rig] answers, once every row has loaded. */
    private fun shownTexts(rig: Rig): List<String> {
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/") { ex ->
            val body = when (ex.requestURI.path) {
                "/api/tags" -> rig.installed.entries.joinToString(",", """{"models":[""", "]}") { (n, s) -> """{"name":"$n","size":$s}""" }
                "/api/ps" -> rig.running.entries.joinToString(",", """{"models":[""", "]}") { (n, s) ->
                    """{"name":"$n","size_vram":$s,"expires_at":"2026-12-21T12:00:00Z"}"""
                }
                else -> null
            }
            val bytes = (body ?: "").toByteArray()
            ex.responseHeaders.add("Content-Type", "application/json")
            ex.sendResponseHeaders(if (body == null) 404 else 200, if (bytes.isEmpty()) -1 else bytes.size.toLong())
            ex.responseBody.use { it.write(bytes) }
        }
        server.start()
        try {
            DesktopChatDb(":memory:").use { db ->
                db.putSetting("localUrl", "http://127.0.0.1:${server.address.port}")
                val scene = UiThread.run { ImageComposeScene(1240, 820, Density(1f), coroutineContext = UiThread) { DesktopWorkspace(db) { null } } }
                try {
                    scene.settle()
                    assertTrue(scene.click("Modeller"), "Modeller not reachable")
                    // The page loads on an IO thread: wait until every row is complete, i.e. as
                    // many figures as the rig sent models are on screen (not just the names).
                    val rows = rig.installed.size + rig.running.size
                    fun figures(texts: List<String>) = texts.sumOf { t -> figure.findAll(t).count() }
                    val deadline = System.nanoTime() + 10_000_000_000
                    while (System.nanoTime() < deadline && figures(scene.texts()) < rows) scene.settle()
                    return scene.texts()
                } finally {
                    UiThread.run { scene.close() }
                }
            }
        } finally {
            server.stop(0)
        }
    }

    private fun gb(bytes: Long) = String.format(java.util.Locale.US, "%.1f", bytes / 1_000_000_000.0)

    @Test
    fun theModelPageShowsEachModelWithTheFigureTheRigSentForIt() {
        // Sizes chosen so that swapping two models' figures, or any figure written into the code,
        // gives a different screen.
        val rigs = listOf(
            Rig(mapOf("alpha:7b" to 13_700_000_000, "beta:3b" to 2_300_000_000), mapOf("alpha:7b" to 9_100_000_000)),
            Rig(mapOf("gamma:14b" to 27_300_000_000, "delta:1b" to 800_000_000), mapOf("gamma:14b" to 21_600_000_000)),
        )
        for (rig in rigs) {
            val texts = shownTexts(rig)
            fun figuresIn(t: String) = figure.findAll(t).map { it.groupValues[1].replace(',', '.') }.toList()
            // No figure the rig did not send, anywhere on the page.
            val expected = (rig.installed.values + rig.running.values).map(::gb).sorted()
            assertEquals(expected, texts.flatMap(::figuresIn).sorted(), "figures shown for $rig")
            // Running: "name · X GB VRAM" carries that model's VRAM.
            for ((name, vram) in rig.running) {
                val row = texts.singleOrNull { name in it && "VRAM" in it } ?: error("no running row for $name in $texts")
                assertEquals(listOf(gb(vram)), figuresIn(row), "VRAM shown for $name")
            }
            // Installed: the name, then the first figure after it is that model's size.
            for ((name, size) in rig.installed) {
                val at = texts.indexOf(name)
                assertTrue(at >= 0, "installed $name not listed in $texts")
                val next = texts.drop(at + 1).first { figuresIn(it).isNotEmpty() }
                assertEquals(listOf(gb(size)), figuresIn(next), "size shown for $name")
            }
        }
    }

    @Test
    fun theVramMeterShowsTheMeasuredValues() {
        for ((used, total) in listOf(13.7 to 27.3, 5.2 to 11.9)) {
            val label = presentVram(KalivVramTelemetry.Measured(used, total)).label
            val shown = figure.findAll(label).map { it.groupValues[1].replace(',', '.') }.toList() +
                Regex("""VRAM\s+(\d+(?:[.,]\d+)?)""").findAll(label).map { it.groupValues[1].replace(',', '.') }
            assertEquals(setOf("$used", "$total"), shown.toSet(), "VRAM label $label")
        }
    }
}
