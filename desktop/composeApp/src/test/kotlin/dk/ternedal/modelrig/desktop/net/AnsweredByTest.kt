package dk.ternedal.modelrig.desktop.net

import com.sun.net.httpserver.HttpServer
import dk.ternedal.modelrig.desktop.ConversationRecording
import dk.ternedal.modelrig.desktop.DesktopChatTurn
import dk.ternedal.modelrig.desktop.DesktopRagTurn
import dk.ternedal.modelrig.desktop.KalivChatTurnConfig
import dk.ternedal.modelrig.desktop.KalivTheme
import dk.ternedal.modelrig.desktop.MessageBubble
import dk.ternedal.modelrig.desktop.StreamedTurn
import dk.ternedal.modelrig.desktop.UiMessage
import dk.ternedal.modelrig.desktop.UiThreadScene
import dk.ternedal.modelrig.desktop.toolsReplySource
import androidx.compose.ui.semantics.SemanticsProperties
import kotlinx.serialization.json.Json
import java.io.File
import java.net.InetSocketAddress
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** U4-P4c: who answered, off the wire as the rig writes it (docs/PERSON_PROFILE.md) and in the bubble. */
class AnsweredByTest {
    private val freja = """{"person_id":"p-1","display_name":"Freja Ågård","person_revision":"person-r0003","personality_revision":"personality-r0001"}"""
    private val name = "Freja Ågård · person-r0003"
    private val named = mapOf("X-Kaliv-Person" to "p-1/person-r0003", "X-Kaliv-Person-Name" to "Freja%20%C3%85g%C3%A5rd")
    private val words = """{"message":{"content":"Hej "},"done":false}""" + "\n" + """{"message":{"content":"igen"},"done":true}""" + "\n"

