package dk.ternedal.modelrig.desktop.net

import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.AnswerTurn
import dk.ternedal.modelrig.desktop.KalivPresence
import dk.ternedal.modelrig.desktop.kalivPresenceOf
import dk.ternedal.modelrig.desktop.ClientErrorCopy
import dk.ternedal.modelrig.desktop.ConversationRecording
import dk.ternedal.modelrig.desktop.DesktopChatTurn
import dk.ternedal.modelrig.desktop.KalivChatTurnConfig
import dk.ternedal.modelrig.desktop.net.LocalModelProof.Verdict
import java.net.InetSocketAddress
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ExecutionException
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlinx.serialization.json.Json

/**
 * #2545 on the desktop: "Direkte til Ollama" carries the whole conversation, and a local
 * Ollama forwards the prompt of a cloud model upstream. The turns run through the shared
 * turn the screen uses ([DesktopChatTurn]) against real servers; what each server received
 * is the evidence.
 */
class DirectOllamaLocalProofTest {
    private val reply = "{\"message\":{\"role\":\"assistant\",\"content\":\"Bornholm\"},\"done\":true}\n"
    private val history = listOf(
        ChatMessage("user", "SECRET-HISTORY"), ChatMessage("assistant", "svar"), ChatMessage("user", "ny besked"),
    )
    private val localShow = """{"details":{"format":"gguf"},"modelfile":"FROM x"}"""
    private fun tags(name: String, extra: String = "", format: String = "gguf", size: String = "5") =
        """{"models":[{"name":"$name","size":$size,"details":{"format":"$format"}$extra}]}"""

