@file:OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)

package dk.ternedal.modelrig.desktop

import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.text.AnnotatedString
import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.data.DesktopChatDb
import java.net.InetSocketAddress
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotEquals
import kotlin.test.assertTrue

private const val LOCAL_MODEL = "kaliv-test:1b"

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
        val scene = UiThreadScene(64, 64) {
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

    // One thread for the whole scene, see UiThreadScene.kt.
    private fun <T> ui(block: () -> T): T = onUiThread(block)

    private fun scene(content: @androidx.compose.runtime.Composable () -> Unit): UiThreadScene =
        UiThreadScene(content = content)

    private fun workspace(db: DesktopChatDb): UiThreadScene = scene { DesktopWorkspace(db) { null } }

    /** The harness itself: work after an IO step is back on the thread that draws. */
    @Test
    fun aTurnsCoroutineResumesOnTheThreadThatDraws() {
        lateinit var scope: kotlinx.coroutines.CoroutineScope
        val scene = scene { scope = androidx.compose.runtime.rememberCoroutineScope() }
        try {
            val resumed = java.util.concurrent.CompletableFuture<Boolean>()
            // Released only when the launching ui {} has returned: the coroutine must suspend.
            val launched = CountDownLatch(1)
            ui {
                scope.launch {
                    withContext(Dispatchers.IO) { check(launched.await(10, TimeUnit.SECONDS)) }
                    resumed.complete(java.awt.EventQueue.isDispatchThread())
                }
            }
            launched.countDown()
            val deadline = System.nanoTime() + 10_000_000_000
            while (System.nanoTime() < deadline && !resumed.isDone) scene.settle()
            assertTrue(resumed.get(1, TimeUnit.SECONDS), "the turn's coroutine resumed off the UI thread")
        } finally {
            scene.close()
        }
    }

    // Every owner: a dialog (the confirmation card) has its own.
    private fun UiThreadScene.settle() = repeat(6) { clock += 50_000_000; render(clock).close(); Thread.sleep(20) }
    private fun UiThreadScene.presenceShown(): Set<String> = nodes().mapNotNull { n ->
        n.config.getOrNull(SemanticsProperties.ContentDescription)?.firstOrNull { it.startsWith("Kaliv ") &&
            KalivPresence.entries.any { p -> p.description == it } }
    }.toSet()
    private fun UiThreadScene.awaitPresence(p: KalivPresence) {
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
    private class FakeRig(
        val asRig: Boolean = false,
        val preflightStatus: Int = 201,
        /** Tools: what /api/v1/tools/chat/stream answers, then what each /api/v1/tools/confirm answers (status, body). */
        val toolsTurn: String? = null,
        val confirms: List<Pair<Int, String>> = emptyList(),
        /** #2663: the authority's own read of a conversation answers that it was deleted on the rig. */
        val goneOnRead: Boolean = false,
    ) : AutoCloseable {
        val toolsRequests = java.util.concurrent.atomic.AtomicInteger()
        /** Holds the tools turn's answer until the test has set up what it needs. */
        val toolsGate = CountDownLatch(1)
        val confirmRequests = java.util.concurrent.atomic.AtomicInteger()
        private val pool = java.util.concurrent.Executors.newCachedThreadPool()
        val requests = java.util.concurrent.atomic.AtomicInteger()
        /** What each chat request sent, in order. */
        val chatBodies = java.util.concurrent.CopyOnWriteArrayList<String>()
        val ragBodies = java.util.concurrent.CopyOnWriteArrayList<String>()
        val toolsBodies = java.util.concurrent.CopyOnWriteArrayList<String>()
        /** The conversation and message ids each answering request (chat or tools) named, in order. */
        val turnIds = java.util.concurrent.CopyOnWriteArrayList<Pair<String?, String?>>()
        private fun noteIds(ex: com.sun.net.httpserver.HttpExchange) {
            turnIds += ex.requestHeaders.getFirst("X-Kaliv-Conversation-ID") to ex.requestHeaders.getFirst("X-Kaliv-Client-Message-ID")
        }
        /** The next answering requests fail with 500 / stop after the first words / say nothing. */
        val failNext = java.util.concurrent.atomic.AtomicInteger()
        val cutNext = java.util.concurrent.atomic.AtomicInteger()
        val emptyNext = java.util.concurrent.atomic.AtomicInteger()
        /** The next chat requests are answered with the authority's own 410. */
        val goneNext = java.util.concurrent.atomic.AtomicInteger()
        private fun java.util.concurrent.atomic.AtomicInteger.take() = getAndUpdate { if (it > 0) it - 1 else 0 } > 0
        /** Whether the rig keeps conversations (asRig); off it answers 404, as a rig without them. */
        val keeps = java.util.concurrent.atomic.AtomicBoolean(asRig)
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
            executor = pool
            if (toolsTurn != null) {
                createContext("/api/v1/tools/chat/stream") { ex ->
                    toolsBodies += String(ex.requestBody.readAllBytes())
                    noteIds(ex)
                    toolsRequests.incrementAndGet()
                    check(toolsGate.await(20, TimeUnit.SECONDS))
                    if (failNext.take()) { respond(ex, 500, "{}"); return@createContext }
                    // As the rig: a recorded turn (sent with the conversation header) is answered
                    // with the user message's sequence number in the conversation.
                    if (asRig && ex.requestHeaders.getFirst("X-Kaliv-Conversation-ID") != null) {
                        ex.responseHeaders.add("X-Kaliv-Conversation-User-Seq", "1")
                    }
                    respond(ex, 200, """{"result":$toolsTurn}""" + "\n")
                }
                createContext("/api/v1/tools/confirm") { ex ->
                    ex.requestBody.readAllBytes()
                    val (status, body) = confirms[confirmRequests.getAndIncrement()]
                    respond(ex, status, body)
                }
            }
            createContext(if (asRig) "/api/v1/chat" else "/api/chat") { ex ->
                chatBodies += String(ex.requestBody.readAllBytes())
                noteIds(ex)
                requests.incrementAndGet()
                received.countDown()
                if (failNext.take()) { respond(ex, 500, "{}"); return@createContext }
                if (goneNext.take()) { respond(ex, 410, """{"error":"conversation deleted"}"""); return@createContext }
                val cut = cutNext.take()
                val empty = emptyNext.take()
                ex.responseHeaders.add("Content-Type", "application/x-ndjson")
                ex.sendResponseHeaders(200, 0)
                ex.responseBody.use { out ->
                    check(firstWords.await(20, TimeUnit.SECONDS))
                    if (empty) {
                        out.write("""{"model":"m","message":{"role":"assistant","content":""},"done":true}""".toByteArray() + 10)
                        return@use
                    }
                    out.write("""{"model":"m","message":{"role":"assistant","content":"Hej "},"done":false}""".toByteArray() + 10)
                    out.flush()
                    if (cut) return@use
                    check(finish.await(20, TimeUnit.SECONDS))
                    out.write("""{"model":"m","message":{"role":"assistant","content":"der."},"done":true}""".toByteArray() + 10)
                    out.flush()
                }
            }
            // Documents: one source, and an answer that names it before the words.
            if (asRig) createContext("/api/v1/rag/sources") { ex -> respond(ex, 200, """{"sources":[{"source":"noter.pdf"}]}""") }
            if (asRig) createContext("/api/v1/rag/chat") { ex ->
                ragBodies += String(ex.requestBody.readAllBytes())
                noteIds(ex)
                if (failNext.take()) { respond(ex, 500, "{}"); return@createContext }
                val cut = cutNext.take()
                ex.responseHeaders.add("Content-Type", "application/x-ndjson")
                if (ex.requestHeaders.getFirst("X-Kaliv-Conversation-ID") != null) ex.responseHeaders.add("X-Kaliv-Conversation-User-Seq", "1")
                ex.sendResponseHeaders(200, 0)
                ex.responseBody.use { out ->
                    fun line(json: String) { out.write((json + "\n").toByteArray()); out.flush() }
                    line("""{"sources":[{"source":"noter.pdf"}]}""")
                    line("""{"phase":"generating"}""")
                    line("""{"message":{"content":"Ifølge "},"done":false}""")
                    if (!cut) {
                        line("""{"message":{"content":"noterne."},"done":false}""")
                        line("""{"message":{"content":""},"done":true}""")
                    }
                }
            }
            if (asRig) createContext("/api/v1/conversations") { ex ->
                ex.requestBody.readAllBytes()
                val path = ex.requestURI.path
                when {
                    !keeps.get() -> respond(ex, 404, "")
                    ex.requestMethod == "GET" && path == "/api/v1/conversations" ->
                        respond(ex, 200, """{"conversations":[],"has_more":false,"next_cursor":""}""")
                    ex.requestMethod == "GET" && goneOnRead && path.startsWith("/api/v1/conversations/") ->
                        respond(ex, 410, """{"error":"conversation deleted"}""")
                    ex.requestMethod == "PUT" -> {
                        preflights.incrementAndGet()
                        preflightGate.await(20, TimeUnit.SECONDS)
                        respond(ex, preflightStatus, if (preflightStatus < 300) "{}" else """{"error":"store unavailable"}""")
                    }
                    else -> respond(ex, 404, "")
                }
            }
            // #2545: a direct Ollama is asked whether the model runs on it before each message.
            if (!asRig) {
                createContext("/api/tags") { ex ->
                    respond(ex, 200, """{"models":[{"name":"$LOCAL_MODEL","size":5,"details":{"format":"gguf"}}]}""")
                }
                createContext("/api/show") { ex ->
                    ex.requestBody.readAllBytes()
                    respond(ex, 200, """{"details":{"format":"gguf"},"modelfile":"FROM x"}""")
                }
            }
            createContext("/") { ex -> ex.sendResponseHeaders(404, -1); ex.close() }
            start()
        }
        val url get() = "http://127.0.0.1:${server.address.port}"
        fun configure(db: DesktopChatDb) {
            db.putSetting("localUrl", url)
            db.putSetting("localModel", LOCAL_MODEL)
            if (asRig || toolsTurn != null) { db.putSetting("localPath", "/api/v1/chat"); db.putSetting("deviceToken", "kaliv-test-token") }
            if (toolsTurn != null) db.putSetting("toolsMode", "true")
        }
        override fun close() {
            preflightGate.countDown(); firstWords.countDown(); finish.countDown(); toolsGate.countDown()
            server.stop(0)
            pool.shutdownNow()
        }
    }

    private fun UiThreadScene.sendEnabled(): Boolean = nodes().any {
        it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Send besked (Ctrl+Enter)") == true &&
            it.config.getOrNull(SemanticsProperties.Disabled) == null
    }

    /** The composer takes a new turn: its text field is enabled (newTurnEnabled = !busy && no card). */
    private fun UiThreadScene.turnOver(): Boolean = nodes().any {
        it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Skriv til Kaliv") == true &&
            it.config.getOrNull(SemanticsActions.SetText) != null && it.config.getOrNull(SemanticsProperties.Disabled) == null
    }

    private fun UiThreadScene.send(text: String) {
        val input = nodes().first {
            it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Skriv til Kaliv") == true &&
                it.config.getOrNull(SemanticsActions.SetText) != null
        }
        ui { input.config[SemanticsActions.SetText].action!!.invoke(AnnotatedString(text)) }
        settle()
        assertTrue(sendEnabled(), "send is not enabled for \"$text\"")
        val button = nodes().first { it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Send besked (Ctrl+Enter)") == true }
        val clicked = ui { button.config[SemanticsActions.OnClick].action!!.invoke() }
        assertTrue(clicked, "the send click was not taken")
    }

    /** Waits until the workspace takes a new turn again (the last one fully over, saved included). */
    private fun UiThreadScene.awaitIdle() {
        val deadline = System.nanoTime() + 10_000_000_000
        while (System.nanoTime() < deadline && !turnOver()) settle()
        assertTrue(turnOver(), "the turn never ended")
    }

    private fun UiThreadScene.texts() = nodes().flatMap { n -> n.config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text } }

    @Test
    fun theRailFollowsATurnFromTheRigAndNotBeforeItIsAdmitted() {
        FakeRig().use { rig ->
            DesktopChatDb(":memory:").use { db ->
                rig.configure(db)
                val scene = workspace(db)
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
                val scene = workspace(db)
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
        var first: Thread? = null; var second: Thread? = null
        try {
            first = Thread { turn.during { firstIn.countDown(); releaseFirst.await() } }.apply { start() }
            assertTrue(firstIn.await(5, TimeUnit.SECONDS))
            second = Thread { turn.during { secondIn.countDown(); releaseSecond.await() } }.apply { start() }
            assertTrue(secondIn.await(5, TimeUnit.SECONDS))
            releaseFirst.countDown(); first.join(5000)
            assertTrue(turn.answering, "one request ended while another is still out")
            releaseSecond.countDown(); second.join(5000)
            assertFalse(turn.answering)
        } finally {
            releaseFirst.countDown(); releaseSecond.countDown()
            first?.join(5000); second?.join(5000)
        }
    }

    @Test
    fun aRequestEndingAsAnotherBeginsNeverClearsTheNewOne() {
        // P2-A4 (ChatGPT 6440338800): requests end and begin across threads; inside every request
        // the state must say answering, and after the last it must say rest.
        val turn = AnswerTurn()
        val wrong = java.util.concurrent.atomic.AtomicInteger()
        val start = CountDownLatch(1)
        val threads = (1..8).map {
            Thread {
                start.await()
                repeat(20_000) { turn.during { if (!turn.answering) wrong.incrementAndGet() } }
            }.apply { start() }
        }
        start.countDown()
        threads.forEach { it.join(30_000) }
        assertEquals(0, wrong.get(), "a request ran while the state said rest")
        assertFalse(turn.answering, "the state did not return to rest")
    }

    /** Makes the database throw on the next write of a message, as a failing disk would. */
    private fun failMessageWrites(db: DesktopChatDb, fail: java.util.concurrent.atomic.AtomicBoolean) =
        failMessageWrites(db) { fail.get() }

    private fun failMessageWrites(db: DesktopChatDb, shouldFail: () -> Boolean) =
        failStatements(db) { it.contains("INSERT INTO message", ignoreCase = true) && shouldFail() }

    private fun failStatements(db: DesktopChatDb, fails: (String) -> Boolean) {
        val field = DesktopChatDb::class.java.getDeclaredField("conn").apply { isAccessible = true }
        val real = field.get(db) as java.sql.Connection
        val proxy = java.lang.reflect.Proxy.newProxyInstance(javaClass.classLoader, arrayOf(java.sql.Connection::class.java)) { _, m, args ->
            if (m.name == "prepareStatement" && (args?.firstOrNull() as? String)?.let(fails) == true) {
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
                val scene = workspace(db)
                fun UiThreadScene.step() = runCatching { settle() }.onFailure { errors += it }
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
                    }.let { field -> ui { field.config[SemanticsActions.SetText].action!!.invoke(AnnotatedString("Igen")) } }
                    scene.step()
                    val send = scene.nodes().first { it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Send besked (Ctrl+Enter)") == true }
                    assertTrue(send.config.getOrNull(SemanticsProperties.Disabled) == null, "the composer stayed blocked after a storing failure ($errors)")
                    // ChatGPT 6440338800 (non-blocking): the next turn actually reaches the rig.
                    assertTrue(ui { send.config[SemanticsActions.OnClick].action!!.invoke() })
                    val next = System.nanoTime() + 10_000_000_000
                    while (System.nanoTime() < next && rig.requests.get() < 2) scene.step()
                    assertEquals(2, rig.requests.get(), "the turn after a storing failure never reached the rig")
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
                val scene = workspace(db)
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
                val scene = workspace(db)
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

    // ---- The confirmation card's lifecycle when storing fails (ChatGPT 6440338800 P2-A3b).

    private val job1 = "a".repeat(32)
    private val job2 = "b".repeat(32)
    private fun media(id: String) = """[{"job_id":"$id","status_url":"/api/v1/media/jobs/$id","kind":"image"}]"""
    private fun card(id: String, summary: String, jobs: String = "[]") =
        """{"status":"confirmation_required","confirmation_id":"$id","summary":"$summary","tool":"note_append","risk":"write","impact":"write","media_jobs":$jobs}"""

    private fun UiThreadScene.cardShown(summary: String) = texts().any { it == summary } && texts().any { it == "Godkend" }
    private fun UiThreadScene.decide(label: String) {
        val button = nodes().first { n -> n.config.getOrNull(SemanticsActions.OnClick) != null &&
            n.tree().any { it.config.getOrNull(SemanticsProperties.Text)?.firstOrNull()?.text == label } &&
            n.config.getOrNull(SemanticsProperties.Disabled) == null }
        assertTrue(ui { button.config[SemanticsActions.OnClick].action!!.invoke() }, "$label was not taken")
    }
    /** The card's decision is offered and enabled (its Godkend button takes a click). */
    private fun UiThreadScene.decisionEnabled(): Boolean = nodes().any { n ->
        n.config.getOrNull(SemanticsActions.OnClick) != null && n.config.getOrNull(SemanticsProperties.Disabled) == null &&
            n.tree().any { it.config.getOrNull(SemanticsProperties.Text)?.firstOrNull()?.text == "Godkend" }
    }

    private fun UiThreadScene.awaitText(what: String, p: (List<String>) -> Boolean) {
        val deadline = System.nanoTime() + 10_000_000_000
        while (System.nanoTime() < deadline && !p(texts())) settle()
        assertTrue(p(texts()), "$what: ${texts()}")
    }

    /**
     * A tools turn against [rig]; message storage fails from when the test sets the flag. With
     * [failBeforeCard] it is set while the rig holds the card back, so the card's own save fails.
     */
    private fun withToolsTurn(rig: FakeRig, failBeforeCard: Boolean = false,
                              body: (UiThreadScene, java.util.concurrent.atomic.AtomicBoolean) -> Unit) {
        DesktopChatDb(":memory:", TestProtector).use { db ->
            rig.configure(db)
            val fail = java.util.concurrent.atomic.AtomicBoolean(false)
            failMessageWrites(db, fail)
            val scene = workspace(db)
            try {
                scene.settle()
                scene.send("Gem en note")
                val deadline = System.nanoTime() + 10_000_000_000
                while (System.nanoTime() < deadline && rig.toolsRequests.get() == 0) scene.settle()
                assertEquals(1, rig.toolsRequests.get(), "the tools turn never reached the rig")
                if (failBeforeCard) fail.set(true)
                rig.toolsGate.countDown()
                body(scene, fail)
            } finally {
                scene.close()
            }
        }
    }

    @Test
    fun theFirstCardStaysWhenItsMediaCannotBeSaved() {
        FakeRig(toolsTurn = card("c1", "Gem noten om backup", media(job1))).use { rig ->
            withToolsTurn(rig, failBeforeCard = true) { scene, _ ->
                // Admission stored the user message; the card's queued media cannot be saved.
                scene.awaitText("the card the rig holds is shown") { t -> t.contains("Gem noten om backup") && t.contains("Godkend") }
                val deadline = System.nanoTime() + 10_000_000_000
                while (System.nanoTime() < deadline && !scene.decisionEnabled()) scene.settle()
                assertTrue(scene.decisionEnabled(), "the card's decision is not enabled after the failed save")
                assertEquals(setOf(KalivPresence.Rest.description), scene.presenceShown())
            }
        }
    }

    @Test
    fun aChainedCardReplacesTheOldOneWhenSavingFails() {
        FakeRig(toolsTurn = card("c1", "Første skrivning"),
            confirms = listOf(200 to card("c2", "Anden skrivning", media(job2)))).use { rig ->
            withToolsTurn(rig) { scene, fail ->
                scene.awaitText("first card") { t -> t.contains("Første skrivning") && t.contains("Godkend") }
                fail.set(true)
                scene.decide("Godkend")
                scene.awaitText("the chained card, not the old one") { t -> t.contains("Anden skrivning") && !t.contains("Første skrivning") }
                assertEquals(1, rig.confirmRequests.get())
                // The save attempt is over when the decision is enabled again (busy released).
                val deadline = System.nanoTime() + 10_000_000_000
                while (System.nanoTime() < deadline && !scene.decisionEnabled()) scene.settle()
                assertTrue(scene.decisionEnabled(), "the chained card's decision is not enabled")
            }
        }
    }

    @Test
    fun aFinishedConfirmationClearsTheCardWhenSavingFails() {
        FakeRig(toolsTurn = card("c1", "Skriv noten"),
            confirms = listOf(200 to """{"status":"done","answer":"Noten er gemt på riggen."}""")).use { rig ->
            withToolsTurn(rig) { scene, fail ->
                scene.awaitText("card") { t -> t.contains("Skriv noten") && t.contains("Godkend") }
                fail.set(true)
                scene.decide("Godkend")
                scene.awaitText("the finished card is gone and the answer is shown") { t ->
                    !t.contains("Godkend") && t.any { "Noten er gemt på riggen." in it } }
                assertTrue(scene.turnOver(), "the composer is not free after the confirmation")
            }
        }
    }

    @Test
    fun aCardTheRigNoLongerHoldsIsReleasedWhenSavingFails() {
        FakeRig(toolsTurn = card("c1", "Skriv noten"),
            confirms = listOf(409 to """{"error":"confirmation no longer active"}""")).use { rig ->
            withToolsTurn(rig) { scene, fail ->
                scene.awaitText("card") { t -> t.contains("Skriv noten") && t.contains("Godkend") }
                fail.set(true)
                scene.decide("Godkend")
                scene.awaitText("the card is released") { t -> !t.contains("Godkend") }
                assertTrue(scene.turnOver(), "the composer is not free after the released card")
            }
        }
    }

    // ---- A confirmation answer with a timer whose line cannot be saved (ChatGPT 6440739475).

    private val timerId = "c".repeat(32)
    private val timer = """[{"schema":"kaliv-client-action/timer/v1","kind":"timer","action_id":"$timerId","duration_s":600,"label":"Te"}]"""

    /** Timers with no file, no tray and a scheduler that never runs: no real timer is started. */
    private fun <T> withTestTimers(block: (MutableList<Long>) -> T): T {
        val scheduled = java.util.Collections.synchronizedList(mutableListOf<Long>())
        val notifier = object : DesktopTimers.Notifier {
            override val available = false
            override fun notify(title: String, text: String) = Unit
        }
        // A fixed clock (as DesktopTimersTest): the delay is exact, not 600 000 minus the time between
        // the deadline and the scheduling (ChatGPT 6441050141 P2-A6).
        val clock = object : DesktopTimers.Clock {
            override fun wallMs() = 1_000_000L
            override fun monoMs() = 50_000L
            override val epoch = "test"
        }
        DesktopTimersHost.forTests = DesktopTimers(null, notifier, clock) { delay, _ -> scheduled += delay; DesktopTimers.Cancel { } }
        try {
            return block(scheduled)
        } finally {
            DesktopTimersHost.forTests = null
        }
    }

    /** A tools turn whose confirmation answers with [confirm]; from the decision on, the first [failing] message saves fail. */
    private fun confirmWithFailingSaves(confirm: String, failing: Int,
                                        check: (UiThreadScene, DesktopChatDb) -> Unit) = withTestTimers { scheduled ->
        FakeRig(toolsTurn = card("c1", "Sæt en timer"), confirms = listOf(200 to confirm)).use { rig ->
            DesktopChatDb(":memory:", TestProtector).use { db ->
                rig.configure(db)
                val remaining = java.util.concurrent.atomic.AtomicInteger(0)
                failMessageWrites(db) { remaining.getAndDecrement() > 0 }
                val scene = workspace(db)
                try {
                    scene.settle()
                    scene.send("Sæt en timer på 10 minutter")
                    rig.toolsGate.countDown()
                    scene.awaitText("card") { t -> t.contains("Sæt en timer") && t.contains("Godkend") }
                    remaining.set(failing)
                    scene.decide("Godkend")
                    val deadline = System.nanoTime() + 10_000_000_000
                    while (System.nanoTime() < deadline && rig.confirmRequests.get() == 0) scene.settle()
                    // The decision is fully handled when the composer or the next card is free again.
                    scene.awaitText("the decision handled") { t -> t.any { "kunne ikke gemmes på denne pc" in it } }
                    repeat(4) { scene.settle() }
                    assertEquals(listOf(600_000L), scheduled.toList(), "the timer was not armed once (in the test scheduler)")
                    check(scene, db)
                } finally {
                    scene.close()
                }
            }
        }
    }

    @Test
    fun aTimerLineThatCannotBeSavedSkipsNothingOfAChainedAnswer() {
        val confirm = """{"status":"confirmation_required","confirmation_id":"c2","summary":"Gem noten bagefter","tool":"note_append","risk":"write","impact":"write","media_jobs":${media(job2)},"client_actions":$timer}"""
        confirmWithFailingSaves(confirm, failing = 1) { scene, db ->
            val t = scene.texts()
            assertTrue(t.any { it.startsWith("⏱ Timer sat") }, "the timer line is not shown: $t")
            assertTrue(t.contains("Gem noten bagefter") && t.contains("Godkend"), "the chained card is not shown: $t")
            assertTrue(scene.decisionEnabled(), "the chained card's decision is not enabled")
            assertEquals(1, t.count { "kunne ikke gemmes på denne pc" in it }, "the failure is not reported once: $t")
            // The save after the failed one still happened: the media between the cards is in the history.
            val stored = db.listConversations().flatMap { db.loadMessages(it.id) }
            assertTrue(stored.any { job2 in it.mediaJobs }, "the media between the cards was not saved: $stored")
            assertFalse(stored.any { it.content.startsWith("⏱ Timer sat") }, "the failing save was not the timer line")
        }
    }

    @Test
    fun aTimerLineThatCannotBeSavedSkipsNothingOfAFinishedAnswer() {
        val confirm = """{"status":"done","answer":"Timeren kører, og noten er gemt.","media_jobs":${media(job1)},"client_actions":$timer}"""
        confirmWithFailingSaves(confirm, failing = 1) { scene, db ->
            val t = scene.texts()
            assertTrue(t.any { it.startsWith("⏱ Timer sat") }, "the timer line is not shown: $t")
            assertTrue(t.any { "Timeren kører, og noten er gemt." in it }, "the answer is not shown: $t")
            assertFalse(t.contains("Godkend"), "the finished card is still shown: $t")
            assertEquals(1, t.count { "kunne ikke gemmes på denne pc" in it }, "the failure is not reported once: $t")
            assertTrue(scene.turnOver(), "the composer is not free")
            val stored = db.listConversations().flatMap { db.loadMessages(it.id) }
            assertTrue(stored.any { it.content == "Timeren kører, og noten er gemt." && job1 in it.mediaJobs },
                "the answer and its media were not saved: $stored")
        }
    }

    /**
     * #2663 rev. 1 (P2.1a): the rig answers a recorded card's decision with its own 410, the
     * authority's read confirms the deletion, and saving the card's line on this pc fails. The
     * conversation is still marked read-only on this pc (the mark comes before the save), and the
     * decision ends.
     */
    @Test
    fun aCardsConfirmedDeletionIsMarkedEvenWhenItsLineCannotBeSaved() = withTestTimers { _ ->
        FakeRig(asRig = true, toolsTurn = card("c1", "Slet noten"),
            confirms = listOf(410 to """{"error":"conversation deleted"}"""), goneOnRead = true).use { rig ->
            DesktopChatDb(":memory:", TestProtector).use { db ->
                rig.configure(db)
                val fail = java.util.concurrent.atomic.AtomicBoolean(false)
                failMessageWrites(db, fail)
                val scene = workspace(db)
                try {
                    scene.settle()
                    scene.send("Slet noten")
                    rig.preflightGate.countDown()
                    rig.toolsGate.countDown()
                    scene.awaitText("card") { t -> t.contains("Slet noten") && t.contains("Godkend") }
                    assertEquals(1, rig.preflights.get(), "the turn was recorded")
                    val conv = db.listConversations().single().id
                    assertFalse(db.isRigDeleted(conv))
                    fail.set(true) // every save from here on fails
                    scene.decide("Godkend")
                    // The decision is handled when the card is released (the rig's line shown).
                    scene.awaitText("the card released") { t -> !t.contains("Godkend") && t.any { "slettet" in it } }
                    val deadline = System.nanoTime() + 10_000_000_000
                    while (System.nanoTime() < deadline && !db.isRigDeleted(conv)) scene.settle()
                    assertEquals(1, rig.confirmRequests.get(), "the decision was sent once")
                    assertTrue(db.isRigDeleted(conv), "the confirmed deletion was marked despite the failing save")
                    // Read-only now: the composer takes no new turn in this conversation.
                    assertFalse(scene.turnOver(), "the conversation is read-only on screen")
                    fail.set(false)
                } finally {
                    scene.close()
                }
            }
        }
    }

    /**
     * U1-S3c-4: the line that says a turn was refused is shown, not said by Kaliv: the next turn
     * does not send it to the model as history.
     */
    @Test
    fun aRefusalLineIsNeverSentAsHistory() {
        FakeRig().use { rig ->
            DesktopChatDb(":memory:").use { db ->
                rig.configure(db)
                val fail = java.util.concurrent.atomic.AtomicBoolean(true)
                failMessageWrites(db, fail)
                val scene = workspace(db)
                try {
                    scene.settle()
                    rig.firstWords.countDown(); rig.finish.countDown()
                    scene.send("Den afviste")
                    scene.awaitText("the refusal") { t -> t.any { "kunne ikke gemmes" in it } }
                    scene.awaitIdle()
                    assertEquals(0, rig.requests.get(), "nothing was sent")
                    fail.set(false)
                    scene.send("Den sendte")
                    assertTrue(rig.received.await(10, TimeUnit.SECONDS))
                    val body = rig.chatBodies.single()
                    assertTrue("Den sendte" in body, body)
                    assertFalse("kunne ikke gemmes" in body, "the refusal line was sent as history: $body")
                    scene.awaitIdle()
                } finally {
                    scene.close()
                }
            }
        }
    }

    // ---- #2668 rev. 1: a retry through the window ----

    private fun UiThreadScene.field() = nodes().first {
        it.config.getOrNull(SemanticsProperties.ContentDescription)?.contains("Skriv til Kaliv") == true &&
            it.config.getOrNull(SemanticsActions.SetText) != null
    }
    private fun UiThreadScene.type(text: String) {
        val f = field()
        ui { f.config[SemanticsActions.SetText].action!!.invoke(AnnotatedString(text)) }
        settle()
    }
    private fun UiThreadScene.draft() = nodes().firstNotNullOfOrNull { it.config.getOrNull(SemanticsProperties.EditableText)?.text }
    private fun UiThreadScene.offersRetry() = texts().any { it == "Prøv igen" }
    private fun UiThreadScene.awaitTurnOver() { settle(); awaitIdle(); settle() }
    private fun userRows(db: DesktopChatDb, conv: Long) = db.loadMessages(conv).filter { it.role == "user" }
    private fun json(body: String) = kotlinx.serialization.json.Json.parseToJsonElement(body) as kotlinx.serialization.json.JsonObject
    private fun turns(body: String, key: String) = (json(body)[key] as kotlinx.serialization.json.JsonArray).map { m ->
        val o = m as kotlinx.serialization.json.JsonObject
        (o["role"] as kotlinx.serialization.json.JsonPrimitive).content to (o["content"] as kotlinx.serialization.json.JsonPrimitive).content
    }.filter { it.first != "system" }
    private fun withWorkspace(rig: FakeRig, db: DesktopChatDb, block: UiThreadScene.() -> Unit) {
        val scene = workspace(db)
        try { scene.settle(); scene.block() } finally { scene.close() }
    }
    private fun FakeRig.open() { preflightGate.countDown(); firstWords.countDown(); finish.countDown(); toolsGate.countDown() }

    /** P2.3: a failed chat turn, then "Prøv igen": the same message, once, with the history before it. */
    @Test
    fun aRetriedChatTurnSendsTheSameMessageOnce() = FakeRig(asRig = true).use { rig ->
        DesktopChatDb(":memory:", TestProtector).use { db ->
            rig.configure(db); rig.open()
            withWorkspace(rig, db) {
                send("Den første"); awaitTurnOver()
                rig.failNext.set(1)
                send("Den anden"); awaitTurnOver()
                assertTrue(offersRetry(), "${texts()}")
                type("Min kladde")
                decide("Prøv igen"); awaitTurnOver()
                val conv = db.latestConversationId()!!
                val asked = userRows(db, conv)
                assertEquals(listOf("Den første", "Den anden"), asked.map { it.content }, "one row per message")
                assertEquals(3, rig.requests.get())
                assertEquals(db.conversationRef(conv) to asked[1].clientId, rig.turnIds[1])
                assertEquals(rig.turnIds[1], rig.turnIds[2], "the retry names the same message in the same conversation")
                val expected = listOf("user" to "Den første", "assistant" to "Hej der.", "user" to "Den anden")
                assertEquals(expected, turns(rig.chatBodies[1], "messages"))
                assertEquals(expected, turns(rig.chatBodies[2], "messages"), "the retry sends what the first send did")
                assertEquals(1, texts().count { it == "Den anden" }, "one bubble: ${texts()}")
                assertEquals("Min kladde", draft())
                assertFalse(offersRetry())
                assertEquals("Hej der.", db.loadMessages(conv).last().content)
            }
        }
    }

    /** P2.3: the same for a tool turn: the question is the message, never also history. */
    @Test
    fun aRetriedToolTurnSendsTheSameMessageOnce() =
        FakeRig(asRig = true, toolsTurn = """{"status":"answered","answer":"Lampen er tændt."}""").use { rig ->
            DesktopChatDb(":memory:", TestProtector).use { db ->
                rig.configure(db); rig.open()
                withWorkspace(rig, db) {
                    send("Hvad er tændt?"); awaitTurnOver()
                    rig.failNext.set(1)
                    send("Tænd lampen"); awaitTurnOver()
                    assertTrue(offersRetry(), "${texts()}")
                    type("Min kladde")
                    decide("Prøv igen"); awaitTurnOver()
                    val conv = db.latestConversationId()!!
                    val asked = userRows(db, conv)
                    assertEquals(listOf("Hvad er tændt?", "Tænd lampen"), asked.map { it.content })
                    assertEquals(3, rig.toolsRequests.get())
                    assertEquals(db.conversationRef(conv) to asked[1].clientId, rig.turnIds[1])
                    assertEquals(rig.turnIds[1], rig.turnIds[2])
                    val before = listOf("user" to "Hvad er tændt?", "assistant" to "Lampen er tændt.")
                    assertEquals(before, turns(rig.toolsBodies[1], "history"))
                    assertEquals(before, turns(rig.toolsBodies[2], "history"), "the question is not also history")
                    assertEquals(json(rig.toolsBodies[1])["message"], json(rig.toolsBodies[2])["message"])
                    assertEquals(1, texts().count { it == "Tænd lampen" }, "${texts()}")
                    assertEquals("Min kladde", draft())
                }
            }
        }

    /** P2.3: a refused retry ends, keeps the message and leaves the draft alone. */
    @Test
    fun aRefusedRetryKeepsTheMessageAndTheDraft() = FakeRig(asRig = true).use { rig ->
        DesktopChatDb(":memory:", TestProtector).use { db ->
            rig.configure(db); rig.open()
            withWorkspace(rig, db) {
                rig.failNext.set(1)
                send("Hej Kaliv"); awaitTurnOver()
                type("Min kladde")
                val conv = db.latestConversationId()!!
                // Deleted on the rig, and the window has not heard of it yet.
                assertTrue(db.markRigDeleted(conv, (db.bindingOf(conv) as ConversationRecording.Binding.Bound).rigKey))
                decide("Prøv igen")
                awaitText("the refusal") { t -> t.any { "slettet" in it } }
                settle()
                assertEquals(1, rig.requests.get(), "nothing was sent")
                assertEquals(1, texts().count { it == "Hej Kaliv" }, "${texts()}")
                assertEquals("Min kladde", draft())
                assertFalse(offersRetry(), "read-only")
                assertEquals(setOf(KalivPresence.Rest.description), presenceShown())
                assertEquals(listOf("Hej Kaliv"), userRows(db, conv).map { it.content })
            }
        }
    }

    /** P2.1: a tool turn the rig did not record is never offered again -- also once the rig records. */
    @Test
    fun anUnrecordedToolTurnIsNotOfferedAgain() = FakeRig(asRig = true, toolsTurn = "{}").use { rig ->
        DesktopChatDb(":memory:", TestProtector).use { db ->
            rig.configure(db); rig.open()
            rig.keeps.set(false)
            withWorkspace(rig, db) {
                rig.failNext.set(1)
                send("Tænd lampen"); awaitTurnOver()
                assertEquals(listOf<Pair<String?, String?>>(null to null), rig.turnIds.toList(), "sent, unrecorded (O6)")
                assertTrue(texts().any { it.startsWith("Fejl:") }, "${texts()}")
                assertFalse(offersRetry(), "${texts()}")
            }
            rig.keeps.set(true)
            withWorkspace(rig, db) {
                assertTrue(texts().any { it == "Tænd lampen" }, "${texts()}")
                assertFalse(offersRetry(), "after a reopen: ${texts()}")
            }
            assertEquals(1, rig.toolsRequests.get())
        }
    }

    /** P2.1: a recorded tool turn is not sent again to a rig that no longer records, in the session or reopened. */
    @Test
    fun aToolRetryNeedsARigThatRecords() = FakeRig(asRig = true, toolsTurn = """{"status":"answered","answer":"Tændt."}""").use { rig ->
        DesktopChatDb(":memory:", TestProtector).use { db ->
            rig.configure(db); rig.open()
            withWorkspace(rig, db) {
                rig.failNext.set(1)
                send("Tænd lampen"); awaitTurnOver()
                rig.keeps.set(false)
                decide("Prøv igen"); awaitTurnOver()
                assertEquals(1, rig.toolsRequests.get(), "nothing was sent again")
                assertTrue(texts().any { "ikke sendt igen" in it }, "${texts()}")
            }
            withWorkspace(rig, db) {
                assertTrue(offersRetry(), "${texts()}")
                decide("Prøv igen"); awaitTurnOver()
                assertEquals(1, rig.toolsRequests.get(), "nor after a reopen")
                // The rig records again: now the same message may go.
                rig.keeps.set(true)
                decide("Prøv igen"); awaitTurnOver()
                assertEquals(2, rig.toolsRequests.get())
                assertEquals(rig.turnIds[0], rig.turnIds[1])
            }
        }
    }

    /** P2.2: why an answer stopped, or was not saved, is shown under it and never sent to the model. */
    @Test
    fun aStatusLineUnderAnAnswerIsNeverSentAsHistory() = FakeRig().use { rig ->
        DesktopChatDb(":memory:", TestProtector).use { db ->
            rig.configure(db); rig.open()
            val fail = java.util.concurrent.atomic.AtomicBoolean(false)
            failMessageWrites(db) { fail.get() && rig.requests.get() == 3 }
            withWorkspace(rig, db) {
                rig.cutNext.set(1)
                send("Den første"); awaitTurnOver()
                assertTrue(texts().any { "Hej " in it && "[afbrudt: " in it }, "${texts()}")
                send("Den anden"); awaitTurnOver()
                assertEquals(listOf("user" to "Den første", "assistant" to "Hej ", "user" to "Den anden"), turns(rig.chatBodies[1], "messages"))
            }
            // Reopened, with nothing synced: the interruption still shows, and still is not history.
            withWorkspace(rig, db) {
                assertTrue(texts().any { "Hej " in it && "[afbrudt]" in it }, "${texts()}")
                fail.set(true)
                send("Den tredje"); awaitTurnOver()
                assertTrue(texts().any { "[ikke gemt på denne pc: " in it }, "${texts()}")
                fail.set(false)
                send("Den fjerde"); awaitTurnOver()
                val sent = turns(rig.chatBodies[3], "messages")
                assertEquals(listOf("Den første", "Hej ", "Den anden", "Hej der.", "Den tredje", "Hej der.", "Den fjerde"), sent.map { it.second })
            }
        }
    }

    /** N1: a turn that ended without a word is no answer: it is not saved, and it can be retried. */
    @Test
    fun anEmptyAnswerIsNotAnAnswer() = FakeRig().use { rig ->
        DesktopChatDb(":memory:", TestProtector).use { db ->
            rig.configure(db); rig.open()
            withWorkspace(rig, db) {
                rig.emptyNext.set(1)
                send("Hej Kaliv"); awaitTurnOver()
                assertTrue(offersRetry(), "${texts()}")
                val conv = db.latestConversationId()!!
                assertEquals(listOf("user"), db.loadMessages(conv).map { it.role })
                decide("Prøv igen"); awaitTurnOver()
                assertEquals(listOf("Hej Kaliv", "Hej der."), db.loadMessages(conv).map { it.content })
            }
        }
    }

    /**
     * Rev. 3-4: the bubble's updates and the turn's end are tasks of their own, in no promised
     * order. Here the newest waiting task always runs first, so the end overtakes the answer's
     * parts. The rig's gates show which task is which: the first words alone queue one, the rest
     * of the answer (or the broken stream) queues the end last. [cut]: the stream breaks off.
     */
    private fun endBeforeTheParts(cut: Boolean, check: (UiThreadScene, DesktopChatDb) -> Unit) = FakeRig().use { rig ->
        val waiting = java.util.ArrayDeque<Runnable>()
        fun queued() = synchronized(waiting) { waiting.size }
        val newestFirst = object : kotlinx.coroutines.CoroutineDispatcher() {
            override fun dispatch(context: kotlin.coroutines.CoroutineContext, block: Runnable) {
                synchronized(waiting) { waiting.addLast(block) }
                java.awt.EventQueue.invokeLater { synchronized(waiting) { waiting.pollLast() }?.run() }
            }
        }
        DesktopChatDb(":memory:").use { db ->
            rig.configure(db)
            if (cut) rig.cutNext.set(1)
            val scene = UiThreadScene(dispatcher = newestFirst) { DesktopWorkspace(db) { null } }
            try {
                scene.settle()
                scene.send("Hej Kaliv")
                assertTrue(rig.received.await(10, TimeUnit.SECONDS))
                scene.settle()
                // The UI thread is held while the answer arrives and the turn's end queues up.
                ui {
                    fun awaitMore(than: Int, what: String) {
                        val deadline = System.nanoTime() + 10_000_000_000
                        while (System.nanoTime() < deadline && queued() <= than) Thread.sleep(5)
                        assertTrue(queued() > than, what)
                        Thread.sleep(100)
                    }
                    val before = queued()
                    rig.firstWords.countDown()
                    awaitMore(before, "the first words are waiting")
                    if (!cut) { val first = queued(); rig.finish.countDown(); awaitMore(first, "the rest and the end are waiting") }
                    assertTrue(queued() - before >= if (cut) 2 else 3, "every part and the end: ${queued() - before}")
                }
                scene.awaitTurnOver()
                check(scene, db)
            } finally {
                scene.close()
            }
        }
    }

    @Test
    fun anAnswerIsWholeWhateverOrderItsPartsAreDrawnIn() = endBeforeTheParts(cut = false) { scene, db ->
        assertTrue(scene.texts().any { it == "Hej der." }, "${scene.texts()}")
        assertEquals(listOf("Hej Kaliv", "Hej der."), db.loadMessages(db.latestConversationId()!!).map { it.content })
        assertFalse(scene.offersRetry())
    }

    @Test
    fun aBrokenAnswerKeepsWhatArrivedWhateverTheOrder() = endBeforeTheParts(cut = true) { scene, db ->
        assertTrue(scene.texts().any { "Hej " in it && "[afbrudt: " in it }, "${scene.texts()}")
        val saved = db.loadMessages(db.latestConversationId()!!)
        assertEquals(listOf("Hej Kaliv", "Hej "), saved.map { it.content })
        assertEquals(DesktopChatDb.PROVISIONAL_TEXT_ONLY, saved.last().provisional)
        assertFalse(scene.offersRetry())
    }

    /**
     * Rev. 4 (P2.3b): the rig's 410 is confirmed, but this pc cannot mark it. That ends in the
     * turn's own ending (the rig's sentence, an error bubble), not in the general failure.
     */
    @Test
    fun aDeletionThatCannotBeMarkedStillEndsTheTurn() = FakeRig(asRig = true, goneOnRead = true).use { rig ->
        DesktopChatDb(":memory:", TestProtector).use { db ->
            rig.configure(db); rig.open()
            rig.goneNext.set(1)
            failStatements(db) { it.contains("SET rig_deleted_at", ignoreCase = true) }
            withWorkspace(rig, db) {
                send("Hej Kaliv"); awaitTurnOver()
                assertTrue(texts().any { "slettet" in it }, "${texts()}")
                assertEquals(false, db.isRigDeleted(db.latestConversationId()!!))
                assertTrue(offersRetry(), "not marked, so not read-only: ${texts()}")
            }
        }
    }

    // ---- N13 on #2668: a reply this pc did not store says so ----

    /** The conversation is marked deleted while the answer streams: the whole answer is shown, and that it is not kept. */
    @Test
    fun aReplyRefusedByAReadOnlyConversationIsShownAsNotSaved() = FakeRig(asRig = true).use { rig ->
        DesktopChatDb(":memory:", TestProtector).use { db ->
            rig.configure(db); rig.preflightGate.countDown(); rig.firstWords.countDown()
            withWorkspace(rig, db) {
                send("Hej Kaliv")
                awaitText("the first words") { t -> t.any { it.startsWith("Hej ") && it != "Hej Kaliv" } }
                val conv = db.latestConversationId()!!
                assertTrue(db.markRigDeleted(conv, (db.bindingOf(conv) as ConversationRecording.Binding.Bound).rigKey))
                rig.finish.countDown(); awaitTurnOver()
                assertTrue(texts().any { it == "Hej der. [ikke gemt på denne pc: samtalen er slettet eller skrivebeskyttet på denne pc]" }, "${texts()}")
                assertEquals(listOf("user"), db.loadMessages(conv).map { it.role })
            }
        }
    }

    /** The database takes no reply (no error, no row): said beside why the answer was cut off. */
    @Test
    fun aReplyTheDatabaseDroppedIsShownAsNotSaved() = FakeRig().use { rig ->
        val path = java.nio.file.Files.createTempFile("modelrig-dropped-", ".db").toString()
        DesktopChatDb(path).use { db ->
            rig.configure(db); rig.open()
            java.sql.DriverManager.getConnection("jdbc:sqlite:$path").use { c -> c.createStatement().use {
                it.executeUpdate("CREATE TRIGGER dropped BEFORE INSERT ON message WHEN NEW.role='assistant' BEGIN SELECT RAISE(IGNORE); END")
            } }
            withWorkspace(rig, db) {
                rig.cutNext.set(1)
                send("Hej Kaliv"); awaitTurnOver()
                assertTrue(texts().any { "[afbrudt: " in it && "] [ikke gemt på denne pc: beskeden kunne ikke skrives i databasen]" in it }, "${texts()}")
                assertEquals(listOf("user"), db.loadMessages(db.latestConversationId()!!).map { it.role })
            }
        }
    }

    /**
     * N9 on #2668: the document route through the window. A failed question is retried as the same
     * message; the whole answer and its source are shown and saved; a cut one keeps what arrived.
     */
    @Test
    fun aDocumentTurnIsRetriedWholeAndKeptWhenCutOff() = FakeRig(asRig = true).use { rig ->
        DesktopChatDb(":memory:", TestProtector).use { db ->
            rig.configure(db); rig.open()
            withWorkspace(rig, db) {
                decide("Dokumenter")
                awaitText("the sources") { t -> t.any { it == "Alle kilder" } }
                decide("Alle kilder"); settle()
                rig.failNext.set(1)
                send("Hvad står der?"); awaitTurnOver()
                assertTrue(offersRetry(), "${texts()}")
                decide("Prøv igen"); awaitTurnOver()
                assertTrue(texts().any { it == "Ifølge noterne." }, "${texts()}")
                assertTrue(texts().any { "noter.pdf" in it }, "the source: ${texts()}")
                val conv = db.latestConversationId()!!
                assertEquals(listOf("Hvad står der?", "Ifølge noterne."), db.loadMessages(conv).map { it.content })
                assertEquals(db.conversationRef(conv) to db.loadMessages(conv).first().clientId, rig.turnIds[0])
                assertEquals(rig.turnIds[0], rig.turnIds[1], "the same message in the same conversation")
                assertEquals(rig.ragBodies[0], rig.ragBodies[1], "the retry asks what the first send did")
                rig.cutNext.set(1)
                send("Og mere?"); awaitTurnOver()
                assertTrue(texts().any { "Ifølge" in it && "[afbrudt: " in it }, "${texts()}")
                assertEquals("Ifølge ", db.loadMessages(conv).last().content)
                assertEquals(3, rig.ragBodies.size)
                assertEquals(0, rig.requests.get(), "nothing went to the chat route")
            }
        }
    }

    // ---- N1 on #2663: a mark that cannot be read is not a deletion ----

    private val marked = "SELECT rig_deleted_at FROM conversation"

    /** Tools and documents: nothing is sent, the text says why, and the conversation is not locked. */
    @Test
    fun aMarkThatCannotBeReadRefusesTheTurnWithoutLockingTheConversation() {
        for (documents in listOf(false, true)) {
            FakeRig(asRig = true, toolsTurn = if (documents) null else """{"status":"answered","answer":"Tændt."}""").use { rig ->
                DesktopChatDb(":memory:", TestProtector).use { db ->
                    rig.configure(db); rig.open()
                    // Readable while the message is stored, and not after it.
                    val stored = java.util.concurrent.atomic.AtomicBoolean(false)
                    val broken = java.util.concurrent.atomic.AtomicBoolean(true)
                    failStatements(db) { sql ->
                        if (sql.contains("INSERT INTO message", ignoreCase = true)) stored.set(true)
                        broken.get() && stored.get() && marked in sql
                    }
                    withWorkspace(rig, db) {
                        if (documents) {
                            decide("Dokumenter")
                            awaitText("the sources") { t -> t.any { it == "Alle kilder" } }
                            decide("Alle kilder"); settle()
                        }
                        send("Tænd lampen"); awaitTurnOver()
                        val at = "documents=$documents: ${texts()}"
                        assertTrue(texts().any { "kan ikke læses på denne pc" in it }, at)
                        assertFalse(texts().any { "slettet" in it }, at)
                        assertEquals(0, rig.toolsRequests.get() + rig.ragBodies.size + rig.requests.get(), "nothing was sent")
                        assertTrue(offersRetry(), at)
                        broken.set(false)
                        decide("Prøv igen"); awaitTurnOver()
                        assertEquals(1, rig.toolsRequests.get() + rig.ragBodies.size, "the same message, once it can be read")
                        assertFalse(offersRetry(), "${texts()}")
                    }
                }
            }
        }
    }

    /** A card: the decision is not sent, the card stays, and the conversation is not locked. */
    @Test
    fun aCardStaysWhenTheMarkCannotBeRead() =
        FakeRig(asRig = true, toolsTurn = """{"status":"confirmation_required","confirmation_id":"c1","tool":"notes.delete","summary":"Slet noten","risk":"write"}""",
            confirms = listOf(200 to """{"status":"done","answer":"Slettet."}""")).use { rig ->
            DesktopChatDb(":memory:", TestProtector).use { db ->
                rig.configure(db); rig.open()
                val broken = java.util.concurrent.atomic.AtomicBoolean(false)
                failStatements(db) { sql -> broken.get() && marked in sql }
                withWorkspace(rig, db) {
                    send("Slet noten")
                    awaitText("the card") { t -> t.any { it == "Godkend" } }; settle()
                    broken.set(true)
                    decide("Godkend")
                    awaitText("the refusal") { t -> t.any { "kan ikke læses på denne pc" in it } }
                    assertTrue(texts().any { "kan ikke læses på denne pc" in it }, "${texts()}")
                    assertFalse(texts().any { "slettet på rig" in it }, "${texts()}")
                    assertTrue(texts().any { it == "Godkend" }, "the card stays: ${texts()}")
                    assertEquals(0, rig.confirmRequests.get(), "no decision was sent")
                    // N2 on #2685: once it can be read, the same card is decided, once, and closes.
                    broken.set(false)
                    decide("Godkend")
                    awaitText("the outcome") { t -> t.any { it == "Slettet." } }; settle()
                    assertEquals(1, rig.confirmRequests.get())
                    assertFalse(texts().any { it == "Godkend" }, "the card is closed: ${texts()}")
                }
            }
        }

    /** P2.1 on #2685: an unrecorded tool turn whose last read fails was not sent, and is retried once it can be. */
    @Test
    fun aLateReadFailureKeepsTheRetryOfAnUnsentToolTurn() =
        FakeRig(asRig = true, toolsTurn = """{"status":"answered","answer":"Tændt."}""").use { rig ->
            DesktopChatDb(":memory:", TestProtector).use { db ->
                rig.configure(db); rig.open()
                rig.keeps.set(false) // the rig keeps no conversations: the turn is unrecorded
                val phase = java.util.concurrent.atomic.AtomicReference("stored")
                failStatements(db) { sql ->
                    if ("SET repeatable=0" in sql) phase.set("marked")
                    phase.get() == "marked" && marked in sql
                }
                withWorkspace(rig, db) {
                    send("Tænd lampen"); awaitTurnOver()
                    assertEquals("marked", phase.get(), "the read failed after the mark")
                    assertEquals(0, rig.toolsRequests.get(), "nothing was sent")
                    assertTrue(texts().any { "Prøv igen om lidt" in it } && offersRetry(), "${texts()}")
                    val conv = db.latestConversationId()!!
                    assertEquals(listOf(true), db.loadMessages(conv).map { it.repeatable }, "after a reopen too")
                    // A retry still needs a rig that records (P2.1 on #2668).
                    phase.set("readable")
                    decide("Prøv igen"); awaitTurnOver()
                    assertEquals(0, rig.toolsRequests.get())
                    rig.keeps.set(true)
                    decide("Prøv igen"); awaitTurnOver()
                    assertEquals(1, rig.toolsRequests.get(), "${texts()}")
                }
            }
        }
}