    private class Fake(private val body: String, private val headers: Map<String, String> = emptyMap()) : AutoCloseable {
        private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            createContext("/") { exchange ->
                exchange.requestBody.readAllBytes()
                // A rig that keeps no conversations: the turn is not recorded.
                if ("/conversations" in exchange.requestURI.path) { exchange.sendResponseHeaders(404, -1); exchange.close(); return@createContext }
                headers.forEach { (k, v) -> exchange.responseHeaders.add(k, v) }
                val bytes = body.toByteArray()
                exchange.sendResponseHeaders(200, bytes.size.toLong())
                exchange.responseBody.use { it.write(bytes) }
            }
            start()
        }
        val base get() = "http://127.0.0.1:${server.address.port}"
        override fun close() = server.stop(0)
    }

    /** A chat turn as the window runs it: the rig, and the cloud when that is let in. */
    private fun chat(rig: Fake, cloud: Fake? = null): StreamedTurn.Answer {
        val turn = StreamedTurn()
        val config = KalivChatTurnConfig(
            localUrl = rig.base, localPath = "/api/v1/chat", localModel = "m", deviceToken = "", cloudKey = if (cloud == null) "" else "key", cloudModel = "c",
            localSystem = "", cloudSystem = "", preferLocal = true, autoCloudFallback = cloud != null, toolsMode = false, ragMode = false, ragSourceFilter = null,
        )
        DesktopChatTurn.run(
            config, null, "u", "Hej", listOf(ChatMessage("user", "Hej")),
            binding = { ConversationRecording.Binding.Unbound }, bind = { false }, cloudBaseUrl = cloud?.base ?: "http://127.0.0.1:1",
            onPerson = turn::answeredBy, onDelta = turn::arrive,
        )
        return turn.end()
    }

    @Test
    fun plainChatNamesThePerson() = Fake(words, named).use { rig ->
        assertEquals(StreamedTurn.Answer("Hej igen", ChatResult.Source.LOCAL, emptyList(), name), chat(rig))
    }

    /** The rig said who would answer and then did not: the cloud's words are not hers. */
    @Test
    fun theCloudThatStepsInIsNotHer() = Fake("""{"error":"modellen er væk"}""" + "\n", named).use { rig ->
        Fake(words, named).use { cloud ->
            assertEquals(StreamedTurn.Answer("Hej igen", ChatResult.Source.CLOUD, emptyList(), null), chat(rig, cloud))
        }
    }

    @Test
    fun nobodyIsGuessed() {
        for (headers in listOf(emptyMap(), mapOf("X-Kaliv-Person" to "unavailable"), mapOf("X-Kaliv-Person" to "not-local"))) {
            Fake(words, headers).use { assertNull(chat(it).person, headers.toString()) }
        }
        Fake(words, named).use { ollama ->
            val who = mutableListOf<String>()
            OllamaClient(ollama.base, "/api/chat").chatStream("m", emptyList(), answering = { it() }, onPerson = { who += it }) {}
            assertEquals(emptyList(), who, "an Ollama of its own knows no persons")
        }
    }

    /** The name is there from the first word, and not before it. */
    @Test
    fun theNameComesWithTheFirstWords() {
        val turn = StreamedTurn()
        fun shown(): String? { var who: String? = null; turn.whileOpen { who = it.person }; return who }
        turn.answeredBy(name)
        turn.cite(listOf("a.pdf"))
        assertNull(shown())
        turn.arrive(ChatResult.Source.LOCAL, " \n")
        assertNull(shown(), "nothing is said yet")
        turn.arrive(ChatResult.Source.LOCAL, "Hej")
        assertEquals(name, shown())
    }

    @Test
    fun theDocumentsNameThePerson() {
        val body = """{"phase":"searching"}""" + "\n" + """{"sources":[{"source":"a.pdf"}]}""" + "\n" +
            """{"phase":"generating","person":$freja}""" + "\n" + words
        Fake(body).use { rig ->
            val turn = StreamedTurn()
            val phases = mutableListOf<String>()
            DesktopRagTurn.run(
                RagClient(rig.base, null), "Hej", "m", null, stillWritable = { true },
                onSources = turn::cite, onPhase = { phases += it }, onPerson = turn::answeredBy,
            ) { turn.arrive(ChatResult.Source.LOCAL, it) }
            assertEquals(StreamedTurn.Answer("Hej igen", ChatResult.Source.LOCAL, listOf("a.pdf"), name), turn.end())
            assertEquals(listOf("searching", "generating"), phases)
        }
        // A person of another shape costs neither the phase nor the answer.
        assertEquals(RagStreamParser.Event.Phase("generating", null), RagStreamParser.parse("""{"phase":"generating","person":[7]}"""))
    }

    @Test
    fun toolsNameThePerson() {
        fun turn(person: String, origin: String = ""","origin":"local"""") = Json.decodeFromString<ToolTurn>("""{"status":"answer","answer":"Hej"$origin,"person":$person}""")
        assertEquals(name, turn(freja).answeredBy())
        for (other in listOf("null", "[]", "\"Freja\"", "{}", """{"display_name":null,"person_revision":7}""")) assertNull(turn(other).answeredBy(), other)
        assertNull(ToolTurn(answer = "Hej").answeredBy(), "a rig that names nobody")
        // A rig from before U4-P4a names the chosen person whoever wrote the words (P2.1 on #2829).
        for (origin in listOf(""","origin":"cloud"""", "", ""","origin":null""", ""","origin":["local"]""")) assertNull(turn(freja, origin).answeredBy(), origin)
    }

    /** Off the wire, through the client and into the bubble: an older rig, the cloud and then the rig itself. */
    @Test
    fun aToolAnswerFromTheCloudIsNotHers() {
        fun bubble(origin: String, status: String = "answer") =
            Fake("""{"result":{"status":"$status","answer":"Hej","summary":"Slet noten","origin":"$origin","person":$freja}}""" + "\n").use { rig ->
                val turn = ToolsClient(rig.base, null).toolsChatStream("Hej", "m", emptyList(), null)
                texts(UiMessage("assistant", turn.answer, toolsReplySource(), person = turn.answeredBy()))
            }
        for (status in listOf("answer", "confirmation_required")) {
            assertTrue(bubble("cloud", status).none { "Freja" in it }, status)
            assertTrue("◈ $name" in bubble("local", status), status)
        }
    }

    @Test
    fun theHeaderIsReadAsItIsWritten() {
        assertEquals("A+B 50% · r1", AnsweredBy.of("p/r1", "A+B%2050%25"))
        assertEquals("A  X: 1 · r1", AnsweredBy.of("p/r1", "A%0D%0AX:%201"), "no line of its own")
        assertEquals("valgt person · r1", AnsweredBy.of("p/r1", null), "the name is too long for a header")
        assertEquals("valgt person · r1", AnsweredBy.of("p/r1", "%ZZ"), "not a name")
        assertNull(AnsweredBy.of(null, "Freja"))
        assertEquals("A B C · r1", AnsweredBy.label("A\u2028B\u2029C", "r1"), "one line")
    }

    private fun texts(m: UiMessage): List<String> {
        val scene = UiThreadScene(700, 300) { KalivTheme(dark = true) { MessageBubble(m) } }
        try {
            scene.render()
            return scene.nodes().flatMap { it.config.getOrElse(SemanticsProperties.Text) { emptyList() } }.map { it.text }
        } finally { scene.close() }
    }

    @Test
    fun theBubbleSaysIt() {
        assertTrue("◈ $name" in texts(UiMessage("assistant", "Hej", ChatResult.Source.LOCAL, person = name)))
        assertTrue(texts(UiMessage("assistant", "Hej", ChatResult.Source.CLOUD)).none { "◈" in it })
    }

    /** The window hands it on for each of the three ways of asking. */
    @Test
    fun theWindowPassesItOn() {
        val src = File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText()
        assertEquals(2, Regex("onPerson = streamed::answeredBy").findAll(src).count(), "chat and documents")
        assertEquals(2, Regex("""person = turn\.answeredBy\(\)""").findAll(src).count(), "the answer and the card")
        assertTrue("person = said.person" in src)
    }
}