    private class Server(val answer: (path: String) -> Pair<Int, String>) : AutoCloseable {
        val seen = ConcurrentLinkedQueue<Pair<String, String>>()
        private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/") { ex ->
                val path = ex.requestURI.toString()
                seen.add(path to ex.requestBody.readAllBytes().toString(Charsets.UTF_8))
                val (status, out) = answer(path)
                val bytes = out.toByteArray()
                ex.sendResponseHeaders(status, if (bytes.isEmpty()) -1 else bytes.size.toLong())
                if (bytes.isNotEmpty()) ex.responseBody.use { it.write(bytes) } else ex.close()
            }
            start()
        }
        val base get() = "http://127.0.0.1:${server.address.port}"
        val paths get() = seen.map { it.first }
        fun saw(text: String) = seen.any { text in it.second }
        override fun close() = server.stop(0)
    }

    private fun daemon(tags: Pair<Int, String>, show: Pair<Int, String> = 200 to localShow) = Server { path ->
        when (path) {
            "/api/tags" -> tags
            "/api/show" -> show
            else -> 200 to reply
        }
    }

    private fun run(
        local: String, cloud: Server, model: String = "qwen3:14b", path: String = "/api/chat",
        preferLocal: Boolean = true, autoFallback: Boolean = true,
        answering: (() -> Unit) -> Unit = { it() },
    ) = DesktopChatTurn.run(
        KalivChatTurnConfig(
            localUrl = local, localPath = path, localModel = model, deviceToken = "",
            cloudKey = "k", cloudModel = "c", localSystem = "", cloudSystem = "",
            preferLocal = preferLocal, autoCloudFallback = autoFallback, toolsMode = false, ragMode = false, ragSourceFilter = null,
        ),
        null, "11111111-2222-4333-8444-555555555555", "ny besked", history,
        binding = { ConversationRecording.Binding.Unbound }, bind = { true }, cloudBaseUrl = cloud.base,
        answering = answering,
    ) { _, _ -> }

    private fun cloud() = Server { 200 to reply }

    @Test
    fun directModelPreflightIsNotAnswering() {
        for (allowed in listOf(true, false)) {
            val turn = AnswerTurn()
            fun presence() = kalivPresenceOf(turn.answering, "assistant", true, "")
            val proofReached = CountDownLatch(1)
            val releaseProof = CountDownLatch(1)
            val chatReached = CountDownLatch(1)
            val releaseChat = CountDownLatch(1)
            val observations = ConcurrentLinkedQueue<Pair<String, KalivPresence>>()
            val pool = Executors.newSingleThreadExecutor()
            try {
                Server { path ->
                    observations.add(path to presence())
                    when (path) {
                        "/api/tags" -> {
                            proofReached.countDown()
                            if (releaseProof.await(10, TimeUnit.SECONDS)) 200 to tags("qwen3:14b") else 503 to ""
                        }
                        "/api/show" -> 200 to (if (allowed) localShow else "{}")
                        "/api/chat" -> {
                            chatReached.countDown()
                            if (releaseChat.await(10, TimeUnit.SECONDS)) 200 to reply else 503 to ""
                        }
                        else -> 404 to ""
                    }
                }.use { ollama ->
                    cloud().use { cloud ->
                        val result = pool.submit<ChatResult.Source> {
                            run(ollama.base, cloud, answering = { turn.during(it) })
                        }
                        try {
                            assertTrue(proofReached.await(5, TimeUnit.SECONDS), "preflight did not start")
                            assertEquals(KalivPresence.Rest, presence(), "model preflight must remain at rest")
                            releaseProof.countDown()
                            if (allowed) {
                                assertTrue(chatReached.await(5, TimeUnit.SECONDS), "answer request did not start")
                                assertEquals(KalivPresence.Thinking, presence(), "an actual answer request is active")
                                releaseChat.countDown()
                                assertEquals(ChatResult.Source.LOCAL, result.get(5, TimeUnit.SECONDS))
                                assertEquals(listOf("/api/tags" to KalivPresence.Rest, "/api/show" to KalivPresence.Rest,
                                    "/api/chat" to KalivPresence.Thinking), observations.toList())
                            } else {
                                val failure = assertFailsWith<ExecutionException> { result.get(5, TimeUnit.SECONDS) }
                                assertTrue(failure.cause is ModelNotLocalException)
                                assertEquals(listOf("/api/tags" to KalivPresence.Rest, "/api/show" to KalivPresence.Rest), observations.toList())
                            }
                            assertEquals(KalivPresence.Rest, presence(), "the lifecycle always ends")
                            assertEquals(0, cloud.seen.size)
                        } finally {
                            releaseProof.countDown()
                            releaseChat.countDown()
                        }
                    }
                }
            } finally {
                pool.shutdownNow()
            }
        }
    }

    @Test
    fun aModelProvenLocalGetsTheWholeConversation() = daemon(200 to tags("qwen3:14b")).use { ollama ->
        cloud().use { cloud ->
            assertEquals(ChatResult.Source.LOCAL, run(ollama.base, cloud))
            assertEquals(listOf("/api/tags", "/api/show", "/api/chat"), ollama.paths)
            assertTrue("SECRET-HISTORY" in ollama.seen.last().second)
            assertFalse(ollama.seen.take(2).any { "SECRET" in it.second || "ny besked" in it.second }, "the proof carries only the name")
            assertEquals(0, cloud.seen.size)
        }
    }

    // The daemon says the model is fine in every way but its name: the name decides alone.
    @Test
    fun aCloudTaggedModelGetsNothingAndIsNotAnsweredByTheCloudEither() {
        for (model in listOf("gpt-oss:120b-cloud", "kimi:cloud", "Kimi-K2:Thinking-CLOUD", "deepseek-cloud")) {
            daemon(200 to tags(LocalModelProof.canonicalName(model))).use { ollama ->
                cloud().use { cloud ->
                    val e = assertFailsWith<ModelNotLocalException>(model) { run(ollama.base, cloud, model) }
                    assertEquals(Verdict.CLOUD_TAGGED, e.verdict)
                    assertEquals(0, ollama.seen.size, model)
                    assertEquals(0, cloud.seen.size, model)
                }
            }
        }
    }

    // A cloud model whose name does not say so.
    @Test
    fun aModelTheDaemonForwardsOrCannotVouchForGetsNothing() {
        val good = 200 to tags("qwen3:14b")
        val cases = listOf(
            Triple("remote in the inventory", 200 to tags("qwen3:14b", ""","remote_host":"https://ollama.com""""), 200 to localShow) to Verdict.NOT_LOCAL,
            Triple("no format", 200 to tags("qwen3:14b", format = ""), 200 to localShow) to Verdict.NOT_LOCAL,
            Triple("no size", 200 to tags("qwen3:14b", size = "0"), 200 to localShow) to Verdict.NOT_LOCAL,
            Triple("size as text", 200 to tags("qwen3:14b", size = "\"5\""), 200 to localShow) to Verdict.NOT_LOCAL,
            Triple("size as a fraction", 200 to tags("qwen3:14b", size = "5.0"), 200 to localShow) to Verdict.NOT_LOCAL,
            Triple("size with an exponent", 200 to tags("qwen3:14b", size = "5e0"), 200 to localShow) to Verdict.NOT_LOCAL,
            Triple("a remote field given twice", 200 to tags("qwen3:14b", ""","remote_host":"x","remote_host":"""""), 200 to localShow) to Verdict.UNVERIFIED,
            Triple("the same key escaped", good, 200 to """{"details":{"format":"gguf"},"modelfile":"FROM x","remote_model":"y","remote\u005fmodel":""}""") to Verdict.UNVERIFIED,
            Triple("two documents", good, 200 to "$localShow $localShow") to Verdict.UNVERIFIED,
            Triple("remote in show", good, 200 to """{"details":{"format":"gguf"},"modelfile":"FROM x","remote_model":"gpt-oss:120b"}""") to Verdict.NOT_LOCAL,
            Triple("no modelfile", good, 200 to """{"details":{"format":"gguf"}}""") to Verdict.NOT_LOCAL,
            Triple("show without details", good, 200 to "{}") to Verdict.UNVERIFIED,
            Triple("show is not json", good, 200 to "<html>") to Verdict.UNVERIFIED,
            Triple("tags is not json", 200 to "<html>", 200 to localShow) to Verdict.UNVERIFIED,
            Triple("tags without models", 200 to "{}", 200 to localShow) to Verdict.UNVERIFIED,
            // Whitespace after a whole document: cut at the bound it still parses, so only the bound refuses it.
            Triple("tags past the bound", 200 to tags("qwen3:14b") + " ".repeat(4 shl 20), 200 to localShow) to Verdict.UNVERIFIED,
        )
        for ((case, verdict) in cases) {
            val (name, tags, show) = case
            daemon(tags, show).use { ollama ->
                cloud().use { cloud ->
                    val e = assertFailsWith<ModelNotLocalException>(name) { run(ollama.base, cloud) }
                    assertEquals(verdict, e.verdict, name)
                    assertFalse("/api/chat" in ollama.paths, name)
                    assertFalse(ollama.saw("SECRET") || ollama.saw("ny besked"), name)
                    assertEquals(0, cloud.seen.size, "$name: a refusal is not a source that is down")
                }
            }
        }
    }

    // Empty remote fields are what a local model may carry.
    @Test
    fun emptyRemoteFieldsAreNotARemoteModel() {
        val empty = ""","remote_host":"","remote_model":null,"remote_a":false,"remote_b":0,"remote_c":[],"remote_d":{}"""
        daemon(200 to tags("qwen3:14b", empty)).use { ollama ->
            cloud().use { cloud -> assertEquals(ChatResult.Source.LOCAL, run(ollama.base, cloud)) }
        }
    }

    // A source that is down stays one: the opt-in fallback answers with the current message only.
    @Test
    fun aDaemonThatIsDownOrLacksTheModelStillFallsBackWhenAskedTo() {
        val cases = listOf(500 to "", 200 to tags("another:1b"))
        for (tags in cases) daemon(tags).use { ollama ->
            cloud().use { cloud ->
                assertEquals(ChatResult.Source.CLOUD, run(ollama.base, cloud))
                assertFalse("/api/chat" in ollama.paths)
                assertTrue(cloud.saw("ny besked"))
                assertFalse(cloud.saw("SECRET-HISTORY"))
            }
        }
        cloud().use { cloud ->
            assertEquals(ChatResult.Source.CLOUD, run("http://127.0.0.1:1", cloud))
            assertFalse(cloud.saw("SECRET-HISTORY"))
        }
        daemon(200 to tags("another:1b")).use { ollama ->
            cloud().use { cloud ->
                val e = assertFailsWith<OllamaException> { run(ollama.base, cloud, autoFallback = false) }
                assertEquals("all chat sources failed: chat failed (404)", e.message)
                assertEquals(0, cloud.seen.size)
            }
        }
    }

    // Cloud first, the cloud fails: the local source is still held to the proof.
    @Test
    fun cloudFirstDoesNotSkipTheProof() = daemon(200 to tags("qwen3:14b", ""","remote_host":"x"""")).use { ollama ->
        Server { 502 to "" }.use { cloud ->
            assertFailsWith<ModelNotLocalException> { run(ollama.base, cloud, preferLocal = false) }
            assertFalse("/api/chat" in ollama.paths)
            assertFalse(cloud.saw("SECRET-HISTORY"))
        }
    }

    // Headers at once, then silence: the bound on time covers the body, and nothing is sent.
    @Test
    fun aDaemonThatStallsInTheBodyIsGivenUpOn() {
        val release = java.util.concurrent.CountDownLatch(1)
        val chats = java.util.concurrent.atomic.AtomicInteger()
        val pool = java.util.concurrent.Executors.newCachedThreadPool()
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            executor = pool
            createContext("/api/tags") { ex ->
                ex.sendResponseHeaders(200, 0)
                runCatching { ex.responseBody.use { it.write("{".toByteArray()); it.flush(); release.await() } }
            }
            createContext("/api/chat") { ex -> chats.incrementAndGet(); ex.sendResponseHeaders(200, -1); ex.close() }
            start()
        }
        try {
            val client = OllamaClient("http://127.0.0.1:${server.address.port}", proveLocalModel = true,
                proofTimeout = java.time.Duration.ofMillis(400))
            val started = System.nanoTime()
            val e = assertFailsWith<OllamaException> { client.chatStream("qwen3:14b", history) {} }
            assertEquals("chat unavailable", e.message, "a source that is down, not a verdict on the model")
            assertTrue(System.nanoTime() - started < 8_000_000_000)
            assertEquals(0, chats.get())
        } finally {
            release.countDown()
            server.stop(0)
            pool.shutdownNow()
        }
    }

    @Test
    fun theMetadataIsReadStrictly() {
        fun read(text: String) = LocalModelProof.parse(text.toByteArray())
        for (twice in listOf("""{"a":1,"a":1}""", """[{"b":{"a":1,"c":[],"a":2}}]""", """{"a":1,"\u0061":2}""", """{"a" : 1 , "a" : 2}""")) {
            assertEquals(null, read(twice), twice)
        }
        for (fine in listOf("""{"a":{"a":1},"b":[{"a":1},{"a":1}]}""", """{"a":"a","b":"a"}""", """{"x":"{\"a\":1,\"a\":2}"}""", """{"\\":1,"b":"\\"}""", "[]", """{"a":[null,true,false,-1.5e+3,0]}""")) {
            assertTrue(read(fine) != null, fine)
        }
        for (broken in listOf("", "{", """{"a":1} {"a":1}""", "<html>", """{"remote_host":False}""", """{"a":[{"b":gguf}]}""")) assertEquals(null, read(broken), broken)
        assertEquals(null, LocalModelProof.parse(byteArrayOf('"'.code.toByte(), 0xC3.toByte(), '"'.code.toByte())), "not UTF-8")
    }

    // Every message the desktop sends to a model goes through the router, and the router's
    // clients are built in one place: a new way round the proof has to change this test.
    @Test
    fun theSharedTurnIsTheOnlyPlaceAChatClientIsBuilt() {
        val main = java.io.File("src/main/kotlin")
        val lines = main.walkTopDown().filter { it.extension == "kt" }.flatMap { f ->
            f.readLines().filterNot { it.trimStart().startsWith("*") || it.trimStart().startsWith("//") }.map { f.name to it }
        }.toList()
        assertEquals(listOf("ConversationAuthority.kt"),
            lines.filter { (_, l) -> Regex("""(?<!class )\bChatRouter\(""").containsMatchIn(l) }.map { it.first })
        // The other clients list, pull and delete models; none is handed a conversation.
        val built = lines.filter { (_, l) -> Regex("""(?<!class )\bOllamaClient\(""").containsMatchIn(l) }
        assertEquals(mapOf("App.kt" to 4, "ConversationAuthority.kt" to 2), built.groupingBy { it.first }.eachCount())
        val app = lines.filter { it.first == "App.kt" }.joinToString("\n") { it.second }
        assertFalse(Regex("""\bclient\.chat(Stream)?\(""").containsMatchIn(app))
    }

    // The answer is asked for before every message, never remembered.
    @Test
    fun theProofIsTakenForEveryMessage() {
        var remote = false
        Server { path ->
            when (path) {
                "/api/tags" -> 200 to tags("qwen3:14b", if (remote) ""","remote_host":"x"""" else "")
                "/api/show" -> 200 to localShow
                else -> 200 to """{"message":{"role":"assistant","content":"x"},"done":true}"""
            }
        }.use { ollama ->
            val client = OllamaClient(ollama.base, proveLocalModel = true)
            client.chat("qwen3:14b", history)
            client.chatStream("qwen3:14b", history) {}
            remote = true
            assertFailsWith<ModelNotLocalException> { client.chat("qwen3:14b", history) }
            assertFailsWith<ModelNotLocalException> { client.chatStream("qwen3:14b", history) {} }
            assertEquals(2, ollama.paths.count { it == "/api/chat" })
        }
    }

    @Test
    fun aCustomPathIsProvenBesideItselfOrNotAtAll() {
        Server { path ->
            when (path) {
                "/ollama/api/tags" -> 200 to tags("qwen3:14b")
                "/ollama/api/show" -> 200 to localShow
                "/ollama/api/chat", "/other" -> 200 to reply
                else -> 404 to ""
            }
        }.use { ollama ->
            cloud().use { cloud ->
                assertEquals(ChatResult.Source.LOCAL, run(ollama.base, cloud, path = "/ollama/api/chat"))
                val before = ollama.seen.size
                val e = assertFailsWith<ModelNotLocalException> { run(ollama.base, cloud, path = "/other") }
                assertEquals(Verdict.UNVERIFIED, e.verdict)
                assertEquals(before, ollama.seen.size)
            }
        }
    }

    // The rig has its own guard; the desktop asks it nothing extra.
    @Test
    fun theRigIsLeftToItsOwnGuard() {
        assertFalse(DesktopChatTurn.mustProveLocalModel("/api/v1/chat"))
        assertFalse(DesktopChatTurn.mustProveLocalModel("/kaliv/api/v1/chat"))
        for (path in listOf("/api/chat", "/api/chat/", "/ollama/api/chat", "/other", "")) assertTrue(DesktopChatTurn.mustProveLocalModel(path), path)
        assertTrue(DesktopChatTurn.mustProveLocalModel("/api/v1/chat/../../chat"))
    }

    @Test
    fun anUntaggedNameIsTheLatestOfIt() {
        val show = Json.parseToJsonElement(localShow)
        val listed = Json.parseToJsonElement(tags("qwen3:latest"))
        assertEquals(Verdict.LOCAL, LocalModelProof.assess("qwen3", listed, show))
        assertEquals(Verdict.NOT_INSTALLED, LocalModelProof.assess("qwen3:14b", listed, show))
        assertEquals("host:5000/qwen3:latest", LocalModelProof.canonicalName("host:5000/qwen3"))
        assertEquals(Verdict.UNVERIFIED, LocalModelProof.assess("qwen3", listed, null))
        assertEquals(Verdict.UNVERIFIED, LocalModelProof.assess(" ", listed, show))
    }

    @Test
    fun theScreenSaysNothingWasSentAndNamesNoModel() {
        for (verdict in Verdict.entries - Verdict.LOCAL) {
            val text = ModelNotLocalException(verdict).message.orEmpty()
            assertEquals(text, ClientErrorCopy.safeOrNull(text), "shown verbatim")
            assertTrue(text.startsWith("Beskeden blev ikke sendt"))
        }
        assertTrue("Ollama Cloud" in ModelNotLocalException(Verdict.CLOUD_TAGGED).message.orEmpty())
        assertFalse("Ollama Cloud" in ModelNotLocalException(Verdict.NOT_LOCAL).message.orEmpty())
    }
}
