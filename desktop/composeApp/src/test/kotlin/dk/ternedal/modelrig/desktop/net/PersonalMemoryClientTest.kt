package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import java.net.InetAddress
import java.net.ServerSocket
import java.util.concurrent.LinkedBlockingQueue
import kotlin.concurrent.thread
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** U2-M1c-4: the desktop's client for the rig's memory routes, over a real socket. The cases are Android's (#2722). */
class PersonalMemoryClientTest {
    private class Asked(val line: String, val headers: List<String>, val body: String)

    /** Gives each request the next answer, byte for byte, and closes; an empty one is a lost connection. */
    private class Rig : AutoCloseable {
        val answers = LinkedBlockingQueue<ByteArray>()
        @Volatile var hold = false // the connection stays open after what was written
        val asked = java.util.Collections.synchronizedList(mutableListOf<Asked>())
        private val socket = ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))
        val url get() = "http://127.0.0.1:${socket.localPort}/"
        private val serving = thread(isDaemon = true) {
            runCatching {
                while (true) socket.accept().use { c ->
                    val from = c.getInputStream().buffered()
                    fun line() = buildString { while (true) { val b = from.read(); if (b < 0 || b == 10) break; if (b != 13) append(b.toChar()) } }
                    val first = line()
                    if (first.isEmpty()) return@use
                    val headers = generateSequence { line().ifEmpty { null } }.toList()
                    val size = headers.first { it.startsWith("Content-Length", true) }.substringAfter(":").trim().toInt()
                    asked += Asked(first, headers, String(from.readNBytes(size), Charsets.UTF_8))
                    runCatching { c.getOutputStream().apply { write(answers.take()); flush() }; if (hold) Thread.sleep(3_000) }
                }
            }
        }
        override fun close() { socket.close(); serving.join(2_000) }
    }

    private val rig = Rig()
    @AfterTest fun close() = rig.close()

    // As backend/internal/httpapi/personal_memory_api_test.go pins it.
    private val row = """{"id":"memory-7f3a","version":"1766600000.1234567","subject":"user","predicate":"statement","value":"Solsikke","kind":"note","review_status":"confirmed","source_type":"user_explicit","created_at":1766600000.1234567,"updated_at":1766600000.1234567,"expires_at":null,"can_correct":true,"can_forget":true}"""
    private val item = RememberedItem(
        "memory-7f3a", "1766600000.1234567", "user", "statement", "Solsikke", "confirmed", "user_explicit",
        1766600000.1234567, 1766600000.1234567, null, canCorrect = true, canForget = true,
    )
    /** The rig's answer to correcting [item] to "x". */
    private val corrected = row.replace("memory-7f3a", "memory-8b4c").replace("Solsikke", "x")

    private fun client() = PersonalMemoryClient(rig.url, "token")
    private fun no(problem: MemoryProblem) = MemoryAnswer.No(problem)
    private fun says(code: Int, body: ByteArray, length: Int = body.size, more: String = "") {
        rig.answers += "HTTP/1.1 $code X\r\nContent-Length: $length\r\n${more}Connection: close\r\n\r\n".toByteArray() + body
    }
    private fun says(code: Int, body: String = "") = says(code, body.toByteArray())
    private fun lost() { rig.answers += ByteArray(0) }
    private fun all() = listOf(client().page(""), client().correct(item, "x"), client().forget(item))

    @Test
    fun seesCorrectsAndForgets() {
        says(200, """{"memories":[$row],"next_cursor":"5.0:x"}""")
        assertEquals(MemoryAnswer.Ok(MemoryPage(listOf(item), "5.0:x")), client().page("9.0:y"))
        says(200, """{"memory":${corrected.replace("\"expires_at\":null", "\"expires_at\":2.5").replace("\"x\"", "\"Kornblomst æ\\\"\"")}}""")
        assertEquals(MemoryAnswer.Ok(item.copy(id = "memory-8b4c", value = "Kornblomst æ\"", expiresAt = 2.5)), client().correct(item, "Kornblomst æ\"\n"))
        says(200, """{"memory":null}""")
        assertEquals(MemoryAnswer.Ok(Unit), client().forget(item))
        assertEquals(listOf("list", "correct", "forget").map { "POST /api/v1/memories/$it HTTP/1.1" }, rig.asked.map { it.line })
        assertTrue(rig.asked.all { "Authorization: Bearer token" in it.headers })
        // The version goes back exactly as it came: a rounded one would never match.
        assertEquals(
            listOf(
                mapOf("cursor" to "9.0:y"), mapOf("id" to "memory-7f3a", "version" to "1766600000.1234567", "value" to "Kornblomst æ\"\n"),
                mapOf("id" to "memory-7f3a", "version" to "1766600000.1234567"),
            ),
            rig.asked.map { r -> Json.parseToJsonElement(r.body).jsonObject.mapValues { (it.value as JsonPrimitive).content } },
        )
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
                assertEquals(listOf(no(reading), no(change), no(change)), all(), "$code $body")
            }
        }
    }

    @Test
    fun unpairedAndOffAreTheRigsOwnWordsOnly() {
        for ((code, body, problem) in listOf(
            Triple(401, "{\"error\":\"invalid token\"}\n", MemoryProblem.UNPAIRED), Triple(401, """{"error":"missing bearer token"}""", MemoryProblem.UNPAIRED),
            Triple(404, "404 page not found\n", MemoryProblem.OFF),
        )) {
            repeat(3) { says(code, body) }
            assertEquals(List(3) { no(problem) }, all(), body)
        }
        for ((code, body) in listOf(
            401 to "", 401 to "<html>", 401 to """{"error":"login required"}""", 401 to """{"error":"invalid token","by":"proxy"}""",
            404 to "", 404 to "<html>not found", 500 to "404 page not found", 407 to """{"error":"invalid token"}""",
        )) {
            repeat(3) { says(code, body) }
            assertEquals(listOf(no(MemoryProblem.UNAVAILABLE), no(MemoryProblem.UNKNOWN), no(MemoryProblem.UNKNOWN)), all(), "$code $body")
        }
    }

    @Test
    fun anAnswerThatIsNotWholeIsNotShown() {
        val fields = Json.parseToJsonElement(row).jsonObject.keys
        assertEquals(13, fields.size)
        fun with(whole: String, key: String, value: JsonElement?) =
            JsonObject(Json.parseToJsonElement(whole).jsonObject.toMutableMap().apply { if (value == null) remove(key) else put(key, value) }).toString()
        for (key in fields) {
            val wrong = mutableListOf<JsonElement?>(null, JsonObject(emptyMap()), if (key == "expires_at") JsonPrimitive("2.5") else JsonNull)
            wrong += if (key.endsWith("_at")) listOf(JsonPrimitive("1.5"), JsonPrimitive(true))
                else if (key.startsWith("can_")) listOf(JsonPrimitive("true"), JsonPrimitive(1)) else listOf(JsonPrimitive(""), JsonPrimitive(5))
            for (value in wrong) {
                says(200, """{"memories":[$row,${with(corrected, key, value)}],"next_cursor":""}""")
                says(200, """{"memory":${with(corrected, key, value)}}""")
                assertEquals(no(MemoryProblem.UNAVAILABLE), client().page(""), "$key $value")
                assertEquals(no(MemoryProblem.UNKNOWN), client().correct(item, "x"), "$key $value")
            }
        }
        for (bad in listOf(
            """{"memories":[$row,$row],"next_cursor":""}""", """{"memories":[],"next_cursor":"5.0:x"}""", "", "[]", "{}",
            """{"memories":[]}""", """{"memories":null,"next_cursor":""}""", """{"memories":[],"next_cursor":null}""",
        )) {
            says(200, bad)
            assertEquals(no(MemoryProblem.UNAVAILABLE), client().page(""), bad)
        }
        // Not a correction of this memory to this text.
        for (bad in listOf(row, row.replace("Solsikke", "x"), corrected.replace("\"x\"", "\"y\""), "null")) {
            says(200, """{"memory":$bad}""")
            assertEquals(no(MemoryProblem.UNKNOWN), client().correct(item, "x"), bad)
        }
        for (bad in listOf("", "{}", """{"memory":$row}""")) {
            says(200, bad)
            assertEquals(no(MemoryProblem.UNKNOWN), client().forget(item), bad)
        }
        // A newer rig may say more.
        says(200, """{"memories":[${with(row, "new", JsonPrimitive("x"))}],"next_cursor":"","new":1}""")
        assertEquals(MemoryAnswer.Ok(MemoryPage(listOf(item), "")), client().page(""))
    }

    /** Bodies that begin with, or nearly are, [whole]. */
    private fun spoiled(whole: String): List<String> {
        val open = whole.dropLast(1)
        return listOf(
            "$whole x", "$whole$whole", "$whole}", "$whole,", "$whole<html>", "$whole null", open, "$open,}", "/* x */$whole",
            "$whole // x", ")]}'\n$whole", "[$whole]", "\"x\"", whole.replaceFirst("\"", "'").replaceFirst("\"", "'"), whole.replaceFirst(":", "="),
            "$open," + whole.drop(1), // everything twice
            "$open,\"x\":True}", "$open,\"x\":NULL}", "$open,\"x\":nULL}", "$open,\"x\":nullx}", "$open,\"x\":\"\\q\"}", "$open,\"x\":\"\\'\"}",
            "$open,\"x\":\"\n\"}", "$open,\"x\":\"\\u12G4\"}", "$open,\"x\":01}", "$open,\"x\":1.}", "$open,\"x\":+1}", "$open,\"x\":NaN}",
            "$open,\"x\":[1e999]}", "$open,\"x\":${"[".repeat(50_000)}${"]".repeat(50_000)}}", "\uFEFF$whole", "$whole\u00a0", "$whole\u0000",
        )
    }

    @Test
    fun anAnswerIsReadToItsEnd() {
        says(200, " \n{\"memories\":[$row],\"next_cursor\":\"\"} \n")
        assertEquals(MemoryAnswer.Ok(MemoryPage(listOf(item), "")), client().page(""))
        for (bad in spoiled("""{"memories":[$row],"next_cursor":""}""")) {
            says(200, bad)
            assertEquals(no(MemoryProblem.UNAVAILABLE), client().page(""), bad.take(600))
        }
        for (bad in spoiled("""{"memory":$corrected}""")) {
            says(200, bad)
            assertEquals(no(MemoryProblem.UNKNOWN), client().correct(item, "x"), bad.take(600))
        }
        for (bad in spoiled("""{"memory":null}""")) {
            says(200, bad)
            assertEquals(no(MemoryProblem.UNKNOWN), client().forget(item), bad.take(600))
        }
        for ((code, whole) in listOf(401 to """{"error":"invalid token"}""", 403 to """{"error":"x","reason":"personal_memory_grant_required"}""", 409 to """{"error":"x","reason":"memory_changed"}""")) {
            for (bad in spoiled(whole)) {
                repeat(3) { says(code, bad) }
                assertEquals(listOf(no(MemoryProblem.UNAVAILABLE), no(MemoryProblem.UNKNOWN), no(MemoryProblem.UNKNOWN)), all(), "$code ${bad.take(300)}")
            }
        }
    }

    @Test
    fun aBodyThatIsTooLongIsNotJudgedByItsBeginning() {
        val unpaired = """{"error":"invalid token"}"""
        val limit = PersonalMemoryClient.MOST_REFUSAL
        says(401, unpaired.padEnd(limit))
        assertEquals(no(MemoryProblem.UNPAIRED), client().forget(item), "as long as may be")
        for (body in listOf(unpaired.padEnd(limit) + " ", unpaired.padEnd(limit * 20) + "x")) {
            repeat(3) { says(401, body) }
            assertEquals(listOf(no(MemoryProblem.UNAVAILABLE), no(MemoryProblem.UNKNOWN), no(MemoryProblem.UNKNOWN)), all())
        }
        says(200, """{"memory":null}""".padEnd(PersonalMemoryClient.MOST + 1))
        assertEquals(no(MemoryProblem.UNKNOWN), client().forget(item))
    }

    // The largest page the rig can have: 50 memories as long as its store takes, each sign written as six.
    @Test
    fun theLargestPageIsRead() {
        val rows = (1..50).map { row.replace("memory-7f3a", "m$it").replace("Solsikke", "\\u003c".repeat(20_000)) }
        val page = """{"memories":[${rows.joinToString(",")}],"next_cursor":"5.0:m50"}"""
        assertTrue(page.length > 6_000_000 && page.length < PersonalMemoryClient.MOST)
        for (body in listOf(page, page.padEnd(PersonalMemoryClient.MOST))) {
            says(200, body)
            val read = (client().page("") as MemoryAnswer.Ok).value
            assertEquals((1..50).map { "m$it" }, read.items.map { it.id })
            assertEquals(setOf("<".repeat(20_000)), read.items.map { it.value }.toSet())
        }
    }

    @Test
    fun whatTheRigWritesIsRead() {
        val value = "æøå 😀 <b> & \" \\ / \n\r\t\b\u000c\u0001\u2028"
        val written = """æøå 😀 \u003cb\u003e \u0026 \" \\ / \n\r\t\b\f\u0001\u2028"""
        says(200, """{"memories":[${row.replace("Solsikke", written).replace(""""created_at":1766600000.1234567""", """"created_at":1.7e+9""")}],"next_cursor":""}""")
        assertEquals(MemoryAnswer.Ok(MemoryPage(listOf(item.copy(value = value, createdAt = 1.7e9)), "")), client().page(""))
    }

    @Test
    fun aBodyThatIsCutOffOrNotTextIsNotAnAnswer() {
        says(401, """{"error":"invalid token"}""".toByteArray(), length = 500)
        assertEquals(no(MemoryProblem.UNKNOWN), client().forget(item))
        says(200, """{"memories":[],"next_cursor":"""".toByteArray() + byteArrayOf(-1) + "\"}".toByteArray())
        assertEquals(no(MemoryProblem.UNAVAILABLE), client().page(""))
    }

    @Test
    fun aLostAnswerToAChangeIsUnknownAndIsNotAskedAgain() {
        repeat(3) { lost() }
        assertEquals(listOf(no(MemoryProblem.UNREACHABLE), no(MemoryProblem.UNKNOWN), no(MemoryProblem.UNKNOWN)), all())
        assertEquals(3, rig.asked.size, "each sent once")
    }

    // Whether Java sends a POST again is a setting of the whole program, read once: so in one of its own.
    @Test
    fun aChangeIsSentOnceAlsoWhereJavaMaySendAgain() {
        val run = ProcessBuilder(
            System.getProperty("java.home") + "/bin/java", "-Djdk.httpclient.enableAllMethodRetry=true",
            "-cp", System.getProperty("java.class.path"), "dk.ternedal.modelrig.desktop.net.PersonalMemorySendAgain",
        ).redirectError(ProcessBuilder.Redirect.DISCARD).start()
        val stop = thread(isDaemon = true) { if (!run.waitFor(90, java.util.concurrent.TimeUnit.SECONDS)) run.destroyForcibly() }
        val said = run.inputStream.bufferedReader().readLines()
        stop.join()
        assertEquals(0, run.exitValue())
        assertEquals(
            listOf(
                "plain POST, answer lost: begun=2 bodies=2", // the setting does what it says: without [Once] a change is sent twice
                "answer lost: begun=1 bodies=1 No(problem=UNKNOWN) No(problem=UNKNOWN)",
                "answer lost and the rig gone: begun=1 bodies=1 No(problem=UNKNOWN)",
                "the rig gone from the start: begun=0 bodies=0 No(problem=UNREACHABLE)",
            ),
            said.filter { "bodies=" in it },
        )
    }

    // Both ways Java can come back for the body: by its length first, or for the body itself.
    @Test
    fun theBodyIsHandedOverOnce() {
        fun take(once: PersonalMemoryClient.Once): String {
            val got = StringBuilder()
            once.subscribe(object : java.util.concurrent.Flow.Subscriber<java.nio.ByteBuffer> {
                override fun onSubscribe(s: java.util.concurrent.Flow.Subscription) = s.request(Long.MAX_VALUE)
                override fun onNext(part: java.nio.ByteBuffer) { got.append(Charsets.UTF_8.decode(part)) }
                override fun onError(e: Throwable) { got.append("refused") }
                override fun onComplete() { got.append(".") }
            })
            return got.toString()
        }
        val once = PersonalMemoryClient.Once("abc".toByteArray())
        assertEquals(3, once.contentLength())
        assertEquals(listOf("abc.", "refused", "refused"), List(3) { take(once) })
        assertTrue(!once.close() && !once.close() && runCatching { once.contentLength() }.isFailure, "the rig may have it")
        // Given up first: whoever comes for it later gets nothing, so "not sent" stays true.
        val late = PersonalMemoryClient.Once("abc".toByteArray())
        assertTrue(late.close())
        assertEquals("refused", take(late))
        assertTrue(late.close() && runCatching { late.contentLength() }.isFailure)
        // At the same moment: one of them wins, and both know which.
        repeat(2_000) {
            val both = PersonalMemoryClient.Once("abc".toByteArray())
            val start = java.util.concurrent.CyclicBarrier(2)
            var got = ""
            val taker = thread { start.await(); got = take(both) }
            start.await()
            val unsent = both.close()
            taker.join()
            assertEquals(if (unsent) "refused" else "abc.", got)
        }
    }

    // The wait is given up before the connection is there: the change is not sent afterwards either.
    @Test
    fun aChangeGivenUpBeforeItIsSentStaysUnsent() {
        ServerSocket(0, 1, InetAddress.getByName("127.0.0.1")).use { full ->
            // Nobody accepts: with the queue full, the next connection waits for a place.
            val waiting = List(3) { java.net.Socket().apply { runCatching { connect(full.localSocketAddress, 200) } } }
            val hasty = PersonalMemoryClient("http://127.0.0.1:${full.localPort}", "t", java.time.Duration.ofSeconds(9), java.time.Duration.ofMillis(500))
            assertEquals(no(MemoryProblem.UNREACHABLE), hasty.forget(item))
            waiting.forEach { it.close() }
            full.soTimeout = 1_500
            var sent = 0
            runCatching { while (true) full.accept().use { it.soTimeout = 300; sent += runCatching { it.getInputStream().readNBytes(1).size }.getOrDefault(0) } }
            assertEquals(0, sent)
        }
    }

    @Test
    fun aRigThatFallsSilentIsNotWaitedForForGood() {
        val asks = listOf<(PersonalMemoryClient) -> Any>({ it.page("") }, { it.correct(item, "x") }, { it.forget(item) })
        val problems = listOf(MemoryProblem.UNREACHABLE, MemoryProblem.UNKNOWN, MemoryProblem.UNKNOWN)
        for ((ask, problem) in asks zip problems) Rig().use { slow ->
            slow.hold = true
            // The answer has begun, and what has come is whole by itself, but the body never ends.
            slow.answers += "HTTP/1.1 200 X\r\nContent-Length: 500\r\n\r\n{\"memory\":null}".toByteArray()
            val from = System.nanoTime()
            assertEquals<Any>(no(problem), ask(PersonalMemoryClient(slow.url, "token", java.time.Duration.ofMillis(400), java.time.Duration.ofMillis(900))))
            assertTrue(System.nanoTime() - from in 800_000_000..2_900_000_000, "the wait ends by itself")
        }
    }

    @Test
    fun aRigThatNeverAnswersIsNotWaitedForForGood() {
        val hasty = PersonalMemoryClient(rig.url, "token", java.time.Duration.ofMillis(400), java.time.Duration.ofSeconds(20))
        val from = System.nanoTime()
        assertEquals(no(MemoryProblem.UNKNOWN), hasty.forget(item))
        assertTrue(System.nanoTime() - from < 9_000_000_000, "it was waited for")
        lost()
    }

    // The device's token and the text would otherwise go wherever the answer points.
    @Test
    fun aRedirectIsNotFollowed() {
        for (code in listOf(302, 303, 307, 308)) {
            says(code, ByteArray(0), more = "Location: ${rig.url}elsewhere\r\n")
            assertEquals(no(MemoryProblem.UNKNOWN), client().correct(item, "x"))
        }
        assertEquals(4, rig.asked.size)
    }

    @Test
    fun aRigThatIsAwayGotNothing() {
        val gone = client()
        rig.close()
        assertEquals(List(3) { no(MemoryProblem.UNREACHABLE) }, listOf(gone.page(""), gone.correct(item, "x"), gone.forget(item)))
        assertEquals(no(MemoryProblem.UNREACHABLE), PersonalMemoryClient("not an address", "t").forget(item))
        assertEquals(no(MemoryProblem.UNREACHABLE), PersonalMemoryClient("http://127.0.0.1:1", "bad\ntoken").page(""))
    }
}

