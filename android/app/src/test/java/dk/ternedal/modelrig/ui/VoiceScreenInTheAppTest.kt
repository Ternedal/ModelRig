package dk.ternedal.modelrig.ui

import android.Manifest
import android.app.Application
import android.content.Context
import android.media.AudioRecord
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.isEnabled
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.data.FakeKeystore
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.voice.VoiceCapture
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import java.util.concurrent.atomic.AtomicInteger

/** U5-V8b in the app: what the voice screen says is what the microphone and the turn do. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w411dp-h891dp-xxhdpi", shadows = [VoiceScreenInTheAppTest.Microphone::class])
class VoiceScreenInTheAppTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    /** A microphone that can be taken by somebody else, and that counts how many are open. */
    @Implements(AudioRecord::class)
    class Microphone {
        private var on = false

        @Suppress("unused", "TestFunctionName")
        @Implementation fun __constructor__(source: Int, rate: Int, channel: Int, format: Int, size: Int) = Unit
        @Implementation
        fun startRecording() {
            when (trouble) {
                "refused" -> throw IllegalStateException("taken")
                "silent" -> return
            }
            on = true; open.incrementAndGet()
        }
        @Implementation fun getRecordingState(): Int = if (on) AudioRecord.RECORDSTATE_RECORDING else AudioRecord.RECORDSTATE_STOPPED
        @Implementation fun stop() = off()
        @Implementation fun release() = off()
        @Implementation fun read(buffer: ByteArray, offset: Int, size: Int): Int { Thread.sleep(5); return if (on) size else 0 }
        private fun off() { if (on) { on = false; open.decrementAndGet() } }

        companion object {
            val open = AtomicInteger()
            @Volatile var trouble: String? = null
        }
    }

    private val context: Context = ApplicationProvider.getApplicationContext()
    private val rig = MockWebServer()
    private val spoken = AtomicInteger()
    @Volatile private var answer: () -> MockResponse = { MockResponse().setResponseCode(500) }
    private lateinit var app: ActivityController<MainActivity>

    @Before
    fun setUp() {
        Microphone.open.set(0); Microphone.trouble = null
        rig.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.path.orEmpty()
                return when {
                    path == "/healthz" -> MockResponse().setBody("ok")
                    "/voice/converse" in path -> { spoken.incrementAndGet(); answer() }
                    else -> MockResponse().setResponseCode(404)
                }
            }
        }
        rig.start()
        FakeKeystore.install()
        shadowOf(context as Application).grantPermissions(Manifest.permission.RECORD_AUDIO)
        context.deleteDatabase("modelrig.db")
        TokenStore(context).apply {
            onboardingSeen = true
            lastUpdateCheckAt = System.currentTimeMillis()
            saveRigConnection("http://127.0.0.1:${rig.port}", "token")
        }
        app = Robolectric.buildActivity(MainActivity::class.java).setup()
    }

    @After
    fun close() {
        try { app.pause().stop().destroy() } finally {
            assertEquals("no microphone is left open", 0, Microphone.open.get())
            FakeKeystore.remove()
            context.deleteDatabase("modelrig.db")
            rig.shutdown()
        }
    }

    private fun until(text: String) = compose.waitUntil(text, 10_000) { compose.onAllNodesWithText(text).fetchSemanticsNodes().isNotEmpty() }
    private fun openVoice() {
        val button = hasContentDescription("Stemme") and hasClickAction() and isEnabled()
        compose.waitUntil("the microphone button", 10_000) { compose.onAllNodes(button).fetchSemanticsNodes().isNotEmpty() }
        compose.onNode(button).performClick()
    }
    private fun gone(text: String) = compose.onNodeWithText(text).assertDoesNotExist()

    @Test
    fun leavingTheAppClosesTheMicrophoneAndSendsNothing() {
        openVoice()
        until("Lytter")
        assertEquals(1, Microphone.open.get())
        app.pause().stop()
        assertEquals("nobody sees the screen: nothing listens", 0, Microphone.open.get())
        app.start().resume()
        until("Klar")
        until("Optagelsen stoppede, da du forlod Kaliv. Intet er sendt.")
        assertEquals(0, spoken.get())
        // The next try is a fresh one, and the old line goes.
        compose.onNodeWithText("Tryk for at tale").performClick()
        until("Lytter")
        gone("Optagelsen stoppede, da du forlod Kaliv. Intet er sendt.")
    }

    @Test
    fun closingTheScreenClosesTheMicrophone() {
        openVoice()
        until("Lytter")
        compose.onNodeWithContentDescription("Luk stemme").performClick()
        compose.waitForIdle()
        gone("Lytter")
        assertEquals(0 to 0, Microphone.open.get() to spoken.get())
    }

    /** What the rig heard is shown while Kaliv thinks, and is not there in the next turn. */
    @Test
    fun whatWasHeardIsThisTurnsOnly() {
        // The stream stays open after the transcript: the header promises more than is sent.
        answer = { MockResponse().setBody("""{"type":"transcript","text":"Hvad er klokken?"}""" + "\n").setHeader("Content-Length", "9999") }
        openVoice()
        until("Lytter")
        compose.onNodeWithText("Tryk for at sende").performClick()
        until("Tænker")
        until("Du sagde")
        compose.onNodeWithText("Tryk for at afbryde").performClick()
        until("Klar")
        answer = { MockResponse().setBody(" ").setHeader("Content-Length", "9999") }
        compose.onNodeWithText("Tryk for at tale").performClick()
        until("Lytter")
        compose.onNodeWithText("Tryk for at sende").performClick()
        until("Tænker")
        gone("Du sagde")
        compose.onNodeWithText("Tryk for at afbryde").performClick()
        until("Klar")
    }

    @Test
    fun whyItCameToNothingIsSaidOnTheScreenItself() {
        for (trouble in listOf("refused", "silent")) {
            Microphone.trouble = trouble
            if (trouble == "refused") openVoice() else compose.onNodeWithText("Tryk for at tale").performClick()
            compose.waitUntil(trouble, 10_000) {
                compose.onAllNodesWithText("Optagelse fejlede", substring = true).fetchSemanticsNodes().isNotEmpty()
            }
            gone("Lytter")
        }
        Microphone.trouble = null
        compose.onNodeWithText("Tryk for at tale").performClick()
        until("Lytter")
        assertEquals("the microphone really is open now", 1, Microphone.open.get())
    }

    @Test
    fun aMicrophoneThatDidNotOpenLeavesNothingBehind() {
        val capture = VoiceCapture()
        Microphone.trouble = "refused"
        assertTrue(runCatching { capture.start() }.isFailure)
        assertNull(capture.stopToWav())
        Microphone.trouble = null
        capture.start()
        assertEquals(1, Microphone.open.get())
        Thread.sleep(30)
        assertTrue(capture.stopToWav()!!.size > 44)
    }
}
