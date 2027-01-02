package dk.ternedal.modelrig.ui

import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.hasAnyAncestor
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.data.FakeKeystore
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.ui.chat.Panes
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
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** U5-V7c: the tablet of the approved design, in the app itself. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w1280dp-h800dp-land-hdpi")
class TabletPanesTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    private val context: Context = ApplicationProvider.getApplicationContext()
    private val rig = MockWebServer()
    private val mayAnswer = CountDownLatch(1)
    private lateinit var app: ActivityController<MainActivity>

    @Before
    fun paired() {
        rig.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse = when (request.path) {
                "/healthz" -> MockResponse().setBody("{}")
                "/api/v1/chat" -> {
                    mayAnswer.await(20, TimeUnit.SECONDS)
                    MockResponse().setBody("""{"message":{"role":"assistant","content":"Klokken otte."},"done":true}""" + "\n")
                }
                else -> MockResponse().setResponseCode(404)
            }
        }
        rig.start()
        FakeKeystore.install()
        context.deleteDatabase("modelrig.db")
        TokenStore(context).apply {
            onboardingSeen = true
            lastUpdateCheckAt = System.currentTimeMillis()
            chatMode = "rig"
            assertTrue(saveRigConnection(rig.url("/").toString().trimEnd('/'), "token"))
        }
        conversation("Brygning", "Hvor varmt?", 1)
        conversation("Ferie", "Hvor går turen hen?", 2)
    }

    @After
    fun close() {
        mayAnswer.countDown()
        if (::app.isInitialized) app.pause().stop().destroy()
        rig.shutdown()
        FakeKeystore.remove()
        context.deleteDatabase("modelrig.db")
    }

    private fun conversation(title: String, question: String, at: Long): Long {
        val db = ChatDb(context)
        val id = db.newConversation("rig", "m", title)
        db.addMessage(id, "user", question)
        db.addMessage(id, "assistant", "Svar om $title.")
        db.writableDatabase.execSQL("UPDATE conversation SET updated_at=? WHERE id=?", arrayOf<Any>(at, id))
        return id
    }

    private fun count(text: String) = compose.onAllNodesWithText(text).fetchSemanticsNodes().size
    private fun has(description: String) = compose.onAllNodes(hasContentDescription(description)).fetchSemanticsNodes().isNotEmpty()
    private fun until(what: String, ok: () -> Boolean) = compose.waitUntil(what, 10_000) { ok() }
    private fun back() { compose.runOnUiThread { app.get().onBackPressedDispatcher.onBackPressed() }; compose.waitForIdle() }

    /** The question is only in the chat; the list shows the last line, which is the answer. */
    private fun chatIs(question: String) = until("the chat is \"$question\"") { count(question) == 1 }

    /** In the list itself, once it is read: the open one's title is in the chat's bar too. */
    private fun choose(title: String) {
        val row = hasText(title) and hasAnyAncestor(SemanticsMatcher.expectValue(SemanticsProperties.PaneTitle, "Samtaler"))
        until("$title is in the list") { compose.onAllNodes(row).fetchSemanticsNodes().size == 1 }
        compose.onNode(row).performClick()
    }

    private fun open() {
        app = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_MAIN)).setup()
        chatIs("Hvor går turen hen?")
        compose.waitForIdle()
    }

    private fun turn(widthDp: Int, heightDp: Int) {
        app.configurationChange(
            Configuration(app.get().resources.configuration).apply {
                orientation = if (widthDp > heightDp) Configuration.ORIENTATION_LANDSCAPE else Configuration.ORIENTATION_PORTRAIT
                screenWidthDp = widthDp
                screenHeightDp = heightDp
            },
        )
        compose.waitForIdle()
    }

    private val list get() = has("Ny samtale")

    @Test
    fun whoGetsWhat() {
        assertEquals(Panes.THREE, Panes.of(1280, 800, 1f))
        assertEquals(Panes.RAIL, Panes.of(800, 1280, 1f))
        assertEquals("a phone", Panes.ONE, Panes.of(411, 891, 1f))
        assertEquals("a phone on its side", Panes.ONE, Panes.of(891, 411, 1f))
        assertEquals("half a tablet", Panes.ONE, Panes.of(560, 800, 1f))
        assertEquals("with large text", Panes.ONE, Panes.of(1280, 800, 2f))
    }

    @Test
    fun onItsSideItHasAllThree() {
        open()
        assertTrue("the list", list)
        until("both are in it") { count("Brygning") == 1 }
        for (place in listOf("Dokumenter", "Opgaver", "Planer", "Modeller", "Rig-status", "Mere")) assertEquals(place, 1, count(place))
        assertFalse("no button for what is there", has("Åbn menu") || has("Vis samtaler"))

        choose("Brygning")
        chatIs("Hvor varmt?")
        assertEquals("the other one is gone from the chat", 0, count("Hvor går turen hen?"))
        assertTrue("and the list is still there", list)
    }

    @Test
    fun theDraftStaysWithItsConversation() {
        open()
        compose.onAllNodes(hasSetTextAction()).onLast().performTextInput("Kun til ferien")
        choose("Brygning")
        chatIs("Hvor varmt?")
        assertEquals(0, count("Kun til ferien"))
    }

    @Test
    fun theOpenOneIsReadAgainAndKeepsTheDraft() {
        open()
        compose.onNodeWithText("RAG").performClick() // the conversation is saved as plain rig chat
        until("RAG is on") { count("RAG · Til") == 1 }
        compose.onAllNodes(hasSetTextAction()).onLast().performTextInput("Mit udkast")
        val db = ChatDb(context)
        db.addMessage(db.latestConversationId()!!, "user", "Skrevet på telefonen")
        db.addMessage(db.latestConversationId()!!, "assistant", "Svaret på den") // the line in the list
        choose("Ferie")
        chatIs("Skrevet på telefonen")
        assertEquals(1, count("Mit udkast"))
        assertEquals("and how it was to be sent", 1, count("RAG · Til"))
    }

    @Test
    fun turnedWhileAnAnswerIsOnItsWay() {
        open()
        compose.onAllNodes(hasSetTextAction()).onLast().performTextInput("Hvornår?")
        compose.onNodeWithContentDescription("Send").performClick()
        until("it is asked") { count("Hvornår?") >= 1 } // in the list too: it is the last line so far

        turn(800, 1280)
        assertFalse("the list is folded", list)
        assertEquals("the rail stays", 1, count("Mere"))
        mayAnswer.countDown()
        until("the answer comes") { compose.onAllNodesWithText("Klokken otte.", substring = true).fetchSemanticsNodes().isNotEmpty() }

        turn(1280, 800)
        assertTrue("and the list is back", list)
    }

    @Test
    fun uprightTheListComesOverTheChat() {
        open()
        turn(800, 1280)
        compose.onNodeWithContentDescription("Vis samtaler").performClick()
        until("the list") { list }
        until("both are in it") { count("Brygning") == 1 }
        assertEquals("what is under it is not read aloud", 0, count("Hvor går turen hen?"))
        back()
        assertFalse(list)
        assertFalse(app.get().isFinishing)
        chatIs("Hvor går turen hen?")

        compose.onNodeWithText("Samtaler").performClick() // the rail does the same
        until("both are in it") { count("Brygning") == 1 }
        choose("Brygning")
        chatIs("Hvor varmt?")
        assertFalse("it folds when one is chosen", list)
    }

    @Test
    fun aNewOneIsStartedFromTheList() {
        open()
        compose.onNodeWithContentDescription("Ny samtale").performClick()
        until("an empty chat") { count("Hvad kan jeg hjælpe med?") == 1 }
        compose.onAllNodes(hasSetTextAction()).onLast().performTextInput("Et nyt spørgsmål")
        compose.onNodeWithContentDescription("Ny samtale").performClick()
        compose.waitForIdle()
        assertEquals("it was new already", 1, count("Et nyt spørgsmål"))
    }

    @Test
    fun theRestIsBehindMere() {
        open()
        compose.onNodeWithText("Mere").performClick()
        until("the menu") { count("Handlingslog") == 1 }
        assertEquals(1, count("Hukommelse"))
        compose.onNode(hasText("Indstillinger")).performClick()
        until("the settings") { count("Til chat →") == 1 }
        back()
        chatIs("Hvor går turen hen?")
        assertTrue(list)
    }
}
