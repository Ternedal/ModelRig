package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.CloudClient
import dk.ternedal.modelrig.net.ModelRigClient
import dk.ternedal.modelrig.net.ModelRigException
import dk.ternedal.modelrig.net.RigRefusal
import dk.ternedal.modelrig.net.RigRefusalText
import dk.ternedal.modelrig.net.RigRefusedException
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.io.File

/**
 * A refusal by the rig is never answered by the cloud (#2576).
 *
 * The automatic cloud fallback (opt-in) answers a rig that failed before it produced
 * anything. The Ollama egress lock refuses in order to keep the conversation on the
 * machine, and its refusal looked like any other failure: HTTP 403 became
 * "chat failed (403)" and the policy moved on to the cloud.
 *
 * Same setup as [CloudFallbackPolicyTest]: the real clients against two MockWebServers.
 * The cloud server's request count is the evidence that nothing was sent there.
 */
class CloudFallbackRefusalTest {
    private lateinit var rigServer: MockWebServer
    private lateinit var cloudServer: MockWebServer
    private var cloudEntered = 0
    private val history = listOf("user" to "tidligere", "assistant" to "svar", "user" to "hvad står der i mine noter?")
    private val secret = "token=super-secret /srv/internal"
    private val refusal =
        """{"error":"the Ollama egress lock is not verified; nothing was sent","reason":"egress_lock_unverified","detail":"$secret"}"""

    @Before
    fun setUp() {
        rigServer = MockWebServer().apply { start() }
        cloudServer = MockWebServer().apply { start() }
        cloudServer.enqueue(
            MockResponse().setResponseCode(200).setBody("""{"message":{"content":"sky"},"done":true}""" + "\n"),
        )
    }

    @After
    fun tearDown() {
        rigServer.shutdown()
        cloudServer.shutdown()
    }

    private fun run(optedIn: Boolean = true, hasKey: Boolean = true, out: StringBuilder = StringBuilder()): Boolean =
        CloudFallbackPolicy.runLocalFirst(
            hasCloudKey = hasKey,
            optedIn = { optedIn },
            register = {},
            rig = { register, onEmit ->
                ModelRigClient(rigServer.url("/").toString(), "test-token")
                    .chatStream("rig-model", history, registerCall = register, onDelta = { onEmit(); out.append(it) })
            },
            cloud = { register ->
                cloudEntered++
                CloudClient("test-only-key", cloudServer.url("/").toString())
                    .chatStream("cloud-model", history, registerCall = register, onDelta = dk.ternedal.modelrig.logic.CloudWords(false, {}, { out.append(it) }))
            },
        )

    @Test
    fun aRefusalIsNotAnsweredByTheCloud() {
        rigServer.enqueue(MockResponse().setResponseCode(403).setBody(refusal))
        val out = StringBuilder()
        try {
            run(out = out)
            fail("a refused request must surface as a refusal, not be answered")
        } catch (e: RigRefusedException) {
            assertSame(RigRefusal.EGRESS_LOCK, e.refusal)
            assertEquals(RigRefusalText.EGRESS_LOCK, e.message)
            assertFalse("nothing the server sent is shown", e.message.orEmpty().contains("super-secret"))
            assertFalse("it must not be read as 'tool layer off'", e.message.orEmpty().contains("(403)"))
        }
        assertEquals(1, rigServer.requestCount)
        assertEquals("the fallback is on and a key is set; the refusal must still stop here", 0, cloudEntered)
        assertEquals(0, cloudServer.requestCount)
        assertEquals("", out.toString())
    }

    @Test
    fun theNonStreamingCallReportsTheRefusalToo() {
        rigServer.enqueue(MockResponse().setResponseCode(403).setBody(refusal))
        try {
            ModelRigClient(rigServer.url("/").toString(), "test-token").chat("rig-model", history)
            fail("expected the refusal")
        } catch (e: RigRefusedException) {
            assertSame(RigRefusal.EGRESS_LOCK, e.refusal)
        }
    }

    // #2545: the backend says the chosen model is not local. It read as "(403)" -- the tool
    // layer being off -- and the opt-in fallback answered it.
    @Test
    fun aModelTheRigWillNotRunIsARefusalWithItsOwnSentence() {
        val cases = mapOf(
            "model_cloud_tagged" to (RigRefusal.MODEL_CLOUD to RigRefusalText.MODEL_CLOUD),
            "model_not_local" to (RigRefusal.MODEL_NOT_LOCAL to RigRefusalText.MODEL_NOT_LOCAL),
        )
        for ((reason, expected) in cases) {
            rigServer.enqueue(
                MockResponse().setResponseCode(403)
                    .setBody("""{"error":"the model is not verified as local; nothing was sent","reason":"$reason"}"""),
            )
            try {
                run()
                fail("$reason must surface as a refusal, not be answered")
            } catch (e: RigRefusedException) {
                assertSame(reason, expected.first, e.refusal)
                assertEquals(expected.second, e.message)
                assertFalse("no status code may leak into the status mapping", e.message.orEmpty().any { it.isDigit() })
            }
            assertEquals(reason, 0, cloudServer.requestCount)
        }
        assertTrue(RigRefusalText.MODEL_CLOUD.contains("Ollama Cloud"))
        assertFalse(RigRefusalText.MODEL_NOT_LOCAL.contains("Ollama Cloud"))
    }

