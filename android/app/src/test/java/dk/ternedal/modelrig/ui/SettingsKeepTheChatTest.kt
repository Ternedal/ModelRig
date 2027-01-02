package dk.ternedal.modelrig.ui

import android.content.Context
import android.content.Intent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertIsOff
import androidx.compose.ui.test.click
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isEnabled
import androidx.compose.ui.test.isToggleable
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.longClick
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipeLeft
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.data.FakeKeystore
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.logic.LocalSave
import dk.ternedal.modelrig.net.UpdateChecker
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/** Review of #2820: what moved out of the chat must not cost what one was doing there. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w411dp-h891dp-xxhdpi")
class SettingsKeepTheChatTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    private val context: Context = ApplicationProvider.getApplicationContext()
    private val store get() = TokenStore(context)
    private val rig = MockWebServer()
    private lateinit var app: ActivityController<MainActivity>

    private val changes = CopyOnWriteArrayList<String>()
    private val reads = AtomicInteger()
    private val updates = AtomicInteger()
    private val asked = AtomicInteger()
    @Volatile private var person = false
    @Volatile private var lastChat = ""
    @Volatile private var chatFails = false
    /** Where a turn with tools says it came from; it names a person either way, as a rig before U4-P4a. */
    @Volatile private var origin: String? = null
    private val mayAnswer = CountDownLatch(1)
    @Volatile private var toolsOn = true
    @Volatile private var changeFails = false
    @Volatile private var changeIsLost = false
    @Volatile private var readsFail = false
    @Volatile private var slowReads = false
    @Volatile private var rigIsUp = true
    private val mayRead = CountDownLatch(1)

    private fun tools() = MockResponse().setBody("""{"enabled":$toolsOn,"tools":[{"name":"notes","risk":"read","description":"d","enabled":true}]}""")

    @Before
    fun setUp() {
        rig.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse = when (request.path) {
                "/api/v1/models" -> MockResponse().setBody("""{"models":[{"name":"m","size":1},{"name":"standard","size":1}]}""")
                "/api/v1/models/running" -> MockResponse().setBody("""{"models":[]}""")
                "/api/v1/tools" -> if (slowReads) {
                    val old = tools() // what is so when it is asked, not when it is answered
                    mayRead.await(20, TimeUnit.SECONDS)
                    old
                } else if (readsFail) MockResponse().setResponseCode(502) else tools().also { reads.incrementAndGet() }
                "/api/v1/tools/enabled" -> {
                    changes += request.body.readUtf8()
                    mayAnswer.await(20, TimeUnit.SECONDS)
                    if (!changeIsLost) toolsOn = false // the rig did it, also when only its answer is lost
                    if (changeFails) MockResponse().setResponseCode(502) else tools()
                }
                "/api/v1/rag/sources" -> MockResponse().setBody("""{"sources":["Brygning.pdf"]}""")
                "/healthz" -> MockResponse().setResponseCode(if (rigIsUp) 200 else 503)
                "/api/v1/chat" -> {
                    lastChat = request.body.readUtf8()
                    asked.incrementAndGet()
                    mayAnswer.await(20, TimeUnit.SECONDS)
                    if (chatFails) MockResponse().setResponseCode(502)
                    else MockResponse().setBody("""{"message":{"role":"assistant","content":"Her er det."},"done":true}""" + "\n")
                        .apply { if (person) setHeader("X-Kaliv-Person", "p/person-r0003").setHeader("X-Kaliv-Person-Name", "S%C3%B8s") }
                }
                "/api/v1/tools/chat/stream" -> origin?.let { from ->
                    MockResponse().setBody("""{"result":{"status":"answer","answer":"Fra $from.","origin":"$from","person":{"display_name":"Søs","person_revision":"person-r0003"}}}""" + "\n")
                } ?: MockResponse().setResponseCode(502)
                "/api/v1/rag/chat" -> MockResponse().setBody(
                    """{"sources":[{"source":"Brygning.pdf"}]}""" + "\n" +
                        """{"phase":"generating","person":{"display_name":"Søs","person_revision":"person-r0003"}}""" + "\n" +
                        """{"message":{"content":"Fra dokumentet."},"done":true}""" + "\n",
                )
                else -> MockResponse().setResponseCode(404)
            }
        }
        rig.start()
        UpdateChecker.ask = { updates.incrementAndGet(); dk.ternedal.modelrig.BuildConfig.VERSION_NAME }
        FakeKeystore.install()
        context.deleteDatabase("modelrig.db")
        context.getSharedPreferences("kaliv_queue", Context.MODE_PRIVATE).edit().clear().commit()
        store.onboardingSeen = true
        store.lastUpdateCheckAt = System.currentTimeMillis()
        assertTrue(store.saveRigConnection(rig.url("/").toString().trimEnd('/'), "token"))
        assertTrue(store.saveCloudConfiguration("key", "m"))
        store.chatMode = "rig" // saving a cloud key chooses the cloud
    }

    @After
    fun tearDown() {
        mayAnswer.countDown()
        mayRead.countDown()
        if (::app.isInitialized) app.pause().stop().destroy()
        rig.shutdown()
        UpdateChecker.ask = UpdateChecker::askGitHub
        FakeKeystore.remove()
        context.deleteDatabase("modelrig.db")
    }

    private fun shown(text: String) = compose.onAllNodesWithText(text).fetchSemanticsNodes().isNotEmpty()
    private fun until(text: String) = compose.waitUntil("\"$text\" is shown", 10_000) { shown(text) }
    private fun gone(text: String) = compose.waitUntil("\"$text\" is gone", 10_000) { !shown(text) }
    private fun back() { compose.runOnUiThread { app.get().onBackPressedDispatcher.onBackPressed() }; compose.waitForIdle() }

    private fun start(sign: String = START) {
        app = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_MAIN)).setup()
        until(sign)
    }

    private fun menu(item: String) {
        compose.onNodeWithContentDescription("Åbn menu").performClick()
        until("Handlingslog")
        compose.onNodeWithText(item).performScrollTo().performClick()
        compose.waitForIdle()
    }

    private fun more(item: String) {
        compose.onNodeWithContentDescription("Mere om samtalen").performClick()
        until(item)
        compose.onNodeWithText(item).performClick()
    }

    private fun flip(title: String) = compose.onNode(hasText(title) and isToggleable()).performScrollTo().performClick()

    // P2.1

    private fun openTools() {
        more("Værktøjer på riggen")
        until("Tool-laget på riggen")
    }

    private fun pullTheBrake() {
        compose.waitUntil("the rig has said what it has", 10_000) { shown("Aktivt") && !shown(WAITING) }
        compose.onAllNodes(isToggleable()).onFirst().performClick()
        compose.onNodeWithText("Luk").performClick() // in the same breath
        gone("Tool-laget på riggen")
        compose.waitUntil("the rig is told", 10_000) { changes.size == 1 }
    }

    @Test
    fun theBrakeHoldsWhenTheDialogIsShut() {
        start()
        openTools()
        pullTheBrake()
        val readsBefore = reads.get()

        openTools()
        assertTrue("it says that it waits", shown(WAITING))
        assertEquals("nothing is read over a change under way", readsBefore, reads.get())
        mayAnswer.countDown()

        until("Slået fra — intet tool kan køre")
        gone(WAITING)
        compose.onAllNodes(isToggleable()).onFirst().assertIsOff()
        assertEquals(listOf("""{"enabled":false}"""), changes.toList())
    }

    @Test
    fun aLostAnswerIsNotTakenForNo() {
        changeFails = true
        start()
        openTools()
        pullTheBrake()
        openTools()
        mayAnswer.countDown()

        until("Slået fra — intet tool kan køre")
        gone(WAITING)
        assertEquals("the brake is not pulled twice", 1, changes.size)
    }

    /** P2.1b: nothing gets through, the dialog is shut and opened again, and still nothing. */
    @Test
    fun theBrakeCanBePulledAgainThroughABadConnection() {
        changeFails = true
        changeIsLost = true
        start()
        openTools()
        readsFail = true
        mayAnswer.countDown()
        pullTheBrake()
        compose.waitForIdle()
        openTools()

        until(UNCONFIRMED)
        changeFails = false
        changeIsLost = false
        compose.onNodeWithText("Slå alle værktøjer fra").performClick()
        until("Slået fra — intet tool kan køre")
        gone(UNCONFIRMED)
        assertEquals(2, changes.size)
        assertEquals("""{"enabled":false}""", changes.last())
    }

    private fun brakeUnderAReadThatHangs() {
        mayAnswer.countDown()
        until(BRAKE)
        compose.onNodeWithText(BRAKE).performClick()
        until("Slået fra — intet tool kan køre")
        gone(WAITING)
        gone(BRAKE) // the rig itself has said it
    }

    private fun theOldAnswerChangesNothing() {
        mayRead.countDown()
        compose.waitForIdle()
        Thread.sleep(300)
        compose.waitForIdle()
        assertTrue(shown("Slået fra — intet tool kan køre"))
    }

    @Test
    fun theBrakeIsThereBeforeTheRigHasSaidAnything() {
        slowReads = true
        start()
        more("Værktøjer på riggen")
        until("Henter…")
        brakeUnderAReadThatHangs()
        theOldAnswerChangesNothing()
        assertEquals(1, changes.size)
    }

    /** What was known says "off", but someone else has turned them on again. */
    @Test
    fun theBrakeIsThereWhenTheLastKnownIsOff() {
        mayAnswer.countDown()
        toolsOn = false
        start()
        openTools()
        gone(WAITING)
        compose.onNodeWithText("Luk").performClick()
        gone("Tool-laget på riggen")
        toolsOn = true
        slowReads = true
        openTools()
        assertTrue("it is marked as old", shown(WAITING))
        brakeUnderAReadThatHangs()
        theOldAnswerChangesNothing()
    }

    @Test
    fun theBrakeIsThereWhileALostChangeIsLookedInto() {
        changeFails = true
        changeIsLost = true
        mayAnswer.countDown()
        start()
        openTools()
        gone(WAITING)
        slowReads = true
        compose.onNodeWithText(BRAKE).performClick()
        compose.waitUntil("the first is lost", 10_000) { shown(WAITING) && changes.size == 1 }
        changeFails = false
        changeIsLost = false
        compose.waitUntil("it can be pulled again", 10_000) {
            compose.onAllNodes(hasText(BRAKE) and isEnabled()).fetchSemanticsNodes().isNotEmpty()
        }
        brakeUnderAReadThatHangs()
        theOldAnswerChangesNothing()
        assertEquals(2, changes.size)
    }

    /** P2.1a: another rig is looked at while the change is on its way to the first. */
    @Test
    fun eachRigHasItsOwnBrake() {
        val other = MockWebServer()
        other.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest) =
                MockResponse().setBody("""{"enabled":true,"tools":[{"name":"den-andens","risk":"read","description":"d","enabled":true}]}""")
        }
        other.start()
        try {
            start()
            openTools()
            pullTheBrake()
            val before = reads.get()
            val a = dk.ternedal.modelrig.logic.RigTools.of(store.baseUrl!!, "token")
            val b = dk.ternedal.modelrig.logic.RigTools.of(other.url("/").toString(), "token")
            compose.runOnUiThread { b.open() }
            compose.waitUntil("the other rig answers", 10_000) { org.robolectric.Shadows.shadowOf(android.os.Looper.getMainLooper()).idle(); b.confirmed }
            assertEquals("den-andens", b.registry!!.tools.single().name)
            openTools() // and back to the first
            assertTrue(a.changing)
            assertTrue(shown(WAITING))
            assertEquals("nothing is read under the change", before, reads.get())
            mayAnswer.countDown()
            until("Slået fra — intet tool kan køre")
            assertFalse(a.registry!!.enabled)
            assertTrue("the other one is not touched", b.registry!!.enabled)
        } finally {
            other.shutdown()
        }
    }

    // P2.2

    private fun askForAnUpdate() {
        menu("Indstillinger")
        until("Søg efter opdatering")
        compose.onNodeWithText("Søg efter opdatering").performScrollTo().performClick()
        until(START)
        compose.waitUntil("it has looked", 10_000) { updates.get() > 0 }
        compose.waitForIdle()
    }

    @Test
    fun oneLookWhenItWasDueAnyway() {
        start()
        store.lastUpdateCheckAt = 0
        askForAnUpdate()
        menu("Modeller"); back(); until(START)
        assertEquals(1, updates.get())
    }

    @Test
    fun oneLookForEachTimeItIsAskedFor() {
        start()
        assertEquals("not due", 0, updates.get())
        askForAnUpdate()
        assertEquals(1, updates.get())
        askForAnUpdate()
        compose.waitUntil("and again", 10_000) { updates.get() == 2 }
    }

    // U4-P4b

    @Test
    fun theBubbleSaysWhoAnswered() {
        mayAnswer.countDown()
        start()
        write("Hvem er du?")
        send()
        until("Her er det.")
        assertFalse("the rig named nobody", compose.onAllNodesWithText("Søs", substring = true).fetchSemanticsNodes().isNotEmpty())
        person = true
        write("Og nu?")
        send()
        until("◈ Søs · person-r0003")
        compose.onNodeWithText("RAG").performClick()
        until("RAG · Til")
        write("Hvad står der?")
        send()
        until("Fra dokumentet.")
        compose.waitUntil("she is named there too", 10_000) { compose.onAllNodesWithText("◈ Søs · person-r0003").fetchSemanticsNodes().size == 2 }
    }

    /** P2.1 on #2827: an older rig names the chosen person on the cloud's answer too. */
    @Test
    fun theCloudsAnswerWithToolsIsNotHers() {
        store.toolsMode = true
        start()
        origin = "cloud"
        write("Første")
        send()
        until("Fra cloud.")
        compose.waitForIdle()
        assertFalse(compose.onAllNodesWithText("Søs", substring = true).fetchSemanticsNodes().isNotEmpty())
        origin = "local"
        write("Tredje")
        send()
        until("Fra local.")
        until("◈ Søs · person-r0003")
    }

    /** The arrow was only drawn for answers that had not failed, which are the ones without it. */
    @Test
    fun aFailedAnswerCanBeTriedAgain() {
        person = true
        chatFails = true
        mayAnswer.countDown()
        start()
        write("Hvem er du?")
        send()
        val again = hasContentDescription("Genkør")
        compose.waitUntil("it can be tried again", 10_000) { compose.onAllNodes(again).fetchSemanticsNodes().isNotEmpty() }
        assertTrue("nothing to copy", compose.onAllNodes(hasContentDescription("Kopiér svar")).fetchSemanticsNodes().isEmpty())
        chatFails = false
        compose.onNode(again).performClick()
        until("Her er det.")
        until("◈ Søs · person-r0003")
        assertEquals("asked once", 1, compose.onAllNodesWithText("Hvem er du?").fetchSemanticsNodes().size - 1) // and the title
        assertTrue("answered now", compose.onAllNodes(again).fetchSemanticsNodes().isEmpty())
    }

    /**
     * P2.2 on #2827: answers are saved after what is already there, so only the last question can be
     * tried again. What is on screen, what is saved and what the next turn sends are then the same.
     */
    @Test
    fun onlyTheLastQuestionCanBeTriedAgain() {
        mayAnswer.countDown()
        start()
        val again = hasContentDescription("Genkør")
        fun arrows() = compose.onAllNodes(again).fetchSemanticsNodes().size
        fun answers(n: Int) = compose.waitUntil("$n answers", 10_000) {
            compose.onAllNodesWithText("Her er det.").fetchSemanticsNodes().size == n && compose.onAllNodes(hasContentDescription("Send")).fetchSemanticsNodes().size == 1
        }
        chatFails = true
        write("A")
        send()
        compose.waitUntil("A can be tried again", 10_000) { arrows() == 1 }
        chatFails = false
        write("B")
        send()
        answers(1)
        assertEquals("A is not the last one any more", 0, arrows())
        chatFails = true
        write("C")
        send()
        compose.waitUntil("C can be tried again", 10_000) { arrows() == 1 }
        chatFails = false
        compose.onNode(again).performClick()
        answers(2)
        val db = ChatDb(context)
        val saved = db.loadMessagesWithMedia(db.latestConversationId()!!).map { it.content }
        assertEquals(listOf("A", "B", "Her er det.", "C", "Her er det."), saved)
        write("D")
        send()
        answers(3)
        val sent = org.json.JSONObject(lastChat).getJSONArray("messages")
        val said = (0 until sent.length()).map { sent.getJSONObject(it) }.filter { it.getString("role") != "system" }.map { it.getString("content") }
        assertEquals(saved + "D", said)
    }

    // P2.3

    private fun write(text: String) { compose.onNode(hasSetTextAction()).performTextInput(text) }

    @Test
    fun theDraftAndItsDocumentsSurviveTheSettings() {
        val db = ChatDb(context)
        val id = db.newConversation("rig", "m", "Ferie")
        db.addMessage(id, "user", "Hvor går turen hen?")
        start("Hvor går turen hen?")
        compose.onNodeWithText("RAG").performClick() // the conversation is saved as plain rig chat
        until("RAG · Til")
        write("Hvad står der i")

        menu("Indstillinger")
        until("Til chat →")
        flip("Dokumentuddrag må sendes til cloud")
        assertTrue(store.allowRagCloud)
        back()

        until("Hvor går turen hen?")
        compose.waitForIdle()
        assertTrue("the draft is there", shown("Hvad står der i"))
        assertTrue("and so are its documents", shown("RAG · Til"))
    }

    @Test
    fun anotherConversationDoesNotGetThem() {
        val db = ChatDb(context)
        for (title in listOf("Gammel", "Ferie")) {
            val id = db.newConversation("rig", "m", title)
            db.addMessage(id, "user", "Om $title")
            db.writableDatabase.execSQL("UPDATE conversation SET updated_at=? WHERE id=?", arrayOf<Any>(id, id))
        }
        start("Om Ferie")
        compose.onNodeWithText("RAG").performClick()
        write("Kun til ferien")
        menu("Samtaler")
        until("Gammel")
        compose.onNodeWithText("Gammel").performClick()
        until("Om Gammel")
        assertFalse(shown("Kun til ferien"))
        assertFalse(shown("RAG · Til"))
    }

    private fun conversation(source: String, title: String, at: Long): Long {
        val db = ChatDb(context)
        val id = db.newConversation(source, "m", title)
        db.addMessage(id, "user", "Om $title")
        db.writableDatabase.execSQL("UPDATE conversation SET updated_at=? WHERE id=?", arrayOf<Any>(at, id))
        return id
    }

    /** P2.3a: a new one in the chat is another conversation too. */
    @Test
    fun aNewConversationDoesNotGetThem() {
        conversation("rig", "Ferie", 1)
        start("Om Ferie")
        compose.onNodeWithText("RAG").performClick()
        write("Kun til ferien")
        more("Ny samtale")
        until(START)
        assertFalse(shown("Kun til ferien"))
        assertFalse(shown("RAG · Til"))
        menu("Modeller"); back(); until(START)
        assertFalse(shown("Kun til ferien"))
        // Nothing is left by asking for a new one in a new one.
        write("Et nyt spørgsmål")
        more("Ny samtale")
        compose.waitForIdle()
        assertTrue(shown("Et nyt spørgsmål"))
    }

    private fun send() = compose.onNodeWithContentDescription("Send").performClick()

    /** P2.3b: written to the rig, and the rig is gone. Nothing was chosen, so nothing is sent. */
    @Test
    fun aDraftForTheRigIsNotSentToTheCloudUnasked() {
        start()
        write("Kun til riggen")
        menu("Indstillinger")
        until("Til chat →")
        compose.onNodeWithText("Afbryd").performScrollTo().performClick()
        compose.waitForIdle()
        back()
        until(START)
        assertTrue(shown("Kun til riggen"))
        send()
        until("Kladden var til din rig")
        compose.onNodeWithText("Behold kladden").performClick()
        gone("Kladden var til din rig")
        assertTrue("it is still a draft", shown("Kun til riggen"))
        assertTrue("and the start screen is still there", shown(START))
        send()
        until("Kladden var til din rig") // and it is asked every time
    }

    @Test
    fun norOneForTheCloudToTheRig() {
        store.chatMode = "cloud"
        start()
        write("Kun til cloud")
        menu("Indstillinger")
        until("Til chat →")
        compose.onNodeWithText("Ollama Cloud").performScrollTo().performClick()
        until("Ryd")
        compose.onNodeWithText("Ryd").performScrollTo().performClick()
        compose.waitForIdle()
        back()
        until(START)
        send()
        until("Kladden var til cloud")
    }

    private fun queue() = dk.ternedal.modelrig.data.OfflineQueue(context.getSharedPreferences("kaliv_queue", Context.MODE_PRIVATE))

    /** Nor into the queue for a rig that is away: what is queued is sent without a question. */
    @Test
    fun aHeldDraftIsNotQueuedUnasked() {
        rigIsUp = false
        queue().add("Fra i går", System.currentTimeMillis())
        store.chatMode = "cloud"
        start()
        compose.onNodeWithText("Send nu").assertIsNotEnabled() // for the rig, and the cloud is chosen
        write("Kun til cloud")
        menu("Indstillinger")
        until("Til chat →")
        compose.onNodeWithText("Ollama Cloud").performScrollTo().performClick()
        until("Ryd")
        compose.onNodeWithText("Ryd").performScrollTo().performClick()
        compose.waitForIdle()
        back()
        compose.waitUntil("the rig is seen to be away", 10_000) { shown("Din rig svarer ikke") }
        send()
        until("Kladden var til cloud")
        compose.onNodeWithText("Behold kladden").performClick()
        gone("Kladden var til cloud")
        assertEquals(listOf("Fra i går"), queue().all().map { it.text })
        assertTrue(shown("Kun til cloud"))

        // The one that was queued already goes as itself, when the rig is back.
        mayAnswer.countDown()
        rigIsUp = true
        compose.onNodeWithText("Prøv nu").performClick()
        compose.waitUntil("the rig is back", 10_000) {
            compose.onAllNodes(hasText("Send nu") and isEnabled()).fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithText("Send nu").performClick()
        compose.waitUntil("the rig is asked", 10_000) { asked.get() == 1 }
        compose.waitForIdle()
        val sent = org.json.JSONObject(lastChat).getJSONArray("messages")
        assertEquals("its own words, and not the draft's", "Fra i går", sent.getJSONObject(sent.length() - 1).getString("content"))
        assertFalse(lastChat, lastChat.contains("Kun til cloud"))
        assertFalse(shown("Kladden var til cloud"))
        assertTrue("the draft is where it was", shown("Kun til cloud"))
    }

    /** Taken out of the queue to be changed: it was still written for the rig. */
    @Test
    fun aQueuedMessageEditedUnderTheCloudIsHeld() {
        queue().add("Fra i går", System.currentTimeMillis())
        store.chatMode = "cloud"
        start()
        compose.onNodeWithText("Rediger").performClick()
        compose.waitUntil("it is out of the queue", 10_000) { compose.waitForIdle(); queue().all().isEmpty() }
        assertTrue("and in the field", shown("Fra i går"))
        send()
        until("Kladden var til din rig")
        compose.onNodeWithText("Behold kladden").performClick()
        gone("Kladden var til din rig")
        assertTrue(shown("Fra i går"))
        assertTrue("nothing was sent", shown(START))
    }

    @Test
    fun aHeldDraftIsQueuedWhenItIsSaidSo() {
        rigIsUp = false
        store.chatMode = "cloud"
        start()
        write("Så til riggen")
        assertTrue(store.clearCloud())
        menu("Modeller"); back()
        compose.waitUntil("the rig is seen to be away", 10_000) { shown("Din rig svarer ikke") }
        send()
        until("Kladden var til cloud")
        compose.onNodeWithText("Send til riggen").performClick()
        compose.waitUntil("queued", 10_000) { queue().all().map { it.text } == listOf("Så til riggen") }
        assertEquals(0, asked.get())
    }

    private fun inModels(name: String, action: String) {
        menu("Modeller")
        until(name)
        compose.onNodeWithText(name).performTouchInput { longClick() }
        until(action)
        compose.onNodeWithText(action).performClick()
        compose.waitForIdle()
        back()
    }

    /** P2.3c: the conversation has "m", and the standard is chosen for it although it is the standard. */
    @Test
    fun theStandardCanBeChosenForAConversationWithAnother() {
        store.model = "standard"
        conversation("rig", "Ferie", 1)
        start("Om Ferie")
        until("m")
        inModels("standard", "Brug i den åbne samtale")
        until("Om Ferie")
        until("standard")
        mayAnswer.countDown()
        write("Med hvilken?")
        send()
        compose.waitUntil("the rig is asked", 10_000) { asked.get() == 1 }
        assertEquals("standard", org.json.JSONObject(lastChat).getString("model"))
    }

    /** The same, chosen while the conversation was still being read. */
    @Test
    fun aChoiceMadeBeforeTheConversationWasReadCounts() {
        store.model = "standard"
        conversation("rig", "Ferie", 1)
        val mayOpen = CountDownLatch(1)
        LocalSave.cards.add { mayOpen.await(30, TimeUnit.SECONDS); LocalSave.Outcome.STORED }
        try {
            app = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_MAIN)).setup()
            compose.waitUntil("the chat", 10_000) {
                compose.onAllNodes(hasContentDescription("Åbn menu")).fetchSemanticsNodes().isNotEmpty()
            }
            inModels("standard", "Brug i den åbne samtale")
            menu("Modeller"); back() // through the chat once more, still not read
            assertFalse(shown("Om Ferie"))
        } finally {
            mayOpen.countDown()
        }
        until("Om Ferie")
        compose.waitForIdle()
        assertTrue(shown("standard"))
        assertFalse(shown("m"))
    }

    /** "Fortsæt" takes the draft along (#2788), and asks when that conversation has another source. */
    @Test
    fun continuingWithAnotherSourceAsks() {
        conversation("cloud", "I skyen", 1)
        conversation("rig", "Ferie", 2)
        start("Om Ferie")
        more("Ny samtale")
        until("Fortsæt")
        write("Skrevet til riggen")
        compose.onNodeWithText("Ferie", substring = true).performClick()
        until("Om Ferie")
        assertTrue(shown("Skrevet til riggen"))
        ChatDb(context).writableDatabase.execSQL("UPDATE conversation SET updated_at=3 WHERE title='I skyen'")
        more("Ny samtale")
        until("Fortsæt")
        write("Også til riggen")
        compose.onNodeWithText("I skyen", substring = true).performClick()
        until("Om I skyen")
        assertTrue(shown("Også til riggen"))
        send()
        until("Kladden var til din rig")
    }

    /** P2.1 under the running turn: the chat is not taken down, and the turn is not lost. */
    @Test
    fun theChoicesCanBeChangedWhileAnAnswerIsOnItsWay() {
        start()
        write("Et langsomt svar")
        send()
        compose.waitUntil("the rig is asked", 10_000) { asked.get() == 1 }
        more("Hvad cloud må")
        until("Stemmesvar fra cloud")
        flip("Stemmesvar fra cloud")
        flip("Dokumentuddrag må sendes til cloud")
        compose.onNodeWithText("Luk").performClick()
        gone("Luk")
        mayAnswer.countDown()
        compose.waitUntil("the answer comes to where it was asked for", 10_000) {
            compose.onAllNodesWithText("Her er det.", substring = true).fetchSemanticsNodes().isNotEmpty()
        }
        assertEquals(listOf(true, true), listOf(store.voiceUsesCloud, store.allowRagCloud))
        more("Kapaciteter")
        compose.waitUntil("the chat itself has the new voice choice", 10_000) {
            compose.onAllNodes(isToggleable() and androidx.compose.ui.test.isOn()).fetchSemanticsNodes().isNotEmpty()
        }
    }

    @Test
    fun theCloudChoicesAreAlsoInTheChat() {
        start()
        write("Mens jeg venter")
        more("Hvad cloud må")
        until("Brug cloud, når riggen er nede")
        flip("Brug cloud, når riggen er nede")
        assertTrue(store.autoCloudFallback)
        compose.onNodeWithText("Luk").performClick()
        gone("Luk")
        assertTrue(shown("Mens jeg venter"))
        compose.onNodeWithContentDescription("Åbn menu").performClick()
        until("Handlingslog")
        until("Kan skifte til cloud, hvis riggen ikke svarer")
    }

    // The menu, shut in the other two ways

    private fun shutAndOpenAgain(shut: () -> Unit) {
        start()
        compose.onNodeWithContentDescription("Åbn menu").performClick()
        until("Handlingslog")
        compose.waitForIdle()
        shut()
        gone("Handlingslog")
        assertTrue("nothing of a shut menu is left for TalkBack", compose.onAllNodes(MENU).fetchSemanticsNodes().isEmpty())
        compose.onNodeWithContentDescription("Åbn menu").performClick()
        until("Handlingslog")
    }

    @Test
    fun swipedShut() = shutAndOpenAgain { compose.onNode(MENU).performTouchInput { swipeLeft() } }

    @Test
    fun tappedShutBesideIt() = shutAndOpenAgain {
        compose.onNode(MENU).performTouchInput { click(Offset(right + 60f, centerY)) }
    }

    private companion object {
        const val START = "Hvad kan jeg hjælpe med?"
        const val UNCONFIRMED = "Sidst kendt. Riggen har ikke bekræftet det."
        const val WAITING = "Sidst kendt. Venter på riggen…"
        const val BRAKE = "Slå alle værktøjer fra"
        val MENU = SemanticsMatcher.expectValue(SemanticsProperties.PaneTitle, "Menu")
    }
}
