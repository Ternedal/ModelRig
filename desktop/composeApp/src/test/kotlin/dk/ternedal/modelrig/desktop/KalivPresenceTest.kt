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
    fun eachStateComesFromTheRequestAtTheRig() {
        // No request at the rig: rest, whatever the chat shows. The streaming bubble alone (a turn
        // admission may still refuse) is not a turn (ChatGPT 6439849536 P2-A2).
        assertEquals(KalivPresence.Rest, kalivPresenceOf(false, null, false, ""))
        assertEquals(KalivPresence.Rest, kalivPresenceOf(false, "user", false, "Hej"))
        assertEquals(KalivPresence.Rest, kalivPresenceOf(false, "assistant", true, ""))
        assertEquals(KalivPresence.Rest, kalivPresenceOf(false, "assistant", true, "Hej")) // storing after the rig answered
        assertEquals(KalivPresence.Rest, kalivPresenceOf(false, "assistant", false, "Fejl: …"))
        // At the rig, no answer text streaming: thinking. Also a tools turn and an approved
        // confirmation's continuation, whose newest message is the answer before the card
        // (Codex 6439721799).
        assertEquals(KalivPresence.Thinking, kalivPresenceOf(true, "assistant", true, ""))
        assertEquals(KalivPresence.Thinking, kalivPresenceOf(true, "user", false, "Hej"))
        assertEquals(KalivPresence.Thinking, kalivPresenceOf(true, "assistant", false, "⚙ Kaliv foreslår: …"))
        // At the rig with answer text streaming in: speaking.
        assertEquals(KalivPresence.Speaking, kalivPresenceOf(true, "assistant", true, "Hej"))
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

    /** The database's write lock: held by the test, it holds a turn's admission back. */
    private fun persistLock(db: DesktopChatDb): Any =
        DesktopChatDb::class.java.getDeclaredField("persistLock").apply { isAccessible = true }.get(db)

    private class FakeRig : AutoCloseable {
        val requests = java.util.concurrent.atomic.AtomicInteger()
        val received = CountDownLatch(1)
        val firstWords = CountDownLatch(1)
        val finish = CountDownLatch(1)
        private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/api/chat") { ex ->
                ex.requestBody.readAllBytes()
                requests.incrementAndGet()
                received.countDown()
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
            createContext("/") { ex -> ex.sendResponseHeaders(404, -1); ex.close() }
            start()
        }
        val url get() = "http://127.0.0.1:${server.address.port}"
        override fun close() { firstWords.countDown(); finish.countDown(); server.stop(0) }
    }

    private fun ImageComposeScene.send(text: String) {
        val input = nodes().first {
            it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Skriv til Kaliv") == true &&
                it.config.getOrNull(SemanticsActions.SetText) != null
        }
        input.config[SemanticsActions.SetText].action!!.invoke(AnnotatedString(text))
        settle()
        nodes().first { it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Send besked (Ctrl+Enter)") == true }
            .config[SemanticsActions.OnClick].action!!.invoke()
    }

    private fun ImageComposeScene.texts() = nodes().flatMap { n -> n.config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text } }

    @Test
    fun theRailFollowsATurnFromTheRigAndNotBeforeItIsAdmitted() {
        FakeRig().use { rig ->
            DesktopChatDb(":memory:").use { db ->
                db.putSetting("localUrl", rig.url)
                val scene = ImageComposeScene(1240, 820, Density(1f)) { DesktopWorkspace(db) { null } }
                try {
                    scene.settle()
                    scene.awaitPresence(KalivPresence.Rest)
                    // Admission held back: the chat shows its bubble, the rig has nothing, the ankh rests.
                    synchronized(persistLock(db)) {
                        scene.send("Hej Kaliv")
                        repeat(4) { scene.settle() }
                        assertEquals(0, rig.requests.get(), "a request reached the rig before admission")
                        assertEquals(setOf(KalivPresence.Rest.description), scene.presenceShown(), "the ankh before admission")
                    }
                    // Admitted, and the rig has the request: thinking.
                    assertTrue(rig.received.await(10, TimeUnit.SECONDS), "the rig never received the turn")
                    scene.awaitPresence(KalivPresence.Thinking)
                    rig.firstWords.countDown()
                    scene.awaitPresence(KalivPresence.Speaking)
                    rig.finish.countDown()
                    scene.awaitPresence(KalivPresence.Rest)
                } finally {
                    scene.close()
                }
            }
        }
    }

    @Test
    fun aRefusedTurnNeverShowsThinking() {
        FakeRig().use { rig ->
            DesktopChatDb(":memory:").use { db ->
                db.putSetting("localUrl", rig.url)
                val scene = ImageComposeScene(1240, 820, Density(1f)) { DesktopWorkspace(db) { null } }
                try {
                    scene.settle()
                    // A first turn makes the conversation.
                    rig.firstWords.countDown(); rig.finish.countDown()
                    scene.send("Hej Kaliv")
                    assertTrue(rig.received.await(10, TimeUnit.SECONDS))
                    scene.awaitPresence(KalivPresence.Rest)
                    val deadline = System.nanoTime() + 10_000_000_000
                    while (System.nanoTime() < deadline && scene.texts().none { "der." in it }) scene.settle()
                    // The second turn's admission is held while its conversation is deleted on this
                    // pc: the turn is refused (not stored, not sent).
                    val seen = mutableSetOf<String>()
                    synchronized(persistLock(db)) {
                        scene.send("Og en til")
                        repeat(3) { scene.settle(); seen += scene.presenceShown() }
                        db.listConversations().forEach { db.deleteConversation(it.id) }
                    }
                    val until = System.nanoTime() + 5_000_000_000
                    while (System.nanoTime() < until && scene.texts().none { "kunne ikke gemmes" in it }) {
                        scene.settle(); seen += scene.presenceShown()
                    }
                    assertTrue(scene.texts().any { "kunne ikke gemmes" in it }, "the turn was not refused: ${scene.texts()}")
                    repeat(4) { scene.settle(); seen += scene.presenceShown() }
                    assertEquals(1, rig.requests.get(), "the refused turn reached the rig")
                    assertEquals(setOf(KalivPresence.Rest.description), seen, "the ankh during a refused turn")
                } finally {
                    scene.close()
                }
            }
        }
    }
}