/** Run by [PersonalMemoryClientTest.aChangeIsSentOnceAlsoWhereJavaMaySendAgain], in a Java that may repeat a POST. */
internal object PersonalMemorySendAgain {
    @JvmStatic
    fun main(args: Array<String>) {
        val item = RememberedItem("m1", "5.0", "user", "p", "Solsikke", "confirmed", "user_explicit", 5.0, 5.0, null, true, true)

        /** Takes whole requests and never answers; [thenGone]: after the first one nobody listens. */
        fun rig(thenGone: Boolean, ask: (String) -> String): String {
            val begun = java.util.concurrent.atomic.AtomicInteger()
            val bodies = java.util.concurrent.atomic.AtomicInteger()
            val socket = ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))
            thread(isDaemon = true) {
                runCatching {
                    while (true) {
                        val c = socket.accept()
                        val from = c.getInputStream().buffered()
                        fun line() = buildString { while (true) { val b = from.read(); if (b < 0 || b == 10) break; if (b != 13) append(b.toChar()) } }
                        var size = -1
                        while (true) { val l = line(); if (l.isEmpty()) break; if (l.startsWith("Content-Length", true)) size = l.substringAfter(":").trim().toInt() }
                        if (size >= 0) begun.incrementAndGet()
                        if (size >= 0 && from.readNBytes(size).size == size) bodies.incrementAndGet()
                        if (thenGone) socket.close()
                        c.close()
                    }
                }
            }
            val said = ask("http://127.0.0.1:${socket.localPort}")
            socket.close()
            return "begun=$begun bodies=$bodies $said".trim()
        }
        println("plain POST, answer lost: " + rig(false) { url ->
            runCatching {
                java.net.http.HttpClient.newBuilder().version(java.net.http.HttpClient.Version.HTTP_1_1).build().send(
                    java.net.http.HttpRequest.newBuilder(java.net.URI.create(url)).POST(java.net.http.HttpRequest.BodyPublishers.ofString("{}")).build(),
                    java.net.http.HttpResponse.BodyHandlers.ofString(),
                )
            }
            ""
        })
        val first = rig(false) { PersonalMemoryClient(it, "t").forget(item).toString() }
        val second = rig(false) { PersonalMemoryClient(it, "t").correct(item, "x").toString() }
        println("answer lost: $first ${if (second.startsWith("begun=1 bodies=1 ")) second.removePrefix("begun=1 bodies=1 ") else second}")
        println("answer lost and the rig gone: " + rig(true) { PersonalMemoryClient(it, "t").forget(item).toString() })
        val port = ServerSocket(0).use { it.localPort }
        println("the rig gone from the start: begun=0 bodies=0 " + PersonalMemoryClient("http://127.0.0.1:$port", "t").forget(item))
        System.out.flush()
        kotlin.system.exitProcess(0)
    }
}
