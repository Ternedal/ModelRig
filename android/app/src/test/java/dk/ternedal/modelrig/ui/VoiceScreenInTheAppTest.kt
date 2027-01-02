package dk.ternedal.modelrig.ui

import android.Manifest
import android.app.Application
import android.content.Context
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
import dk.ternedal.modelrig.voice.BargeInDetector
import dk.ternedal.modelrig.voice.MicGate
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
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/** U5-V8b in the app: what the voice screen says is what the microphone and the turn do. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w411dp-h891dp-xxhdpi", shadows = [Microphone::class, Loudspeaker::class])
class VoiceScreenInTheAppTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    private val context: Context = ApplicationProvider.getApplicationContext()
    private val rig = MockWebServer()
    private val spoken = AtomicInteger()
    @Volatile private var answer: () -> MockResponse = { MockResponse().setResponseCode(500) }
    private lateinit var app: ActivityController<MainActivity>

    @Before
    fun setUp() {
        Microphone.reset(); Loudspeaker.reset()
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
        Loudspeaker.pieces.set(1000)
        try { app.pause().stop().destroy() } finally {
            assertEquals("no microphone is left open", 0, Microphone.open.get())
            FakeKeystore.remove()
            context.deleteDatabase("modelrig.db")
            rig.shutdown()
        }
    }

    private fun until(text: String) = compose.waitUntil(text, 10_000) { compose.onAllNodesWithText(text).fetchSemanticsNodes().isNotEmpty() }
    /** The app again, with interruption by voice chosen. */
    private fun interruptible() {
        app.pause().stop().destroy()
        TokenStore(context).bargeInEnabled = true
        app = Robolectric.buildActivity(MainActivity::class.java).setup()
    }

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

    /** P2.2 on #2830: the device goes away in the middle of a recording. */
    @Test
    fun aMicrophoneThatDiesIsNotListening() {
        openVoice()
        until("Lytter")
        Microphone.trouble = "dies"
        until("Klar")
        until("Mikrofonen holdt op undervejs. Intet er sendt. Prøv igen.")
        assertEquals(0 to 0, Microphone.open.get() to spoken.get())
        Microphone.trouble = null
        compose.onNodeWithText("Tryk for at tale").performClick()
        until("Lytter")
    }

    /** P2.2 on #2830: a read from a recording that was thrown away comes home during the next one. */
    @Test
    fun aLateReadIsNotHeardInTheNextRecording() {
        val late = CountDownLatch(1)
        Microphone.lateRead = late
        val capture = VoiceCapture()
        capture.start()
        assertTrue(Microphone.reading.await(10, TimeUnit.SECONDS))
        capture.cancel()
        assertEquals("closed, though the read still hangs", 0, Microphone.open.get())
        capture.start()
        late.countDown()
        Thread.sleep(100)
        val heard = capture.stopToWav()!!.drop(44)
        assertEquals(setOf<Byte>(2), heard.toSet())
    }

    /** P2.1a on #2830: a microphone that died is still being closed when the next one is opened. */
    @Test
    fun oneThatClosesLateDoesNotTakeTheNextOneOffTheGate() {
        val mayStop = CountDownLatch(1)
        Microphone.slowStop = mayStop
        Microphone.trouble = "the first dies"
        val gate = MicGate()
        val capture = VoiceCapture(gate)
        val gone = CountDownLatch(1)
        capture.onLost = { gone.countDown() }
        capture.start()
        compose.waitUntil("the first is given up", 10_000) { !capture.isOpen }
        capture.start()
        assertEquals("the first is not closed yet", 2, Microphone.open.get())
        mayStop.countDown()
        assertTrue(gone.await(10, TimeUnit.SECONDS))
        assertEquals(1 to true, Microphone.open.get() to capture.isOpen)
        gate.hide()
        assertEquals("the one that is open is closed", 0 to false, Microphone.open.get() to capture.isOpen)
    }

    /** And one that is given up but not closed yet is still the gate's to close. */
    @Test
    fun oneThatIsGivenUpIsTheGatesUntilItIsClosed() {
        val mayStop = CountDownLatch(1)
        Microphone.slowStop = mayStop
        Microphone.trouble = "the first dies"
        val gate = MicGate()
        val capture = VoiceCapture(gate)
        capture.start()
        compose.waitUntil("it is given up", 10_000) { !capture.isOpen }
        val hidden = Thread { gate.hide() }.also { it.start() }
        hidden.join(300)
        assertTrue("it waits for the one that is still open", hidden.isAlive)
        mayStop.countDown()
        hidden.join(5_000)
        assertEquals(false to 0, hidden.isAlive to Microphone.open.get())
    }

    /** Review 6591496338 on #2830: one that will not be stopped is not closed, and is not forgotten. */
    @Test
    fun oneThatWillNotBeStoppedStaysOnTheGate() {
        val late = CountDownLatch(1)
        Microphone.lateRead = late
        val gate = MicGate()
        val capture = VoiceCapture(gate)
        capture.start()
        assertTrue(Microphone.reading.await(10, TimeUnit.SECONDS))
        Microphone.trouble = "will not stop"
        capture.cancel()
        assertEquals(1, Microphone.open.get())
        Microphone.trouble = null
        gate.hide()
        assertEquals("the gate tries again", 0, Microphone.open.get())
        late.countDown()
    }

    /** P2.1c on #2830: the same for the one that listens for an interruption. */
    @Test
    fun anInterruptingOneThatWillNotBeStoppedStaysOnTheGate() {
        val late = CountDownLatch(1)
        Microphone.lateRead = late
        val gate = MicGate()
        val detector = BargeInDetector(gate = gate)
        detector.start()
        assertTrue(Microphone.reading.await(10, TimeUnit.SECONDS))
        Microphone.trouble = "will not stop"
        detector.stop() // its thread hangs in the read, so nobody has released it
        assertEquals(1, Microphone.open.get())
        Microphone.trouble = null
        gate.hide()
        assertEquals("the gate tries again", 0, Microphone.open.get())
        late.countDown()
    }

    /** P2.1b on #2830: what one sentence's listening heard, and only says during the next. */
    @Test
    fun aLateFrameDoesNotInterruptTheNextSentence() {
        val detector = BargeInDetector(framesToTrigger = 1)
        val mayGoOn = CountDownLatch(1)
        val heard = CountDownLatch(1)
        var first: Thread? = null
        detector.beforeMeasured = {
            if (first == null) first = Thread.currentThread()
            if (first === Thread.currentThread()) { heard.countDown(); mayGoOn.await(20, TimeUnit.SECONDS) }
        }
        Microphone.loud = 1
        detector.start()
        assertTrue(heard.await(10, TimeUnit.SECONDS)) // it has its loud frame, and is past asking whether it still runs
        detector.stop()
        detector.start()
        mayGoOn.countDown()
        first!!.join(10_000)
        assertEquals("nobody has spoken into this one", false to 0.0, detector.triggered to detector.lastRms)
        assertEquals(0.0, detector.peakRms, 0.0)
        Microphone.loud = 2
        compose.waitUntil("somebody does", 10_000) { detector.triggered }
        detector.stop()
    }

    private val second = ByteArray(44 + 200_000).also { VoiceCapture.wrapPcmAsWav(ByteArray(200_000), 16000, 1, 16).copyInto(it) }

    private fun says(index: Int, text: String, aloud: String?) = org.json.JSONObject()
        .put("type", "chunk").put("index", index).put("text", text).put("spoken", aloud)
        .put("audio_base64", android.util.Base64.encodeToString(second, android.util.Base64.NO_WRAP)).toString() + "\n"

    private fun speakTo(vararg lines: String) {
        answer = { MockResponse().setBody("""{"type":"transcript","text":"Hvad så?"}""" + "\n" + lines.joinToString("")).setHeader("Content-Length", "99999999") }
        openVoice()
        until("Lytter")
        compose.onNodeWithText("Tryk for at sende").performClick()
    }

    private fun loudspeakerAsked(n: Int) = compose.waitUntil("asked $n", 10_000) { Loudspeaker.asked.get() >= n }

    /** P2.3 on #2830: what stands there is what is heard, from when it is heard. */
    @Test
    fun theWordsAreTheOnesThatAreHeard() {
        speakTo(says(0, "Se **[vejret](https://dmi.dk)** nu.", "Se vejret nu."), says(1, "## Og så *sol*.", "Og så sol."), says(2, "Et `gammelt` ord.", null))
        loudspeakerAsked(1)
        compose.waitForIdle()
        compose.onNodeWithText("Tænker").assertExists() // the sound is here, but not heard yet
        gone("Se vejret nu.")
        Loudspeaker.pieces.set(1)
        until("Taler")
        until("Se vejret nu.")
        Loudspeaker.pieces.set(10_000) // the rest of it, and all of the next two
        compose.waitUntil("the last one is played", 20_000) { compose.onAllNodesWithText("Tænker").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithText("Tryk for at afbryde").performClick()
        until("Klar")
    }

    @Test
    fun eachSentenceHasItsOwnWords() {
        speakTo(says(0, "**Først**.", "Først."), says(1, "*Så*.", "Så."), says(2, "`x`.", null))
        val each = (200_000 + 4095) / 4096
        for ((n, words) in listOf("Først.", "Så.").withIndex()) {
            loudspeakerAsked(n * each + 1)
            Loudspeaker.pieces.set(1)
            until(words)
            Loudspeaker.pieces.addAndGet(each - 1)
            // P2.3a: the next one is ready, and its sound has not begun. Nothing of this one is left.
            loudspeakerAsked((n + 1) * each + 1)
            compose.waitUntil("nobody speaks", 10_000) { compose.onAllNodesWithText("Tænker").fetchSemanticsNodes().isNotEmpty() }
            gone(words)
        }
        loudspeakerAsked(2 * each + 1)
        Loudspeaker.pieces.set(1)
        until("Taler") // an older rig does not tell what is said
        assertTrue(compose.onAllNodesWithText("`x`.").fetchSemanticsNodes().size <= 1) // the chat under it, not the screen
    }

    /** P2.1 on #2830: the microphone that listens for an interruption while Kaliv speaks. */
    @Test
    fun theInterruptingMicrophoneClosesTooWhenTheAppIsLeft() {
        interruptible()
        speakTo(says(0, "Et.", "Et."), says(1, "To.", "To."), says(2, "Tre.", "Tre."))
        val each = (200_000 + 4095) / 4096
        loudspeakerAsked(1)
        Loudspeaker.pieces.set(1)
        until("Et.")
        assertEquals(1, Microphone.open.get())
        app.pause().stop()
        assertEquals("nobody sees the screen: nothing listens", 0, Microphone.open.get())
        val before = Microphone.opened.get()
        Loudspeaker.pieces.addAndGet(each) // the rest, and the beginning of the next
        loudspeakerAsked(each + 2)
        assertEquals("nor during the next sentence", before to 0, Microphone.opened.get() to Microphone.open.get())
        app.start().resume()
        Loudspeaker.pieces.addAndGet(each)
        loudspeakerAsked(2 * each + 2)
        assertEquals("back on screen it may listen again", 1, Microphone.open.get())
    }

    @Test
    fun theInterruptingMicrophoneClosesWithTheChat() {
        interruptible()
        speakTo(says(0, "Et.", "Et."), says(1, "To.", "To."))
        loudspeakerAsked(1)
        Loudspeaker.pieces.set(1)
        until("Et.")
        assertEquals(1, Microphone.open.get())
        app.pause().stop().destroy()
        assertEquals(0, Microphone.open.get())
        val asked = Loudspeaker.asked.get()
        Loudspeaker.pieces.set(1000)
        Thread.sleep(500)
        assertTrue("the sound ends with it", Loudspeaker.asked.get() <= asked + 1)
        app = Robolectric.buildActivity(MainActivity::class.java).setup()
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