    @Test
    fun otherFailuresStillFallBack() {
        val padded = """{"reason":"egress_lock_unverified","detail":"${"x".repeat(RigRefusal.MAX_BODY_BYTES.toInt())}"}"""
        val cases = listOf(
            502 to """{"detail":"cannot reach Ollama"}""",
            403 to """{"detail":"the tool layer is disabled"}""",
            403 to """{"error":"the model is not verified as local; nothing was sent","reason":"model_unverified"}""",
            403 to """{"error":"the model is not verified as local; nothing was sent","reason":"model_not_installed"}""",
            403 to "not json at all",
            403 to """{"reason":42}""",
            403 to """["egress_lock_unverified"]""",
            403 to padded,
            502 to refusal,
        )
        for ((status, body) in cases) {
            val label = "$status ${body.take(60)}"
            val before = cloudServer.requestCount
            cloudServer.enqueue(
                MockResponse().setResponseCode(200).setBody("""{"message":{"content":"sky"},"done":true}""" + "\n"),
            )
            rigServer.enqueue(MockResponse().setResponseCode(status).setBody(body))
            val out = StringBuilder()
            assertTrue(label, run(out = out))
            assertEquals(label, "sky", out.toString())
            assertEquals(label, before + 1, cloudServer.requestCount)
        }
    }

    // #2545: a model that is missing or could not be checked read as "(403)", which the screen
    // explains as the tool layer being off. The status now is the one that explains it.
    @Test
    fun aMissingOrUncheckedModelIsNotTheToolLayer() {
        val cases = listOf(
            Triple("model_not_installed", 404, dk.ternedal.modelrig.net.ConversationTurnRefusedException.MODEL_MISSING),
            Triple("model_unverified", 502, dk.ternedal.modelrig.net.ConversationTurnRefusedException.MODEL_UNCHECKED),
        )
        for ((reason, status, code) in cases) {
            val body = """{"error":"the model is not verified as local; nothing was sent","reason":"$reason"}"""
            rigServer.enqueue(MockResponse().setResponseCode(403).setBody(body))
            try {
                run(optedIn = false)
                fail(reason)
            } catch (e: ModelRigException) {
                assertEquals("chat failed ($status)", e.message)
            }
            rigServer.enqueue(MockResponse().setResponseCode(403).setBody(body))
            try {
                ModelRigClient(rigServer.url("/").toString(), "test-token").chat("rig-model", history)
                fail(reason)
            } catch (e: ModelRigException) {
                assertEquals("chat failed ($status)", e.message)
            }
            // A recorded turn: the same reason, typed, in its own words.
            val recorded = dk.ternedal.modelrig.net.ConversationTurnRefusedException.fromResponse(403, body)
            assertEquals(code, recorded.reason)
            assertTrue(recorded.message.orEmpty(), recorded.message.orEmpty().contains("blev ikke sendt"))
            assertFalse(recorded.message.orEmpty(), recorded.message.orEmpty().any { it.isDigit() })
            assertEquals("only on a 403", 500, RigRefusal.chatStatus(500, body))
        }
        assertEquals(0, cloudServer.requestCount)
        val other = dk.ternedal.modelrig.net.ConversationTurnRefusedException.fromResponse(403, """{"detail":"the tool layer is disabled"}""")
        assertEquals(dk.ternedal.modelrig.net.ConversationTurnRefusedException.REFUSED, other.reason)
        assertEquals(403, RigRefusal.chatStatus(403, """{"detail":"the tool layer is disabled"}"""))
        assertEquals(403, RigRefusal.chatStatus(403, null))
    }

    @Test
    fun anUnrecognised403StaysTheGenericFailure() {
        rigServer.enqueue(MockResponse().setResponseCode(403).setBody("""{"reason":"something_new"}"""))
        try {
            run(optedIn = false)
            fail("expected the generic failure")
        } catch (e: ModelRigException) {
            assertEquals("chat failed (403)", e.message)
        }
        assertEquals(0, cloudServer.requestCount)
    }

    @Test
    fun onlyAKnownReasonInASmall403ObjectIsARefusal() {
        assertSame(RigRefusal.EGRESS_LOCK, RigRefusal.fromErrorBody(403, """{"reason":"egress_lock_unverified"}"""))
        assertNull(RigRefusal.fromErrorBody(403, null))
        assertNull(RigRefusal.fromErrorBody(403, ""))
        assertNull(RigRefusal.fromErrorBody(403, """{"reason":"EGRESS_LOCK_UNVERIFIED"}"""))
        assertNull(RigRefusal.fromErrorBody(403, """{"detail":"egress_lock_unverified"}"""))
        assertNull(RigRefusal.fromErrorBody(200, """{"reason":"egress_lock_unverified"}"""))
        assertNull(RigRefusal.fromErrorBody(502, """{"reason":"egress_lock_unverified"}"""))
    }

    /**
     * The chat screen words a failure in `friendlyError`. A refusal is not a
     * [ModelRigException], so without its own branch it would be shown as an unknown
     * error. The branch has to come first: a refusal must never reach the text mapping
     * that explains "(403)" as the tool layer being off.
     */
    @Test
    fun theChatScreenWordsARefusalBeforeAnyOtherMapping() {
        val source = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val start = source.indexOf("private fun friendlyError(err: Throwable): String {")
        assertTrue("friendlyError(err: Throwable) not found", start >= 0)
        val body = source.substring(start, source.indexOf("\n}\n", start))
        val refusalBranch = body.indexOf("err is RigRefusedException -> RigRefusalText.of(err.refusal, err.act)")
        assertTrue("the refusal branch is missing", refusalBranch >= 0)
        for (later in listOf("err is java.net.UnknownHostException", "err is java.io.IOException", "hasAppAuthoredMessage(err)")) {
            val at = body.indexOf(later)
            assertTrue("$later not found", at >= 0)
            assertTrue("the refusal branch must come before `$later`", refusalBranch < at)
        }
    }
}
