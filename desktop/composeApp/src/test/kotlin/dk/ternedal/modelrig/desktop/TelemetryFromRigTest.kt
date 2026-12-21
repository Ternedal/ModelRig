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
 * sizes chosen for this test, twice with different values, and the figures on screen must be
 * exactly those, and nothing else. A figure written into the code, however it is spelled (a
 * named argument, a constant, arithmetic), shows up as a figure the rig did not send.
 */
class TelemetryFromRigTest {
    private fun tree(n: SemanticsNode): List<SemanticsNode> = listOf(n) + n.children.flatMap(::tree)
    private fun ImageComposeScene.texts() = tree(semanticsOwners.first().rootSemanticsNode).flatMap { node ->
        node.config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text }
    }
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

    private val figure = Regex("""(\d+(?:[.,]\d+)?)\s*GB\b""")

    private data class Rig(val installed: Map<String, Long>, val running: Map<String, Long>)

    /** The GB figures the Modeller page shows while [rig] answers. */
    private fun shownFigures(rig: Rig): List<String> {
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
                val scene = ImageComposeScene(1240, 820, Density(1f)) { DesktopWorkspace(db) { null } }
                try {
                    scene.settle()
                    assertTrue(scene.click("Modeller"), "Modeller not reachable")
                    // The page loads on an IO thread: wait until every model the rig sent is listed.
                    val names = rig.installed.keys + rig.running.keys
                    val deadline = System.nanoTime() + 10_000_000_000
                    while (System.nanoTime() < deadline && names.any { n -> scene.texts().none { n in it } }) scene.settle()
                    val texts = scene.texts()
                    assertTrue(names.all { n -> texts.any { n in it } }, "the rig's models were not shown: $texts")
                    return texts.flatMap { t -> figure.findAll(t).map { it.groupValues[1].replace(',', '.') } }.sorted()
                } finally {
                    scene.close()
                }
            }
        } finally {
            server.stop(0)
        }
    }

    private fun gb(bytes: Long) = String.format(java.util.Locale.US, "%.1f", bytes / 1_000_000_000.0)

    @Test
    fun theModelPageShowsTheFiguresTheRigSentAndNoOthers() {
        val rigs = listOf(
            Rig(mapOf("alpha:7b" to 13_700_000_000, "beta:3b" to 2_300_000_000), mapOf("alpha:7b" to 9_100_000_000)),
            Rig(mapOf("gamma:14b" to 27_300_000_000, "delta:1b" to 800_000_000), mapOf("gamma:14b" to 21_600_000_000)),
        )
        for (rig in rigs) {
            val expected = (rig.installed.values + rig.running.values).map(::gb).sorted()
            assertEquals(expected, shownFigures(rig), "figures shown for $rig")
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
