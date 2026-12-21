@file:OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)

package dk.ternedal.modelrig.desktop

import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.ImageComposeScene
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.Density
import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import java.net.InetSocketAddress
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotEquals
import kotlin.test.assertTrue

/** #2646 Opfølgning A: the ankh's states come from the turn itself, and only from it. */
class KalivPresenceTest {

    @Test
    fun eachStateComesFromTheTurn() {
        // No turn in flight: rest, whatever the newest message is.
        assertEquals(KalivPresence.Rest, kalivPresenceOf(false, null, false, ""))
        assertEquals(KalivPresence.Rest, kalivPresenceOf(false, "user", false, "Hej")) // never "thinking" without a turn
        assertEquals(KalivPresence.Rest, kalivPresenceOf(false, "assistant", false, "Hej"))
        assertEquals(KalivPresence.Rest, kalivPresenceOf(false, "assistant", false, "")) // a turn that ended in an error
        // Sent, nothing back yet (the user message is still the newest).
        assertEquals(KalivPresence.Thinking, kalivPresenceOf(true, "user", false, "Hej"))
        assertEquals(KalivPresence.Thinking, kalivPresenceOf(true, "assistant", true, ""))
        // Codex review 6439721799: an approved tool confirmation; the rig works on while the
        // newest message is the finished answer before the card.
        assertEquals(KalivPresence.Thinking, kalivPresenceOf(true, "assistant", false, "Jeg vil gerne køre …"))
        // Answer text streaming in.
        assertEquals(KalivPresence.Speaking, kalivPresenceOf(true, "assistant", true, "Hej"))
        assertEquals(KalivPresence.Speaking, kalivPresenceOf(false, "assistant", true, "Hej"))
    }

    private var clock = 0L

    /** Whether the last [frames] call left a frame scheduled (something still animating). */
    private var wantsFrames = false

    /** The mark alone, rendered at two moments; returns both frames' pixels. */
    private fun frames(presence: KalivPresence, motion: Boolean, focused: Boolean, dark: Boolean = true): Pair<IntArray, IntArray> {
        val scene = ImageComposeScene(64, 64, Density(1f)) {
            KalivTheme(dark = dark) { KalivPresenceMark(48, presence, motion, focused) }
        }
        try {
            fun shot(): IntArray {
                clock += 350_000_000
                val image = scene.render(clock)
                val bitmap = org.jetbrains.skia.Bitmap.makeFromImage(image)
                image.close()
                return IntArray(64 * 64) { bitmap.getColor(it % 64, it / 64) }
            }
            shot()
            val pair = shot() to shot()
            wantsFrames = scene.hasInvalidations()
            return pair
        } finally {
            scene.close()
        }
    }

    @Test
    fun everyStateLooksDifferentWithReducedMotion() {
        val still = KalivPresence.entries.associateWith { frames(it, motion = false, focused = true).first }
        for (a in KalivPresence.entries) for (b in KalivPresence.entries) if (a < b) {
            assertFalse(still[a].contentEquals(still[b]), "$a and $b look the same without motion")
        }
    }

    @Test
    fun onlyAnActiveTurnAnimatesAndOnlyWhenAllowed() {
        // Rest never animates: an idle window draws no frames for the ankh.
        val rest = frames(KalivPresence.Rest, motion = true, focused = true)
        assertTrue(rest.first.contentEquals(rest.second), "rest moved")
        assertFalse(wantsFrames, "rest keeps asking for frames")
        for (active in listOf(KalivPresence.Thinking, KalivPresence.Speaking)) {
            val moving = frames(active, motion = true, focused = true)
            assertFalse(moving.first.contentEquals(moving.second), "$active did not move with motion on")
            assertTrue(wantsFrames, "$active stopped asking for frames")
            val noMotion = frames(active, motion = false, focused = true)
            assertTrue(noMotion.first.contentEquals(noMotion.second), "$active moved with motion off")
            assertFalse(wantsFrames, "$active asks for frames with motion off")
            val unfocused = frames(active, motion = true, focused = false)
            assertTrue(unfocused.first.contentEquals(unfocused.second), "$active moved in an unfocused window")
        }
    }

    // ---- The real source: a turn against a simulated rig, end to end through the workspace.

    private fun tree(n: SemanticsNode): List<SemanticsNode> = listOf(n) + n.children.flatMap(::tree)
    private fun ImageComposeScene.nodes() = tree(semanticsOwners.first().rootSemanticsNode)
    private fun ImageComposeScene.settle() = repeat(6) { clock += 50_000_000; render(clock).close(); Thread.sleep(20) }
    private fun ImageComposeScene.presenceShown(): Set<String> = nodes().mapNotNull { n ->
        n.config.getOrNull(SemanticsProperties.ContentDescription)?.firstOrNull { it.startsWith("Kaliv ") &&
            KalivPresence.entries.any { p -> p.description == it } }
    }.toSet()
    private fun ImageComposeScene.awaitPresence(p: KalivPresence) {
        val deadline = System.nanoTime() + 10_000_000_000
        while (System.nanoTime() < deadline && presenceShown() != setOf(p.description)) settle()
        assertEquals(setOf(p.description), presenceShown(), "the rail's ankh")
    }

    @Test
    fun theRailFollowsATurnFromTheRig() {
        val firstWords = CountDownLatch(1)
        val finish = CountDownLatch(1)
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/api/chat") { ex ->
            ex.requestBody.readAllBytes()
            ex.responseHeaders.add("Content-Type", "application/x-ndjson")
            ex.sendResponseHeaders(200, 0)
            ex.responseBody.use { out ->
                firstWords.await(20, TimeUnit.SECONDS)
                out.write("""{"model":"m","message":{"role":"assistant","content":"Hej "},"done":false}""".toByteArray() + 10)
                out.flush()
                finish.await(20, TimeUnit.SECONDS)
                out.write("""{"model":"m","message":{"role":"assistant","content":"der."},"done":true}""".toByteArray() + 10)
                out.flush()
            }
        }
        server.createContext("/") { ex -> ex.sendResponseHeaders(404, -1); ex.close() }
        server.start()
        try {
            DesktopChatDb(":memory:").use { db ->
                db.putSetting("localUrl", "http://127.0.0.1:${server.address.port}")
                val scene = ImageComposeScene(1240, 820, Density(1f)) { DesktopWorkspace(db) { null } }
                try {
                    scene.settle()
                    scene.awaitPresence(KalivPresence.Rest)
                    val input = scene.nodes().first {
                        it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Skriv til Kaliv") == true &&
                            it.config.getOrNull(SemanticsActions.SetText) != null
                    }
                    input.config[SemanticsActions.SetText].action!!.invoke(AnnotatedString("Hej Kaliv"))
                    scene.settle()
                    val send = scene.nodes().first {
                        it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Send besked (Ctrl+Enter)") == true
                    }
                    send.config[SemanticsActions.OnClick].action!!.invoke()
                    // Sent, nothing back yet: thinking.
                    scene.awaitPresence(KalivPresence.Thinking)
                    firstWords.countDown()
                    // Words streaming in: speaking.
                    scene.awaitPresence(KalivPresence.Speaking)
                    finish.countDown()
                    // The answer is done: rest.
                    scene.awaitPresence(KalivPresence.Rest)
                    assertNotEquals(emptySet(), scene.presenceShown())
                } finally {
                    firstWords.countDown(); finish.countDown()
                    scene.close()
                }
            }
        } finally {
            server.stop(0)
        }
    }
}
