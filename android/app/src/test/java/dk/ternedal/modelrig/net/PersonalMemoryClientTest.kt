package dk.ternedal.modelrig.net

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** U2-M1c-3: the phone's client for the rig's memory routes, against a real HTTP server. */
@RunWith(RobolectricTestRunner::class) // Android's own JSONObject, not the desktop library's
@Config(sdk = [36])
class PersonalMemoryClientTest {
    private lateinit var server: MockWebServer

    @Before fun setUp() { server = MockWebServer().apply { start() } }
    @After fun tearDown() = server.shutdown()

    // As backend/internal/httpapi/personal_memory_api_test.go pins it.
    private val row = """{"id":"memory-7f3a","version":"1766600000.1234567","subject":"user","predicate":"statement","value":"Solsikke","kind":"note","review_status":"confirmed","source_type":"user_explicit","created_at":1766600000.1234567,"updated_at":1766600000.1234567,"expires_at":null,"can_correct":true,"can_forget":true}"""
    private val item = RememberedItem(
        "memory-7f3a", "1766600000.1234567", "user", "statement", "Solsikke", "confirmed", "user_explicit",
        1766600000.1234567, 1766600000.1234567, null, canCorrect = true, canForget = true,
    )

    /** The rig's answer to correcting [item] to "x". */
    private val corrected = row.replace("memory-7f3a", "memory-8b4c").replace("Solsikke", "x")

    private fun client() = PersonalMemoryClient(server.url("/").toString(), "token")
    private fun says(code: Int, body: String = "") = server.enqueue(MockResponse().setResponseCode(code).setBody(body))
    private fun no(problem: MemoryProblem) = MemoryAnswer.No(problem)

    @Test
    fun seesCorrectsAndForgets() {
        says(200, """{"memories":[$row],"next_cursor":"5.0:x"}""")
        assertEquals(MemoryAnswer.Ok(MemoryPage(listOf(item), "5.0:x")), client().page("9.0:y"))
        says(200, """{"memory":${corrected.replace("\"expires_at\":null", "\"expires_at\":2.5").replace("\"x\"", "\"Kornblomst æ\\\"\"")}}""")
        assertEquals(MemoryAnswer.Ok(item.copy(id = "memory-8b4c", value = "Kornblomst æ\"", expiresAt = 2.5)), client().correct(item, "Kornblomst æ\"\n"))
        says(200, """{"memory":null}""")
        assertEquals(MemoryAnswer.Ok(Unit), client().forget(item))
        val sent = List(3) { server.takeRequest() }
        assertEquals(listOf("list", "correct", "forget").map { "POST /api/v1/memories/$it HTTP/1.1" }, sent.map { it.requestLine })
        assertEquals(List(3) { "Bearer token" }, sent.map { it.getHeader("Authorization") })
        val bodies = sent.map { org.json.JSONObject(it.body.readUtf8()) }
        assertEquals("9.0:y", bodies[0].getString("cursor"))
        assertEquals(setOf("id", "version", "value"), bodies[1].keys().asSequence().toSet())
        assertEquals("Kornblomst æ\"\n", bodies[1].getString("value"))
        // The version goes back exactly as it came: a rounded one would never match.
        assertEquals(listOf("1766600000.1234567"), bodies.drop(1).map { it.getString("version") }.distinct())
        assertEquals(setOf("id", "version"), bodies[2].keys().asSequence().toSet())
    }

