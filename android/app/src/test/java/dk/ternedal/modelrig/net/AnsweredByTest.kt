package dk.ternedal.modelrig.net

import dk.ternedal.modelrig.logic.AnsweredBy
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** U4-P4b: who answered, read off the wire as the rig writes it (U4-P4a, docs/PERSON_PROFILE.md). */
class AnsweredByTest {
    private val rig = MockWebServer()
    private val client by lazy { ModelRigClient(rig.url("/").toString().trimEnd('/'), "token") }
    private val seen = mutableListOf<String>()

    @Before fun up() = rig.start()
    @After fun down() = rig.shutdown()

    private val freja = """{"person_id":"p-1","display_name":"Freja Ågård","person_revision":"person-r0003","personality_revision":"personality-r0001"}"""
    private val name = "Freja Ågård · person-r0003"

    private fun answer(body: String, vararg headers: Pair<String, String>) = rig.enqueue(
        MockResponse().setBody(body).apply { headers.forEach { (k, v) -> setHeader(k, v) } },
    )

    private fun chat() = runCatching {
        client.chatStream("m", listOf("user" to "Hej"), onPerson = { seen += "person: $it" }, onDelta = { seen += it })
    }
    private val words = """{"message":{"content":"Hej "},"done":false}""" + "\n" + """{"message":{"content":"igen"},"done":true}""" + "\n"
    private val named = arrayOf("X-Kaliv-Person" to "p-1/person-r0003", "X-Kaliv-Person-Name" to "Freja%20%C3%85g%C3%A5rd")

    @Test
    fun plainChatNamesOnceJustBeforeTheWords() {
        answer(words, *named)
        chat()
        assertEquals(listOf("person: $name", "Hej ", "igen"), seen)
    }

    /** The rig said who would answer, and then nobody did: the cloud may answer next. */
    @Test
    fun aRigThatFailsBeforeTheWordsNamesNobody() {
        answer("""{"error":"modellen er væk"}""" + "\n", *named)
        assertTrue(chat().isFailure)
        assertEquals(emptyList<String>(), seen)
    }

    @Test
    fun anOlderRigAndOneThatCouldNotLookNameNobody() {
        for (headers in listOf(emptyArray(), arrayOf("X-Kaliv-Person" to "unavailable"), arrayOf("X-Kaliv-Person" to "not-local"))) {
            answer(words, *headers)
            chat()
        }
        assertEquals(List(3) { listOf("Hej ", "igen") }.flatten(), seen)
    }

    @Test
    fun theHeaderIsReadAsItIsWritten() {
        assertEquals("A+B 50% · r1", AnsweredBy.of("p/r1", "A+B%2050%25"))
        assertEquals("no line of its own", "A  X: 1 · r1", AnsweredBy.of("p/r1", "A%0D%0AX:%201"))
        assertEquals("the name is too long for a header", "valgt person · r1", AnsweredBy.of("p/r1", null))
        assertEquals("not a name", "valgt person · r1", AnsweredBy.of("p/r1", "%ZZ"))
        assertNull(AnsweredBy.of(null, "Freja"))
    }

    @Test
    fun theDocumentsNameBeforeTheWords() {
        answer(
            """{"phase":"searching"}""" + "\n" + """{"sources":[{"source":"a.pdf"}]}""" + "\n" +
                """{"phase":"generating","person":$freja}""" + "\n" + words,
        )
        client.ragChatStream(
            "Hej", "m", null, onSources = {}, onDelta = { seen += it },
            onPhase = { seen += "phase: $it" }, onPerson = { seen += "person: $it" },
        )
        assertEquals(listOf("phase: searching", "phase: generating", "person: $name", "Hej ", "igen"), seen)
    }

    private fun speak(record: RecordedTurn?) = client.voiceConverseStream(
        "AAAA", record = record, onTranscript = {}, onChunk = { _, _, _, _, _ -> },
        onPerson = { seen += "person: $it" }, onDone = { reply, _, _ -> seen += reply }, onError = { _, _ -> },
    )

    @Test
    fun aSpokenAnswerNamesRecordedAndNot() {
        val lines = """{"type":"transcript","text":"Hej"}""" + "\n" + """{"type":"done","reply":"Hej igen","via_cloud":false,"person":$freja}""" + "\n"
        answer(lines)
        speak(null)
        answer(lines)
        speak(RecordedTurn("11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"))
        assertEquals(listOf("person: $name", "Hej igen", "person: $name", "Hej igen"), seen)
    }

    /** A rig from before U4-P4a names the chosen person whoever wrote the words (P2.1 on #2827). */
    @Test
    fun theCloudIsNobody() {
        fun tools(origin: String): String? {
            answer("""{"result":{"status":"answer","answer":"Hej"$origin,"person":$freja}}""" + "\n")
            return client.toolsChatStream("Hej").answeredBy
        }
        assertNull(tools(""","origin":"cloud""""))
        assertNull("it does not say", tools(""))
        assertEquals(name, tools(""","origin":"local""""))
        answer("""{"type":"transcript","text":"Hej"}""" + "\n" + """{"type":"done","reply":"Hej igen","via_cloud":true,"person":$freja}""" + "\n")
        speak(null)
        assertEquals(listOf("Hej igen"), seen)
    }

    @Test
    fun noWordsNoName() {
        answer("""{"message":{"content":" "},"done":false}""" + "\n" + words, *named)
        chat()
        assertEquals(listOf(" ", "person: $name", "Hej ", "igen"), seen)
        seen.clear()
        answer("""{"phase":"generating","person":$freja}""" + "\n" + """{"message":{"content":"\n"},"done":true}""" + "\n")
        client.ragChatStream("Hej", "m", null, onSources = {}, onDelta = { seen += it }, onPerson = { seen += "person: $it" })
        assertEquals(listOf("\n"), seen)
        seen.clear()
        answer("""{"type":"done","reply":"","via_cloud":false,"person":$freja}""" + "\n")
        speak(null)
        assertEquals(listOf(""), seen)
        seen.clear()
        answer("""{"type":"chunk","index":0,"text":" "}""" + "\n" + """{"type":"done","reply":"","via_cloud":false,"person":$freja}""" + "\n")
        speak(null)
        assertTrue(seen.toString(), seen.none { it.startsWith("person") })
    }

    @Test
    fun whatIsMissingIsNotMadeUp() {
        assertNull(AnsweredBy.of(null as JSONObject?))
        assertNull(AnsweredBy.of(JSONObject("{}")))
        assertNull(AnsweredBy.of(JSONObject("""{"display_name":null,"person_revision":null}""")))
        assertEquals("Freja", AnsweredBy.of(JSONObject("""{"display_name":" Freja "}""")))
        assertNull("only text is a name", AnsweredBy.of(JSONObject("""{"display_name":7,"person_revision":{"a":1}}""")))
        assertEquals("one line", "A B C · r1", AnsweredBy.label("A\u2028B\u2029C", "r1"))
    }
}
