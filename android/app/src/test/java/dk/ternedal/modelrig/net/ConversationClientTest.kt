package dk.ternedal.modelrig.net

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test

/**
 * Unified U1-S3a: the phone's client for the rig's conversation authority, and the two
 * headers a recorded rig turn carries (U1-S2). The real clients against a MockWebServer.
 */
class ConversationClientTest {
    private lateinit var server: MockWebServer
    private val conv = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    private val userId = "11111111-2222-4333-8444-555555555555"
    private val history = listOf("user" to "tidligere", "assistant" to "svar", "user" to "Hvor skal vi hen?")

    @Before
    fun setUp() {
        server = MockWebServer().apply { start() }
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    private fun base() = server.url("/").toString().trimEnd('/')
    private fun client() = ConversationClient(base(), "device-token")
    private fun rig() = ModelRigClient(base(), "device-token")
    private fun enqueue(status: Int, body: String = "") {
        server.enqueue(MockResponse().setResponseCode(status).setBody(body))
    }

    // The rig's own derivation (conversationReplyClientID in conversation_turn.go) for
    // this user id, printed by the Go test binary: the two must agree byte for byte.
    @Test
    fun replyIdMatchesTheRigsDerivation() {
        assertEquals("45d77eb3-a27a-8d1b-9dc3-71d14f67b5ef", ConversationClient.replyMessageId(userId))
        assertTrue(ConversationClient.isUuid(ConversationClient.newMessageId()))
    }

    @Test
    fun availabilityFollowsTheRig() {
        val cases = listOf(
            200 to ConversationClient.Availability.AVAILABLE,
            404 to ConversationClient.Availability.OFF,
            401 to ConversationClient.Availability.UNAUTHORIZED,
            503 to ConversationClient.Availability.UNAVAILABLE,
            500 to ConversationClient.Availability.UNAVAILABLE,
        )
        for ((status, want) in cases) {
            enqueue(status, if (status == 200) """{"conversations":[]}""" else "")
            assertEquals("HTTP $status", want, client().availability())
            val req = server.takeRequest()
            assertEquals("/api/v1/conversations?limit=1", req.path)
            assertEquals("Bearer device-token", req.getHeader("Authorization"))
        }
        assertEquals(ConversationClient.Availability.UNREACHABLE, ConversationClient("http://127.0.0.1:1", null).availability())
    }

    @Test
    fun ensureAndAppendSendTheAuthoritysShapes() {
        enqueue(201)
        client().ensure(conv, "Ferie", "rig", "qwen3:14b")
        val put = server.takeRequest()
        assertEquals("PUT", put.method)
        assertEquals("/api/v1/conversations/$conv", put.path)
        val body = JSONObject(put.body.readUtf8())
        assertEquals("Ferie", body.getString("title"))
        assertEquals("rig", body.getString("source"))
        assertEquals("qwen3:14b", body.getString("model"))

        enqueue(201)
        client().append(conv, userId, "user", "Hej æøå")
        val post = server.takeRequest()
        assertEquals("/api/v1/conversations/$conv/messages", post.path)
        val msg = JSONObject(post.body.readUtf8())
        assertEquals(userId, msg.getString("client_message_id"))
        assertEquals("user", msg.getString("role"))
        assertEquals("Hej æøå", msg.getString("content"))
    }

    @Test
    fun aDeletedConversationIsGoneAndOtherFailuresAreFailures() {
        enqueue(410, GONE)
        try {
            client().ensure(conv, "x", "rig", "m"); fail("410 must be gone")
        } catch (_: ConversationGoneException) {
        }
        enqueue(507)
        try {
            client().append(conv, userId, "user", "x"); fail("507 must fail")
        } catch (e: ModelRigException) {
            assertFalse(e.message.orEmpty().contains("507 body"))
        }
    }

    @Test
    fun aRecordedTurnCarriesTheTwoHeadersAndTheSameBody() {
        val reply = """{"message":{"role":"assistant","content":"Bornholm"},"done":true}""" + "\n"
        enqueue(200, reply)
        rig().chatStream("qwen", history, record = RecordedTurn(conv, userId)) {}
        val recorded = server.takeRequest()
        assertEquals(conv, recorded.getHeader(ConversationClient.CONVERSATION_HEADER))
        assertEquals(userId, recorded.getHeader(ConversationClient.MESSAGE_HEADER))

        enqueue(200, reply)
        rig().chatStream("qwen", history) {}
        val plain = server.takeRequest()
        assertNull(plain.getHeader(ConversationClient.CONVERSATION_HEADER))
        assertNull(plain.getHeader(ConversationClient.MESSAGE_HEADER))
        assertEquals("recording changes nothing in the body", plain.body.readUtf8(), recorded.body.readUtf8())
    }

    @Test
    fun theRigsReasonsForNotRunningARecordedTurnAreTyped() {
        val secret = "token=super-secret /srv/internal"
        val cases = listOf(
            409 to """{"error":"x","reason":"turn_already_recorded","user_seq":1,"assistant_seq":2}""" to ConversationTurnRefusedException.ALREADY_RECORDED,
            409 to """{"error":"x","reason":"turn_in_progress"}""" to ConversationTurnRefusedException.IN_PROGRESS,
            400 to """{"error":"x","reason":"unrecordable_turn","detail":"$secret"}""" to ConversationTurnRefusedException.UNRECORDABLE,
            503 to """{"error":"conversation store unavailable; nothing was sent"}""" to ConversationTurnRefusedException.STORE_UNAVAILABLE,
            404 to """{"error":"conversation not found"}""" to ConversationTurnRefusedException.STORE_UNAVAILABLE,
        )
        for ((resp, want) in cases) {
            enqueue(resp.first, resp.second)
            try {
                rig().chatStream("qwen", history, record = RecordedTurn(conv, userId)) {}
                fail("HTTP ${resp.first} must refuse")
            } catch (e: ConversationTurnRefusedException) {
                assertEquals(want, e.reason)
                assertEquals(ConversationTurnRefusedException.textFor(want), e.message)
                assertFalse("nothing the rig sent is shown", e.message.orEmpty().contains("super-secret"))
            }
        }
        enqueue(410, """{"error":"conversation deleted"}""")
        try {
            rig().chatStream("qwen", history, record = RecordedTurn(conv, userId)) {}
            fail("410 must be gone")
        } catch (_: ConversationGoneException) {
        }
    }

    // Without recording, the same answers stay what they were: no new types.
    @Test
    fun anUnrecordedTurnKeepsItsOldErrors() {
        enqueue(409, """{"reason":"turn_in_progress"}""")
        try {
            rig().chatStream("qwen", history) {}
            fail("expected a failure")
        } catch (e: ModelRigException) {
            assertEquals("chat failed (409)", e.message)
        }
    }

    // The rig refuses a title with control characters or over 200 characters, and a
    // label outside its set (validateTitle/validateLabel): a refused create would stop
    // the turn, so the phone sends only what the rig accepts.
    @Test
    fun titlesAndLabelsAreWhatTheRigAccepts() {
        assertEquals("Hvor skal vi hen i juli", ConversationClient.titleFor("Hvor skal vi\nhen\ti juli\u0007"))
        val long = "æ".repeat(150) + "\uD83D\uDE00".repeat(100)
        val t = ConversationClient.titleFor(long)
        assertEquals(200, t.codePointCount(0, t.length))
        assertFalse("no half surrogate pair", Character.isHighSurrogate(t.last()))
        assertEquals("qwen3:14b", ConversationClient.labelFor("qwen3:14b"))
        assertEquals("", ConversationClient.labelFor("model med mellemrum"))
        assertEquals("", ConversationClient.labelFor("x".repeat(101)))
    }

    @Test
    fun recordedTurnIdsMustBeUuids() {
        try {
            RecordedTurn("not-a-uuid", userId); fail("invalid id accepted")
        } catch (_: IllegalArgumentException) {
        }
    }

    // U1-S3c (P2.1 on #2629): only the conversation authority's own 410 is a deletion.
    @Test
    fun onlyTheAuthoritysOwn410IsADeletion() {
        val notAuthority = listOf(
            "", "gone", """{"error":"Gone"}""", """{"error":"conversation deleted","detail":"x"}""",
            """{"error":null}""", """{"reason":"conversation deleted"}""", """["conversation deleted"]""",
        )
        for (body in notAuthority) {
            enqueue(410, body)
            try {
                client().messages(conv, 0); fail("$body must not be a deletion")
            } catch (e: ConversationGoneException) {
                fail("$body was read as a deletion")
            } catch (_: ModelRigException) {
            }
        }
        // A 410 reached through a redirect is not the authority's either.
        val other = MockWebServer().apply { start() }
        try {
            other.enqueue(MockResponse().setResponseCode(410).setBody(GONE))
            server.enqueue(MockResponse().setResponseCode(307).setHeader("Location", other.url("/api/v1/conversations/$conv/messages")))
            try {
                client().messages(conv, 0); fail("a redirected 410 must not be a deletion")
            } catch (e: ConversationGoneException) {
                fail("a redirected 410 was read as a deletion")
            } catch (_: ModelRigException) {
            }
        } finally {
            other.shutdown()
        }
        // A recorded chat turn: an unverified 410 is typed, not a deletion.
        enqueue(410, """{"error":"model gone"}""")
        try {
            rig().chatStream("m", history, record = RecordedTurn(conv, userId)) {}
            fail("410 must fail")
        } catch (e: ConversationGoneException) {
            fail("an unverified 410 was read as a deletion")
        } catch (_: ConversationTurnRefusedException) {
        }
        enqueue(410, GONE)
        try {
            rig().chatStream("m", history, record = RecordedTurn(conv, userId)) {}
            fail("410 must fail")
        } catch (e: ConversationGoneException) {
            assertTrue(e.fromRig)
        }
    }

    /** Only the authority's own answers settle a deletion; everything else is tried again later. */
    @Test
    fun deletingBelievesOnlyTheAuthority() {
        val d = ConversationClient.Deletion.DELETED
        val n = ConversationClient.Deletion.NOT_THERE
        val f = ConversationClient.Deletion.FAILED
        val answers = listOf(
            Triple(200, """{"deleted":true,"purged":true,"already_deleted":false}""", d),
            Triple(200, """{"deleted":true,"purged":false,"already_deleted":true}""", d),
            Triple(404, """{"error":"unknown conversation"}""", n),
            Triple(404, "404 page not found\n", f), // the switch is off: no such route
            Triple(404, """{"error":"not found"}""", f),
            Triple(200, "", f), Triple(200, "<html>", f), Triple(200, "{}", f), Triple(200, """{"deleted":"true"}""", f),
            Triple(204, "", f), Triple(401, "{}", f), Triple(403, """{"reason":"conversations_grant_required"}""", f),
            Triple(503, """{"deleted":true}""", f), Triple(410, GONE, f),
        )
        for ((code, body, want) in answers) {
            enqueue(code, body)
            assertEquals("$code $body", want, client().delete(conv))
            val sent = server.takeRequest()
            assertEquals("DELETE /api/v1/conversations/$conv", "${sent.method} ${sent.path}")
            assertEquals("Bearer device-token", sent.getHeader("Authorization"))
        }
        val other = MockWebServer().apply { start(); enqueue(MockResponse().setBody("""{"deleted":true}""")) }
        server.enqueue(MockResponse().setResponseCode(307).setHeader("Location", other.url("/x")))
        assertEquals("a redirect is somewhere else", f, client().delete(conv))
        assertEquals(0, other.requestCount)
        other.shutdown()
        val asked = server.requestCount
        assertEquals("not an id", f, client().delete("../devices/x"))
        assertEquals(asked, server.requestCount)
        assertEquals("unreachable", f, ConversationClient("http://127.0.0.1:1", "t").delete(conv))
    }

    // U1-S3c (P2.5 on #2629): a page is read strictly; anything else is not a page.
    @Test
    fun aConversationListPageIsReadStrictly() {
        val bad = listOf(
            "{}", """{"conversations":[]}""", """{"has_more":false}""", """{"conversations":{},"has_more":false}""",
            """{"conversations":[],"has_more":"false"}""", """{"conversations":[],"has_more":true}""",
            """{"conversations":[],"has_more":true,"next_cursor":""}""", """{"conversations":[],"has_more":false,"next_cursor":3}""",
            """{"conversations":[1],"has_more":false}""", """{"conversations":[{"id":"x"}],"has_more":false}""",
            """{"conversations":[{}],"has_more":false}""", "not json", "",
            """{"conversations":[],"has_more":false,"next_cursor":"x"}""",
            """{"conversations":[{"id":"$conv","last_seq":0},{"id":"$conv","unavailable":true}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":"$conv","last_seq":0},{"id":"$conv","last_seq":0}],"has_more":false,"next_cursor":""}""",
            """{"conversations":[{"id":"$conv","last_seq":"3"}],"has_more":false}""",
            """{"conversations":[{"id":"$conv","last_seq":1.5}],"has_more":false}""",
            """{"conversations":[{"id":"$conv"}],"has_more":false}""",
            """{"conversations":[{"id":"$conv","last_seq":-1}],"has_more":false}""",
            """{"conversations":[{"id":"$conv","last_seq":1,"title":3}],"has_more":false}""",
            """{"conversations":[{"id":"$conv","last_seq":1,"unavailable":"yes"}],"has_more":false}""",
        )
        for (body in bad) {
            enqueue(200, body)
            try {
                client().list(); fail("$body must not be a page")
            } catch (_: ModelRigException) {
            }
        }
        // The rig's real last page: "" is no cursor.
        enqueue(200, """{"conversations":[{"id":"$conv","title":"T","source":"rig","model":"q","last_seq":2}],"next_cursor":"","has_more":false}""")
        val last = client().list()
        assertEquals(listOf(conv), last.listedIds)
        assertEquals(2L, last.items.single().lastSeq)
        assertNull(last.next)
        enqueue(200, """{"conversations":[{"id":"$conv","title":"T","unavailable":true}],"has_more":true,"next_cursor":"c1"}""")
        val page = client().list()
        assertTrue(page.items.isEmpty())
        assertEquals(listOf(conv), page.listedIds)
        assertEquals("c1", page.next)
    }

    // U1-S3c (P2.1 on #2629, rev. 2): the authority's own read decides; a redirect is never
    // followed; only its exact 410 is a deletion.
    @Test
    fun confirmGoneAsksTheAuthorityItself() {
        enqueue(410, GONE)
        assertTrue(client().confirmGone(conv))
        assertTrue(server.takeRequest().path!!.endsWith("/api/v1/conversations/$conv"))
        enqueue(200, """{"id":"$conv"}""")
        assertFalse(client().confirmGone(conv))
        enqueue(410, """{"error":"gone"}""")
        assertFalse(client().confirmGone(conv))
        enqueue(404)
        assertFalse(client().confirmGone(conv))
        val other = MockWebServer().apply { start() }
        try {
            other.enqueue(MockResponse().setResponseCode(410).setBody(GONE))
            server.enqueue(MockResponse().setResponseCode(307).setHeader("Location", other.url("/api/v1/conversations/$conv")))
            assertFalse(client().confirmGone(conv))
            assertEquals("a redirect is not followed", 0, other.requestCount)
        } finally {
            other.shutdown()
        }
        assertFalse(client().confirmGone("not-a-uuid"))
    }

    private companion object {
        const val GONE = """{"error":"conversation deleted"}"""
    }
}