    @Test
    fun theRigsReasonsAreToldApart() {
        fun reason(r: String) = """{"error":"x","reason":"$r"}"""
        val both = listOf(
            Triple(404, "404 page not found\n", MemoryProblem.OFF),
            Triple(401, """{"error":"invalid token"}""" + "\n", MemoryProblem.UNPAIRED),
            Triple(401, """{"error":"missing bearer token"}""", MemoryProblem.UNPAIRED),
            Triple(403, reason("personal_memory_grant_required"), MemoryProblem.NO_GRANT),
            Triple(503, reason("memory_unavailable"), MemoryProblem.UNAVAILABLE),
            Triple(400, reason("invalid_request"), MemoryProblem.UNAVAILABLE),
        )
        for ((code, body, problem) in both) {
            repeat(3) { says(code, body) }
            assertEquals("$code $body", List(3) { no(problem) }, listOf(client().page(""), client().correct(item, "x"), client().forget(item)))
        }
        val changes = listOf(
            Triple(404, reason("memory_gone"), MemoryProblem.GONE),
            Triple(409, reason("memory_changed"), MemoryProblem.CHANGED),
            Triple(422, reason("memory_not_changeable"), MemoryProblem.NOT_CHANGEABLE),
            Triple(503, reason("memory_change_unknown"), MemoryProblem.UNKNOWN),
            Triple(403, reason("memory_changed_access_ended"), MemoryProblem.DONE_ACCESS_ENDED),
            // Not one of the rig's answers to a change: nobody has said that nothing happened.
            Triple(400, "", MemoryProblem.UNKNOWN), Triple(400, "<html>", MemoryProblem.UNKNOWN), Triple(400, reason("else"), MemoryProblem.UNKNOWN),
            Triple(401, "", MemoryProblem.UNKNOWN), Triple(401, "<html>", MemoryProblem.UNKNOWN), Triple(401, """{"error":"login required"}""", MemoryProblem.UNKNOWN),
            Triple(401, """{"error":"invalid token","by":"proxy"}""", MemoryProblem.UNKNOWN), Triple(401, """{"error":null}""", MemoryProblem.UNKNOWN),
            Triple(404, "", MemoryProblem.UNKNOWN), Triple(404, "<html>not found", MemoryProblem.UNKNOWN), Triple(404, reason("else"), MemoryProblem.UNKNOWN),
            Triple(409, """{"reason":"memory_changed"}""", MemoryProblem.UNKNOWN), Triple(409, """{"error":5,"reason":"memory_changed"}""", MemoryProblem.UNKNOWN),
            Triple(503, "", MemoryProblem.UNKNOWN), Triple(403, "", MemoryProblem.UNKNOWN),
            Triple(500, reason("memory_gone"), MemoryProblem.UNKNOWN), Triple(307, "", MemoryProblem.UNKNOWN),
        )
        for ((code, body, problem) in changes) {
            repeat(2) { says(code, body) }
            assertEquals("$code $body", List(2) { no(problem) }, listOf(client().correct(item, "x"), client().forget(item)))
        }
    }

    @Test
    fun anAnswerThatIsNotWholeIsNotShown() {
        val fields = listOf(
            "id", "version", "subject", "predicate", "value", "kind", "review_status", "source_type",
            "created_at", "updated_at", "expires_at", "can_correct", "can_forget",
        )
        assertEquals("every field of the rig's", fields.toSet(), org.json.JSONObject(row).keys().asSequence().toSet())
        fun with(whole: String, key: String, value: Any?) = org.json.JSONObject(whole).apply { if (value == null) remove(key) else put(key, value) }.toString()
        for (key in fields) {
            val wrong = listOfNotNull(null, org.json.JSONObject(), if (key == "expires_at") "2.5" else org.json.JSONObject.NULL) +
                (if (key.endsWith("_at")) listOf("1.5", true) else if (key.startsWith("can_")) listOf("true", 1) else listOf("", 5))
            for (value in wrong + listOf<Any?>(null)) {
                says(200, """{"memories":[$row,${with(corrected, key, value)}],"next_cursor":""}""")
                says(200, """{"memory":${with(corrected, key, value)}}""")
                assertEquals("$key $value", no(MemoryProblem.UNAVAILABLE), client().page(""))
                assertEquals("$key $value", no(MemoryProblem.UNKNOWN), client().correct(item, "x"))
            }
        }
        // The same memory twice, and a next page after nothing.
        for (bad in listOf("""{"memories":[$row,$row],"next_cursor":""}""", """{"memories":[],"next_cursor":"5.0:x"}""")) {
            says(200, bad)
            assertEquals(bad, no(MemoryProblem.UNAVAILABLE), client().page(""))
        }
        // Not a correction of this memory to this text.
        for (bad in listOf(row, row.replace("Solsikke", "x"), corrected.replace("\"x\"", "\"y\""))) {
            says(200, """{"memory":$bad}""")
            assertEquals(bad, no(MemoryProblem.UNKNOWN), client().correct(item, "x"))
        }
        // A newer rig may say more.
        says(200, """{"memories":[${with(row, "new", "x")}],"next_cursor":"","new":1}""")
        assertEquals(MemoryAnswer.Ok(MemoryPage(listOf(item), "")), client().page(""))
        for (bad in listOf("", "[]", "{}", """{"memories":[]}""", """{"memories":null,"next_cursor":""}""")) {
            says(200, bad)
            assertEquals(bad, no(MemoryProblem.UNAVAILABLE), client().page(""))
        }
        for (bad in listOf("", "{}", """{"memory":$row}""")) {
            says(200, bad)
            assertEquals(bad, no(MemoryProblem.UNKNOWN), client().forget(item))
        }
    }

