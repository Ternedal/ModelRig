package dk.ternedal.modelrig.ui

import android.Manifest
import android.app.Application
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.SemanticsNodeInteraction
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.core.graphics.Insets
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.data.FakeKeystore
import dk.ternedal.modelrig.data.OfflineQueue
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.logic.LocalSave
import java.util.concurrent.CountDownLatch
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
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
import org.robolectric.annotation.GraphicsMode

/**
 * Review 6565721255 on #2788, in the real app: presses that follow each other in one step of the UI
 * thread, before anything is drawn again. The handlers are fetched first and called back to back,
 * so what is called is what the old screen had.
 *
 * "Tom" is open and empty; "Ferie" is what the start screen offers.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w411dp-h914dp-port-420dpi")
class ContinueRaceTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    private val context: Context = ApplicationProvider.getApplicationContext()
    private val rig = MockWebServer()
    private val held = CountDownLatch(1)
    private lateinit var db: ChatDb
    private var app: ActivityController<MainActivity>? = null
    private var older = 0L
    private var offered = 0L
    private var open = 0L

    @Before
    fun setUp() {
        rig.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest) =
                if (request.path == "/healthz") MockResponse().setBody("ok") else MockResponse().setResponseCode(404)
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
        db = ChatDb(context)
        older = conversation("Gammel", 1, "Hvad koster en cykel?")
        offered = conversation("Ferie", 2, "Hvor går turen hen?")
        open = conversation("Tom", 3)
    }

    @After
    fun close() {
        held.countDown()
        try {
            app?.pause()?.stop()?.destroy()
        } finally {
            db.close()
            FakeKeystore.remove()
            queue().clear()
            context.deleteDatabase("modelrig.db")
            rig.shutdown()
        }
    }

    private fun queue() = OfflineQueue(context.getSharedPreferences("kaliv_queue", Context.MODE_PRIVATE))

    private fun conversation(title: String, at: Long, vararg lines: String): Long {
        val id = db.newConversation("rig", "m", title)
        lines.forEach { db.addMessage(id, "user", it) }
        db.writableDatabase.execSQL("UPDATE conversation SET updated_at=? WHERE id=?", arrayOf<Any>(at, id))
        return id
    }

    private fun shown(text: String) = compose.onAllNodesWithText(text, substring = true).fetchSemanticsNodes().size

    private fun start(draft: String? = "Og hvornår") {
        app = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_MAIN)).setup()
        compose.waitUntil("offered", 10_000) { shown("Ferie") == 1 }
        draft?.let { compose.onNode(hasSetTextAction()).performTextInput(it) }
        compose.waitForIdle()
    }

    private fun press(node: SemanticsNodeInteraction): () -> Boolean =
        node.fetchSemanticsNode().config[SemanticsActions.OnClick].action!!

    private fun card() = press(compose.onNodeWithText("Ferie", substring = true))

    private fun sendButton() = press(compose.onNodeWithContentDescription("Send"))

    private fun inOneStep(vararg steps: () -> Unit) {
        compose.runOnUiThread { steps.forEach { it() } }
        compose.waitForIdle()
    }

    private fun stored() = db.listConversations().associate { it.title to db.loadMessages(it.id).map { m -> m.second } }

    private val untouched = mapOf(
        "Tom" to emptyList(), "Ferie" to listOf("Hvor går turen hen?"), "Gammel" to listOf("Hvad koster en cykel?"),
    )

    /** Opening waits for the lines a card leaves, so one that is not saved yet keeps it waiting. */
    private fun holdTheOpening() {
        LocalSave.cards.add { held.await(); LocalSave.Outcome.STORED }
    }

    private fun waitUntilOpen() = compose.waitUntil("Ferie is open", 10_000) { shown("Hvor går turen hen?") == 1 }

    @Test
    fun aSendRightAfterWaitsForTheChosenConversation() {
        start()
        attachPicture()
        holdTheOpening()
        val send = sendButton()
        val goOn = card()
        inOneStep({ goOn() }, { send() })
        inOneStep({ send() }) // drawn again, and still being opened
        assertEquals("no turn while it is being opened", untouched, stored())
        assertEquals("the draft", 1, shown("Og hvornår"))
        assertEquals("the picture", 1, shown("Billede vedhæftet"))

        held.countDown()
        waitUntilOpen()
        assertEquals("nothing is sent by itself", untouched, stored())
        assertEquals("the draft", 1, shown("Og hvornår"))
        assertEquals("the picture", 1, shown("Billede vedhæftet"))

        inOneStep({ sendButton()() })
        compose.waitUntil("sent in the chosen one", 10_000) { "Og hvornår" in stored().getValue("Ferie") }
        assertEquals(emptyList<String>(), stored()["Tom"])
        assertEquals(untouched.keys, stored().keys)
    }

    private fun attachPicture() {
        val uri = Uri.parse("content://test/picture")
        shadowOf(context.contentResolver).registerInputStream(uri, byteArrayOf(1, 2, 3).inputStream())
        inOneStep({ press(compose.onNodeWithContentDescription("Vedhæft"))() })
        val activity = shadowOf(app!!.get())
        val asked = activity.nextStartedActivityForResult
        compose.runOnUiThread { activity.receiveResult(asked.intent, android.app.Activity.RESULT_OK, Intent().setData(uri)) }
        compose.waitUntil("attached", 10_000) { shown("Billede vedhæftet") == 1 }
    }

    @Test
    fun aQueuedMessageRightAfterStaysInTheQueue() {
        queue().add("Fra køen", 1)
        start()
        holdTheOpening()
        val queued = press(compose.onNodeWithText("Send nu"))
        val goOn = card()
        inOneStep({ goOn() }, { queued() })
        held.countDown()
        waitUntilOpen()
        assertEquals(untouched, stored())
        assertEquals(listOf("Fra køen"), queue().all().map { it.text })
        assertEquals("the draft", 1, shown("Og hvornår"))
    }

    @Test
    fun theMicrophoneRightAfterStaysOff() {
        start()
        holdTheOpening()
        val microphone = press(compose.onNodeWithContentDescription("Stemme"))
        val goOn = card()
        inOneStep({ goOn() }, { microphone() })
        assertEquals("not listening", 0, shown("Lytter"))
        held.countDown()
        waitUntilOpen()
        assertEquals("nor afterwards", 0, shown("Lytter"))
        assertEquals(untouched, stored())
    }

    @Test
    fun aTurnThatHasBegunIsNotLeft() {
        start()
        val send = sendButton()
        val goOn = card()
        inOneStep({ send() }, { goOn() })
        compose.waitUntil("sent where it was written", 10_000) { "Og hvornår" in stored().getValue("Tom") }
        compose.waitForIdle()
        assertEquals("not opened", 0, shown("Hvor går turen hen?"))
        assertEquals(untouched["Ferie"], stored()["Ferie"])
    }

    @Test
    fun aRecordingThatHasBegunIsNotLeft() {
        start()
        val microphone = press(compose.onNodeWithContentDescription("Stemme"))
        val goOn = card()
        inOneStep({ microphone() }, { goOn() })
        compose.waitUntil("listening", 10_000) { shown("Lytter") >= 1 }
        assertEquals("not opened", 0, shown("Hvor går turen hen?"))
    }

    /** The card said "Ferie"; it is gone, renamed or closed at the rig when the press comes. */
    private fun isNotOpenedAfter(change: () -> Unit, next: String) {
        start()
        val goOn = card()
        inOneStep({ change() }, { goOn() })
        compose.waitUntil("$next is offered instead", 10_000) { shown(next) == 1 }
        assertEquals("the start screen stays", 1, shown("Hvad kan jeg hjælpe med?"))
        assertEquals("nothing was opened", 0, shown("Hvor går turen hen?") + shown("Hvad koster en cykel?"))
        assertEquals("no error either", 0, shown(dk.ternedal.modelrig.logic.ConversationOpen.FAILED_TEXT))
        assertEquals("the draft", 1, shown("Og hvornår"))
        inOneStep({ sendButton()() })
        compose.waitUntil("the chat is not left closed", 10_000) { "Og hvornår" in stored().getValue("Tom") }
    }

    @Test
    fun aDeletedOneIsNotOpenedNorReplaced() = isNotOpenedAfter({ db.deleteConversation(offered) }, "Gammel")

    @Test
    fun aRenamedOneIsNotOpenedUnderItsOldName() = isNotOpenedAfter({ db.renameConversation(offered, "Sommerhus") }, "Sommerhus")

    @Test
    fun oneDeletedOnTheRigIsNotOpenedNorReplaced() = isNotOpenedAfter({
        db.writableDatabase.execSQL("UPDATE conversation SET rig_key='rig' WHERE id=?", arrayOf<Any>(offered))
        assertTrue(db.markRigDeleted(offered, "rig"))
    }, "Gammel")

    /** Another one is used while the card is pressed: the one that was shown is opened. */
    @Test
    fun aNewerOneDoesNotTakeThePress() {
        start()
        val goOn = card()
        inOneStep({ db.addMessage(older, "assistant", "Fem tusind") }, { goOn() })
        waitUntilOpen()
        assertEquals(0, shown("Fem tusind"))
    }

    private fun everyCardIsReached(keyboard: Boolean) {
        start(draft = null)
        val view = app!!.get().window.decorView
        val covered = if (keyboard) view.height * 2 / 5 else 0
        compose.runOnUiThread {
            ViewCompat.dispatchApplyWindowInsets(
                view,
                WindowInsetsCompat.Builder().setInsets(WindowInsetsCompat.Type.ime(), Insets.of(0, 0, 0, covered)).build(),
            )
        }
        compose.waitForIdle()
        val send = compose.onNodeWithContentDescription("Send").fetchSemanticsNode().boundsInRoot
        assertTrue("Send: $send above ${view.height - covered}", send.height > 0 && send.bottom <= view.height - covered)
        for (text in listOf("Ferie", "Opsummér", "Forklar en fejl", "Udkast")) {
            val card = compose.onNodeWithText(text, substring = true).performScrollTo().fetchSemanticsNode()
            // boundsInRoot is only what is seen of it.
            assertTrue("$text: seen ${card.boundsInRoot.height} of ${card.size.height}", card.boundsInRoot.height >= card.size.height - 1)
        }
    }

    /** The whole app on a small phone, with a keyboard over two fifths of it. */
    @Test
    @GraphicsMode(GraphicsMode.Mode.NATIVE) // or the text is not measured as it is drawn
    @Config(sdk = [36], qualifiers = "w360dp-h640dp-port-xhdpi")
    fun everyCardIsReachedOnASmallPhoneAboveTheKeyboard() = everyCardIsReached(keyboard = true)

    @Test
    @GraphicsMode(GraphicsMode.Mode.NATIVE)
    @Config(sdk = [36], qualifiers = "w360dp-h640dp-port-xhdpi", fontScale = 2f)
    fun everyCardIsReachedOnASmallPhoneWithTextAtTwiceTheSize() = everyCardIsReached(keyboard = false)
}
