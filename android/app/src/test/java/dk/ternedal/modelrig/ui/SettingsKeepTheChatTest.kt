package dk.ternedal.modelrig.ui

import android.content.Context
import android.content.Intent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assertIsOff
import androidx.compose.ui.test.click
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isToggleable
import androidx.compose.ui.test.junit4.createEmptyComposeRule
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
    private val mayAnswer = CountDownLatch(1)
    @Volatile private var toolsOn = true
    @Volatile private var changeFails = false

    private fun tools() = MockResponse().setBody("""{"enabled":$toolsOn,"tools":[{"name":"notes","risk":"read","description":"d","enabled":true}]}""")

    @Before
    fun setUp() {
        rig.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse = when (request.path) {
                "/api/v1/tools" -> tools().also { reads.incrementAndGet() }
                "/api/v1/tools/enabled" -> {
                    changes += request.body.readUtf8()
                    mayAnswer.await(20, TimeUnit.SECONDS)
                    toolsOn = false // the rig did it, also when its answer is lost
                    if (changeFails) MockResponse().setResponseCode(502) else tools()
                }
                "/api/v1/rag/sources" -> MockResponse().setBody("""{"sources":["Brygning.pdf"]}""")
                else -> MockResponse().setResponseCode(404)
            }
        }
        rig.start()
        UpdateChecker.ask = { updates.incrementAndGet(); dk.ternedal.modelrig.BuildConfig.VERSION_NAME }
        FakeKeystore.install()
        context.deleteDatabase("modelrig.db")
        store.onboardingSeen = true
        store.lastUpdateCheckAt = System.currentTimeMillis()
        assertTrue(store.saveRigConnection(rig.url("/").toString().trimEnd('/'), "token"))
        assertTrue(store.saveCloudConfiguration("key", "m"))
        store.chatMode = "rig" // saving a cloud key chooses the cloud
    }

    @After
    fun tearDown() {
        mayAnswer.countDown()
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
        const val WAITING = "Venter på riggen…"
        val MENU = SemanticsMatcher.expectValue(SemanticsProperties.PaneTitle, "Menu")
    }
}