    @Test
    fun aLostAnswerToAChangeIsUnknownAndIsNotAskedAgain() {
        repeat(3) { server.enqueue(MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST)) }
        assertEquals(no(MemoryProblem.UNKNOWN), client().forget(item))
        assertEquals(no(MemoryProblem.UNKNOWN), client().correct(item, "x"))
        assertEquals(no(MemoryProblem.UNREACHABLE), client().page(""))
        assertEquals("each sent once", 3, server.requestCount)
    }

    // Each part comes in time, but there is no end to it: a change is then unclear, not undone.
    @Test
    fun anAnswerThatKeepsComingIsNotWaitedForForever() {
        repeat(3) { server.enqueue(MockResponse().setBody("{" + " ".repeat(4000)).throttleBody(10, 50, java.util.concurrent.TimeUnit.MILLISECONDS)) }
        val hurried = PersonalMemoryClient(server.url("/").toString(), "token", mostMs = 500)
        val from = System.nanoTime()
        assertEquals(no(MemoryProblem.UNKNOWN), hurried.correct(item, "x"))
        assertEquals(no(MemoryProblem.UNKNOWN), hurried.forget(item))
        assertEquals(no(MemoryProblem.UNREACHABLE), hurried.page(""))
        assertTrue("three times half a second, not 20", (System.nanoTime() - from) / 1e9 < 10)
        assertEquals("each sent once", 3, server.requestCount)
    }

    @Test
    fun aRigThatIsAwayGotNothing() {
        val gone = client()
        server.shutdown()
        assertEquals(List(3) { no(MemoryProblem.UNREACHABLE) }, listOf(gone.page(""), gone.correct(item, "x"), gone.forget(item)))
        assertEquals(no(MemoryProblem.UNREACHABLE), PersonalMemoryClient("not an address", "t").forget(item))
        assertEquals(no(MemoryProblem.UNREACHABLE), PersonalMemoryClient("http://127.0.0.1:1", "bad\ntoken").page(""))
    }

    // The device's token and the text would otherwise go wherever the answer points.
    @Test
    fun aRedirectIsNotFollowed() {
        for (code in listOf(302, 307, 308)) {
            server.enqueue(MockResponse().setResponseCode(code).setHeader("Location", server.url("/elsewhere")))
            assertEquals(no(MemoryProblem.UNKNOWN), client().correct(item, "x"))
        }
        assertEquals(3, server.requestCount)
    }

    /** Bodies that begin with, or nearly are, [whole]; `JSONObject(String)` takes most of them. */
    private fun spoiled(whole: String) = listOf(
        "$whole x", "$whole$whole", "$whole}", "$whole,", "$whole<html>", "$whole null",
        whole.dropLast(1), whole.replaceFirst("\"", "'").replaceFirst("\"", "'"), whole.replaceFirst(":", "="),
        whole.dropLast(1) + ",}", "/* x */$whole", "$whole // x", ")]}'\n$whole", "[$whole]", "\"x\"",
        "{" + whole.drop(1).dropLast(1) + "," + whole.drop(1), // everything twice
        // What Android's strict JsonReader takes all the same.
        whole.replaceFirst("null", "NULL").replaceFirst("\"error\"", "\"\\error\""), whole.dropLast(1) + ""","x":True}""",
        whole.dropLast(1) + ""","x":"\q"}""", whole.dropLast(1) + ""","x":"\'"}""", whole.dropLast(1) + ",\"x\":\"\n\"}",
        whole.dropLast(1) + ""","x":"\u12G4"}""", whole.dropLast(1) + ""","x":01}""", whole.dropLast(1) + ""","x":1.}""",
        whole.dropLast(1) + ""","x":+1}""", whole.dropLast(1) + ""","x":NaN}""", whole.dropLast(1) + ""","x":nullx}""",
        whole.dropLast(1) + ""","x":[1e999]}""", whole.dropLast(1) + ""","x":nULL}""", "\uFEFF$whole", "$whole\u00a0", "$whole\u0000",
    )

    @Test
    fun anAnswerIsReadToItsEnd() {
        val page = """{"memories":[$row],"next_cursor":""}"""
        val spaces = " \n"
        says(200, spaces + page + spaces)
        assertEquals(MemoryAnswer.Ok(MemoryPage(listOf(item), "")), client().page(""))
        for (bad in spoiled(page)) {
            says(200, bad)
            assertEquals(bad, no(MemoryProblem.UNAVAILABLE), client().page(""))
        }
        says(200, """{"memories":[],"next_cursor":"","x":""" + "[".repeat(100_000) + "]".repeat(100_000) + "}")
        assertEquals("too deep", no(MemoryProblem.UNAVAILABLE), client().page(""))
        for (bad in spoiled("""{"memory":$corrected}""")) {
            says(200, bad)
            assertEquals(bad, no(MemoryProblem.UNKNOWN), client().correct(item, "x"))
        }
        for (bad in spoiled("""{"memory":null}""")) {
            says(200, bad)
            assertEquals(bad, no(MemoryProblem.UNKNOWN), client().forget(item))
        }
    }

    @Test
    fun aRefusalIsReadToItsEnd() {
        fun reason(r: String) = """{"error":"x","reason":"$r"}"""
        val refusals = listOf(
            401 to """{"error":"invalid token"}""", 401 to """{"error":"missing bearer token"}""",
            400 to reason("invalid_request"), 403 to reason("personal_memory_grant_required"), 403 to reason("memory_changed_access_ended"),
            404 to reason("memory_gone"), 409 to reason("memory_changed"), 422 to reason("memory_not_changeable"), 503 to reason("memory_unavailable"),
        )
        for ((code, whole) in refusals) for (bad in spoiled(whole)) {
            repeat(3) { says(code, bad) }
            assertEquals(
                "$code $bad", listOf(no(MemoryProblem.UNAVAILABLE), no(MemoryProblem.UNKNOWN), no(MemoryProblem.UNKNOWN)),
                listOf(client().page(""), client().correct(item, "x"), client().forget(item)),
            )
        }
    }

    // The first part of a long body can be a whole answer by itself.
    @Test
    fun aBodyThatIsTooLongIsNotJudgedByItsBeginning() {
        val unpaired = """{"error":"invalid token"}"""
        val limit = PersonalMemoryClient.MOST_REFUSAL.toInt()
        says(401, unpaired.padEnd(limit))
        assertEquals("as long as may be", no(MemoryProblem.UNPAIRED), client().forget(item))
        for (body in listOf(unpaired.padEnd(limit) + " ", unpaired.padEnd(limit) + "<html>", unpaired.padEnd(limit * 20) + "x")) {
            repeat(2) { says(401, body) }
            assertEquals(listOf(no(MemoryProblem.UNKNOWN), no(MemoryProblem.UNAVAILABLE)), listOf(client().forget(item), client().page("")))
        }
        repeat(2) { says(404, "404 page not found".padEnd(limit) + "x") }
        assertEquals(listOf(no(MemoryProblem.UNKNOWN), no(MemoryProblem.UNAVAILABLE)), listOf(client().forget(item), client().page("")))
        says(200, """{"memory":null}""".padEnd(PersonalMemoryClient.MOST.toInt() + 1))
        assertEquals(no(MemoryProblem.UNKNOWN), client().forget(item))
    }

    @Test
    fun aBodyThatIsCutOffOrNotTextIsNotAnAnswer() {
        val cut = MockResponse().setResponseCode(401).setBody("""{"error":"invalid token"}   """)
            .setHeader("Content-Length", 500).setSocketPolicy(SocketPolicy.DISCONNECT_AT_END)
        server.enqueue(cut)
        assertEquals(no(MemoryProblem.UNKNOWN), client().forget(item))
        val broken = okio.Buffer().writeUtf8("""{"memories":[],"next_cursor":"""").writeByte(0xff).writeUtf8("\"}")
        server.enqueue(MockResponse().setBody(broken))
        assertEquals(no(MemoryProblem.UNAVAILABLE), client().page(""))
    }

    // Everything the rig may write, as Go writes it, is still read.
    @Test
    fun whatTheRigWritesIsRead() {
        val value = "æøå 😀 <b> & \" \\ / \n\r\t\b\u000c\u0001\u2028"
        val written = """æøå 😀 \u003cb\u003e \u0026 \" \\ / \n\r\t\b\f\u0001\u2028"""
        says(200, """{"memories":[${row.replace("Solsikke", written).replace(""""created_at":1766600000.1234567""", """"created_at":1.7e+9""").replace(""""updated_at":1766600000.1234567""", """"updated_at":-0""")}],"next_cursor":""}""")
        assertEquals(MemoryAnswer.Ok(MemoryPage(listOf(item.copy(value = value, createdAt = 1.7e9, updatedAt = -0.0)), "")), client().page(""))
    }

    // The largest page the rig can have: 50 memories as long as its store takes, each sign written as six.
    @Test
    fun theLargestPageIsRead() {
        val rows = (1..50).map { row.replace("memory-7f3a", "m$it").replace("Solsikke", "\\u003c".repeat(20_000)) }
        val page = """{"memories":[${rows.joinToString(",")}],"next_cursor":"5.0:m50"}"""
        assertTrue("near the limit", page.length > 6_000_000 && page.length < PersonalMemoryClient.MOST)
        for (body in listOf(page, page.padEnd(PersonalMemoryClient.MOST.toInt()))) {
            says(200, body)
            val read = (client().page("") as MemoryAnswer.Ok).value
            assertEquals((1..50).map { "m$it" }, read.items.map { it.id })
            assertEquals(setOf("<".repeat(20_000)), read.items.map { it.value }.toSet())
            assertEquals("5.0:m50", read.nextCursor)
        }
    }

    // Every status with every reason, for reading and for changing: one place each, and nowhere else.
    @Test
    fun aRefusalCountsOnlyWhereTheRigCanGiveIt() {
        val always = mapOf(
            (400 to "invalid_request") to MemoryProblem.UNAVAILABLE,
            (403 to "personal_memory_grant_required") to MemoryProblem.NO_GRANT,
            (503 to "memory_unavailable") to MemoryProblem.UNAVAILABLE,
        )
        val changing = mapOf(
            (403 to "memory_changed_access_ended") to MemoryProblem.DONE_ACCESS_ENDED,
            (404 to "memory_gone") to MemoryProblem.GONE,
            (409 to "memory_changed") to MemoryProblem.CHANGED,
            (422 to "memory_not_changeable") to MemoryProblem.NOT_CHANGEABLE,
            (503 to "memory_change_unknown") to MemoryProblem.UNKNOWN,
        )
        val known = (always + changing).keys
        for (code in known.map { it.first }.toSet() + listOf(201, 401, 500, 502)) for (reason in known.map { it.second } + "else") {
            for (error in listOf("\"x\"", "\"\"", "\" \"", "null", "5", null)) {
                val body = """{${if (error == null) "" else "\"error\":$error,"}"reason":"$reason"}"""
                val rigs = error == "\"x\""
                val reading = always[code to reason].takeIf { rigs } ?: MemoryProblem.UNAVAILABLE
                val change = (always + changing)[code to reason].takeIf { rigs } ?: MemoryProblem.UNKNOWN
                repeat(3) { says(code, body) }
                assertEquals("$code $body", listOf(no(reading), no(change), no(change)), listOf(client().page(""), client().correct(item, "x"), client().forget(item)))
            }
        }
    }
}
