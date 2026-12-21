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

    /**
     * A simulated rig. As a direct Ollama it answers /api/chat; as the rig (asRig) it also keeps
     * conversations, so a turn runs the rig's preflight (PUT /api/v1/conversations/{id}) after
     * admission and before /api/v1/chat. The preflight can be held ([preflightGate]) or refused
     * ([preflightStatus]). [requests] counts answering requests only.
     */
    private class FakeRig(val asRig: Boolean = false, val preflightStatus: Int = 201) : AutoCloseable {
        val requests = java.util.concurrent.atomic.AtomicInteger()
        val preflights = java.util.concurrent.atomic.AtomicInteger()
        val received = CountDownLatch(1)
        val firstWords = CountDownLatch(1)
        val finish = CountDownLatch(1)
        val preflightGate = CountDownLatch(if (asRig) 1 else 0)
        private fun respond(ex: com.sun.net.httpserver.HttpExchange, status: Int, body: String) {
            val bytes = body.toByteArray()
            ex.responseHeaders.add("Content-Type", "application/json")
            ex.sendResponseHeaders(status, if (bytes.isEmpty()) -1 else bytes.size.toLong())
            ex.responseBody.use { it.write(bytes) }
        }
        private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            executor = java.util.concurrent.Executors.newCachedThreadPool()
            createContext(if (asRig) "/api/v1/chat" else "/api/chat") { ex ->
                ex.requestBody.readAllBytes()
                requests.incrementAndGet()
                received.countDown()
                ex.responseHeaders.add("Content-Type", "application/x-ndjson")
                ex.sendResponseHeaders(200, 0)
                ex.responseBody.use { out ->
                    check(firstWords.await(20, TimeUnit.SECONDS))
                    out.write("""{"model":"m","message":{"role":"assistant","content":"Hej "},"done":false}""".toByteArray() + 10)
                    out.flush()
                    check(finish.await(20, TimeUnit.SECONDS))
                    out.write("""{"model":"m","message":{"role":"assistant","content":"der."},"done":true}""".toByteArray() + 10)
                    out.flush()
                }
            }
            if (asRig) createContext("/api/v1/conversations") { ex ->
                ex.requestBody.readAllBytes()
                val path = ex.requestURI.path
                when {
                    ex.requestMethod == "GET" && path == "/api/v1/conversations" ->
                        respond(ex, 200, """{"conversations":[],"has_more":false,"next_cursor":""}""")
                    ex.requestMethod == "PUT" -> {
                        preflights.incrementAndGet()
                        preflightGate.await(20, TimeUnit.SECONDS)
                        respond(ex, preflightStatus, if (preflightStatus < 300) "{}" else """{"error":"store unavailable"}""")
                    }
                    else -> respond(ex, 404, "")
                }
            }
            createContext("/") { ex -> ex.sendResponseHeaders(404, -1); ex.close() }
            start()
        }
        val url get() = "http://127.0.0.1:${server.address.port}"
        fun configure(db: DesktopChatDb) {
            db.putSetting("localUrl", url)
            if (asRig) { db.putSetting("localPath", "/api/v1/chat"); db.putSetting("deviceToken", "kaliv-test-token") }
        }
        override fun close() { preflightGate.countDown(); firstWords.countDown(); finish.countDown(); server.stop(0) }
    }

    private fun ImageComposeScene.sendEnabled(): Boolean = nodes().any {
        it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Send besked (Ctrl+Enter)") == true &&
            it.config.getOrNull(SemanticsProperties.Disabled) == null
    }

    /** The composer takes a new turn: its text field is enabled (newTurnEnabled = !busy && no card). */
    private fun ImageComposeScene.turnOver(): Boolean = nodes().any {
        it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Skriv til Kaliv") == true &&
            it.config.getOrNull(SemanticsActions.SetText) != null && it.config.getOrNull(SemanticsProperties.Disabled) == null
    }

    private fun ImageComposeScene.send(text: String) {
        val input = nodes().first {
            it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Skriv til Kaliv") == true &&
                it.config.getOrNull(SemanticsActions.SetText) != null
        }
        input.config[SemanticsActions.SetText].action!!.invoke(AnnotatedString(text))
        settle()
        assertTrue(sendEnabled(), "send is not enabled for \"$text\"")
        val clicked = nodes().first { it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Send besked (Ctrl+Enter)") == true }
            .config[SemanticsActions.OnClick].action!!.invoke()
        assertTrue(clicked, "the send click was not taken")
    }

    /** Waits until the workspace takes a new turn again (the last one fully over, saved included). */
    private fun ImageComposeScene.awaitIdle() {
        val deadline = System.nanoTime() + 10_000_000_000
        while (System.nanoTime() < deadline && !turnOver()) settle()
        assertTrue(turnOver(), "the turn never ended")
    }

    private fun ImageComposeScene.texts() = nodes().flatMap { n -> n.config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text } }

    @Test
    fun theRailFollowsATurnFromTheRigAndNotBeforeItIsAdmitted() {
        FakeRig().use { rig ->
            DesktopChatDb(":memory:").use { db ->
                rig.configure(db)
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
                rig.configure(db)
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
                    // N-A4: the first turn is over, its save included, before the lock is taken.
                    scene.awaitIdle()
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

    // ---- One lifecycle (ChatGPT 6439908603 P2-A2/P2-A3).

    @Test
    fun theRequestLifecycleEndsHoweverTheRequestEnds() {
        val turn = AnswerTurn()
        assertFalse(turn.answering)
        assertEquals("svar", turn.during { assertTrue(turn.answering); "svar" })
        assertFalse(turn.answering, "after an answer")
        runCatching { turn.during { throw java.io.IOException("forbindelsen faldt") } }
        assertFalse(turn.answering, "after an exception")
        runCatching { turn.during { throw kotlinx.coroutines.CancellationException("annulleret") } }
        assertFalse(turn.answering, "after a cancellation")
    }

    @Test
    fun overlappingRequestsKeepTheTurnUntilTheLastEnds() {
        val turn = AnswerTurn()
        val firstIn = CountDownLatch(1); val releaseFirst = CountDownLatch(1)
        val secondIn = CountDownLatch(1); val releaseSecond = CountDownLatch(1)
        val first = Thread { turn.during { firstIn.countDown(); releaseFirst.await() } }.apply { start() }
        assertTrue(firstIn.await(5, TimeUnit.SECONDS))
        val second = Thread { turn.during { secondIn.countDown(); releaseSecond.await() } }.apply { start() }
        assertTrue(secondIn.await(5, TimeUnit.SECONDS))
        releaseFirst.countDown(); first.join(5000)
        assertTrue(turn.answering, "one request ended while another is still at the rig")
        releaseSecond.countDown(); second.join(5000)
        assertFalse(turn.answering)
    }

    /** Makes the database throw on the next write of a message, as a failing disk would. */
    private fun failMessageWrites(db: DesktopChatDb, fail: java.util.concurrent.atomic.AtomicBoolean) {
        val field = DesktopChatDb::class.java.getDeclaredField("conn").apply { isAccessible = true }
        val real = field.get(db) as java.sql.Connection
        val proxy = java.lang.reflect.Proxy.newProxyInstance(javaClass.classLoader, arrayOf(java.sql.Connection::class.java)) { _, m, args ->
            if (fail.get() && m.name == "prepareStatement" && (args?.firstOrNull() as? String)?.contains("INSERT INTO message", ignoreCase = true) == true) {
                throw java.sql.SQLException("disk I/O error")
            }
            try { m.invoke(real, *(args ?: emptyArray())) } catch (e: java.lang.reflect.InvocationTargetException) { throw e.targetException }
        }
        field.set(db, proxy)
    }

    @Test
    fun aFailureWhileStoringTheAnswerEndsTheTurn() {
        FakeRig().use { rig ->
            DesktopChatDb(":memory:").use { db ->
                rig.configure(db)
                val fail = java.util.concurrent.atomic.AtomicBoolean(false)
                failMessageWrites(db, fail)
                val errors = mutableListOf<Throwable>()
                val scene = ImageComposeScene(1240, 820, Density(1f)) { DesktopWorkspace(db) { null } }
                fun ImageComposeScene.step() = runCatching { settle() }.onFailure { errors += it }
                try {
                    scene.step()
                    scene.send("Hej Kaliv")
                    assertTrue(rig.received.await(10, TimeUnit.SECONDS))
                    repeat(3) { scene.step() }
                    // The answer is complete at the rig; storing it on this pc fails.
                    fail.set(true)
                    rig.firstWords.countDown(); rig.finish.countDown()
                    val deadline = System.nanoTime() + 10_000_000_000
                    while (System.nanoTime() < deadline && scene.presenceShown() != setOf(KalivPresence.Rest.description)) scene.step()
                    repeat(4) { scene.step() }
                    assertEquals(setOf(KalivPresence.Rest.description), scene.presenceShown(), "the ankh after a storing failure ($errors)")
                    // The window is alive and says what happened: the answer, not saved here.
                    assertTrue(scene.texts().any { "Hej der." in it && "ikke gemt på denne pc" in it }, "the bubble after a storing failure: ${scene.texts()}")
                    assertEquals(emptyList(), errors, "the failure escaped the turn")
                    // The turn is over: the composer takes a new message (busy was released).
                    fail.set(false)
                    scene.nodes().first {
                        it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Skriv til Kaliv") == true &&
                            it.config.getOrNull(SemanticsActions.SetText) != null
                    }.config[SemanticsActions.SetText].action!!.invoke(AnnotatedString("Igen"))
                    scene.step()
                    val send = scene.nodes().first { it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Send besked (Ctrl+Enter)") == true }
                    assertTrue(send.config.getOrNull(SemanticsProperties.Disabled) == null, "the composer stayed blocked after a storing failure ($errors)")
                } finally {
                    scene.close()
                }
            }
        }
    }

    // ---- After admission (ChatGPT 6440059147 P2-A2): the rig's preflight, then the answer.

    /** A reversible test protector: the rig path needs a device token, which DPAPI guards on Windows. */
    private object TestProtector : dk.ternedal.modelrig.desktop.data.CredentialProtector {
        override fun protect(plaintext: String): String = dk.ternedal.modelrig.desktop.data.CREDENTIAL_ENVELOPE_PREFIX + plaintext
        override fun unprotect(envelope: String): String = envelope.removePrefix(dk.ternedal.modelrig.desktop.data.CREDENTIAL_ENVELOPE_PREFIX)
    }

    @Test
    fun theRigsPreflightIsNotAnswering() {
        FakeRig(asRig = true).use { rig ->
            DesktopChatDb(":memory:", TestProtector).use { db ->
                rig.configure(db)
                val scene = ImageComposeScene(1240, 820, Density(1f)) { DesktopWorkspace(db) { null } }
                try {
                    scene.settle()
                    scene.awaitPresence(KalivPresence.Rest)
                    scene.send("Hej Kaliv")
                    // Admitted; the rig's preflight is held: no answering request, the ankh rests.
                    val deadline = System.nanoTime() + 10_000_000_000
                    while (System.nanoTime() < deadline && rig.preflights.get() == 0) scene.settle()
                    assertEquals(1, rig.preflights.get(), "the turn never reached the rig's preflight")
                    repeat(4) { scene.settle() }
                    assertEquals(0, rig.requests.get(), "an answering request went out before the preflight")
                    assertEquals(setOf(KalivPresence.Rest.description), scene.presenceShown(), "the ankh during the preflight")
                    // The preflight passes: the answer is asked for, thinking, speaking.
                    rig.preflightGate.countDown()
                    assertTrue(rig.received.await(10, TimeUnit.SECONDS), "the rig never received the answering request")
                    scene.awaitPresence(KalivPresence.Thinking)
                    rig.firstWords.countDown()
                    scene.awaitPresence(KalivPresence.Speaking)
                    // The answer ends while saving it here is held: the ankh rests, the turn is not over yet.
                    synchronized(persistLock(db)) {
                        rig.finish.countDown()
                        scene.awaitPresence(KalivPresence.Rest)
                        assertFalse(scene.turnOver(), "the turn ended before its answer was saved")
                    }
                    scene.awaitIdle()
                    assertEquals(setOf(KalivPresence.Rest.description), scene.presenceShown())
                } finally {
                    scene.close()
                }
            }
        }
    }

    @Test
    fun aPreflightTheRigRefusesNeverShowsThinking() {
        FakeRig(asRig = true, preflightStatus = 503).use { rig ->
            DesktopChatDb(":memory:", TestProtector).use { db ->
                rig.configure(db)
                rig.preflightGate.countDown()
                val scene = ImageComposeScene(1240, 820, Density(1f)) { DesktopWorkspace(db) { null } }
                try {
                    scene.settle()
                    val seen = mutableSetOf<String>()
                    scene.send("Hej Kaliv")
                    val deadline = System.nanoTime() + 10_000_000_000
                    while (System.nanoTime() < deadline && !scene.turnOver()) { scene.settle(); seen += scene.presenceShown() }
                    assertTrue(scene.turnOver(), "the refused turn never ended")
                    repeat(4) { scene.settle(); seen += scene.presenceShown() }
                    assertEquals(1, rig.preflights.get(), "the turn never reached the rig's preflight")
                    assertEquals(0, rig.requests.get(), "a refused turn asked for an answer")
                    assertTrue(scene.texts().any { it.startsWith("Fejl:") }, "the refusal is not shown: ${scene.texts()}")
                    assertEquals(setOf(KalivPresence.Rest.description), seen, "the ankh during a refused preflight")
                } finally {
                    scene.close()
                }
            }
        }
    }
}
