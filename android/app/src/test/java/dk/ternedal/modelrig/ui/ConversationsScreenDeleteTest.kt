package dk.ternedal.modelrig.ui

import android.content.Context
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.longClick
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTouchInput
import androidx.activity.ComponentActivity
import androidx.activity.ComponentDialog
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.logic.DeleteConversationText
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowDialog

/**
 * U5-V6b: the real history screen on a real database, from the row's menu to the answer. However
 * a delete is written, one that runs before the answer empties the database here.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class ConversationsScreenDeleteTest {
    @get:Rule
    val compose = createAndroidComposeRule<ComponentActivity>()

    private val context: Context = ApplicationProvider.getApplicationContext()
    private lateinit var db: ChatDb
    private var activeDeleted = 0
    private var full = 0L
    private var empty = 0L
    private var other = 0L

    @Before
    fun setUp() {
        context.deleteDatabase("modelrig.db")
        db = ChatDb(context)
        full = db.newConversation("rig", "m", "Ferie")
        db.addMessage(full, "user", "Hvor?")
        db.addMessage(full, "assistant", "Bornholm")
        empty = db.newConversation("rig", "m", "Tom")
        other = db.newConversation("rig", "m", "En anden")
        db.addMessage(other, "user", "Bliver")
    }

    @After
    fun tearDown() {
        db.close()
        context.deleteDatabase("modelrig.db")
    }

    private fun kept() = db.listConversations().map { it.id }.toSet()

    private fun show(active: Long?) = compose.setContent {
        ModelRigTheme(dark = true) {
            ConversationsScreen(
                db, TokenStore(context), active,
                onOpen = {}, onNew = {}, onActiveDeleted = { activeDeleted++ }, onBack = {},
            )
        }
    }

    private fun chooseDelete(title: String) {
        compose.onNodeWithText(title).performTouchInput { longClick() }
        compose.waitForIdle()
        assertEquals("the menu alone deletes nothing", setOf(full, empty, other), kept())
        compose.onNodeWithText("Slet").performClick()
        compose.waitForIdle()
        compose.onNodeWithText(DeleteConversationText.TITLE).assertIsDisplayed()
        assertEquals("choosing Slet deletes nothing yet", setOf(full, empty, other), kept())
        assertEquals(2, db.loadMessages(full).size)
    }

    private fun dialogGone() = compose.onAllNodesWithText(DeleteConversationText.TITLE).assertCountEquals(0)

    private fun keepThenDelete(title: String, id: Long, active: Boolean) {
        show(id.takeIf { active })
        chooseDelete(title)
        compose.onNodeWithText("Behold").performClick()
        compose.waitForIdle()
        dialogGone()
        assertEquals("Behold", setOf(full, empty, other), kept())

        chooseDelete(title)
        compose.runOnUiThread { (ShadowDialog.getLatestDialog() as ComponentDialog).onBackPressedDispatcher.onBackPressed() }
        compose.waitForIdle()
        dialogGone()
        assertEquals("back", setOf(full, empty, other), kept())
        assertEquals(0, activeDeleted)

        chooseDelete(title)
        compose.onNodeWithText("Slet").performClick()
        compose.waitForIdle()
        dialogGone()
        assertEquals("exactly the one", setOf(full, empty, other) - id, kept())
        assertEquals(if (active) 1 else 0, activeDeleted)
        compose.onAllNodesWithText(title).assertCountEquals(0)
        compose.onNodeWithText("En anden").assertIsDisplayed()
    }

    @Test
    fun aConversationWithMessagesIsDeletedOnlyByTheAnswer() = keepThenDelete("Ferie", full, active = true)

    @Test
    fun anEmptyConversationIsDeletedOnlyByTheAnswer() = keepThenDelete("Tom", empty, active = false)

    /** Anders 24/12: deleted on another device. Opening the list removes it here, says so, and only it. */
    @Test
    fun openingTheListRemovesWhatWasDeletedElsewhere() {
        val gone = "aaaaaaaa-0000-4000-8000-000000000001"
        val rig = okhttp3.mockwebserver.MockWebServer()
        rig.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest): okhttp3.mockwebserver.MockResponse {
                val path = request.path.orEmpty()
                return when {
                    path.startsWith("/api/v1/conversations?") -> okhttp3.mockwebserver.MockResponse().setBody("""{"conversations":[],"has_more":false,"next_cursor":""}""")
                    gone in path -> okhttp3.mockwebserver.MockResponse().setResponseCode(410).setBody("""{"error":"conversation deleted"}""")
                    else -> okhttp3.mockwebserver.MockResponse().setResponseCode(404).setBody("""{"error":"unknown conversation"}""")
                }
            }
        }
        rig.start()
        try {
            val store = TokenStore(context)
            store.baseUrl = rig.url("/").toString()
            val key = dk.ternedal.modelrig.logic.ConversationSync.rigKey(store.token)
            if (key == null) { // no keystore here: the mark as a sync before this one left it
                db.writableDatabase.execSQL("UPDATE conversation SET ref=?, rig_key='rig', rig_deleted_at=1 WHERE id=?", arrayOf<Any>(gone, full))
            } else {
                db.writableDatabase.execSQL("UPDATE conversation SET ref=?, rig_key=? WHERE id=?", arrayOf<Any>(gone, key, full))
            }
            db.writableDatabase.execSQL("UPDATE conversation SET ref='aaaaaaaa-0000-4000-8000-000000000002', rig_key=? WHERE id=?", arrayOf<Any>(key ?: "rig", other))
            show(full)
            compose.waitUntil(10000) { compose.onAllNodesWithText(dk.ternedal.modelrig.logic.RigDeletedText.removed(1)).fetchSemanticsNodes().isNotEmpty() }
            assertEquals("one the rig does not know stays", setOf(empty, other), kept())
            compose.onAllNodesWithText("Ferie").assertCountEquals(0)
            assertEquals("it was the one on screen", 1, activeDeleted)
        } finally {
            rig.shutdown()
        }
    }

    /** P2.2 on 37b1f05d: a removal that fails is said, not called done, and the next opening does it. */
    @Test
    fun aRemovalThatFailsIsSaidAndTriedAgain() {
        val texts = dk.ternedal.modelrig.logic.RigDeletedText
        db.writableDatabase.execSQL("UPDATE conversation SET ref='aaaaaaaa-0000-4000-8000-000000000001', rig_key='rig', rig_deleted_at=1 WHERE id=?", arrayOf<Any>(full))
        db.writableDatabase.execSQL("UPDATE conversation SET ref='aaaaaaaa-0000-4000-8000-000000000002', rig_key='rig' WHERE id=?", arrayOf<Any>(other))
        db.writableDatabase.execSQL("CREATE TRIGGER full BEFORE INSERT ON removed_conversation BEGIN SELECT RAISE(ABORT, 'full'); END")
        val opening = androidx.compose.runtime.mutableStateOf(1)
        compose.setContent {
            ModelRigTheme(dark = true) {
                androidx.compose.runtime.key(opening.value) {
                    ConversationsScreen(db, TokenStore(context), full, onOpen = {}, onNew = {}, onActiveDeleted = { activeDeleted++ }, onBack = {})
                }
            }
        }
        compose.waitUntil(5000) { compose.onAllNodesWithText(texts.NOT_REMOVED).fetchSemanticsNodes().isNotEmpty() }
        compose.onAllNodesWithText(texts.removed(1)).assertCountEquals(0)
        assertEquals(setOf(full, empty, other), kept())
        assertEquals(0, activeDeleted)
        db.writableDatabase.execSQL("DROP TRIGGER full")
        compose.runOnUiThread { opening.value = 2 }
        compose.waitUntil(5000) { compose.onAllNodesWithText(texts.removed(1)).fetchSemanticsNodes().isNotEmpty() }
        compose.onAllNodesWithText(texts.NOT_REMOVED).assertCountEquals(0)
        assertEquals("without a rig, only what it had confirmed goes", setOf(empty, other), kept())
        assertEquals(1, activeDeleted)
    }

    /** The rig deletes it, but its answer is lost: the phone says what it knows, and it stays gone. */
    @Test
    fun aLostAnswerIsNotSaidToBeARefusal() {
        val ref = "aaaaaaaa-0000-4000-8000-000000000001"
        val held = java.util.Collections.synchronizedSet(mutableSetOf(ref))
        val rig = okhttp3.mockwebserver.MockWebServer()
        rig.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest): okhttp3.mockwebserver.MockResponse {
                if (request.method == "DELETE") {
                    held.remove(request.path.orEmpty().substringAfterLast('/'))
                    return okhttp3.mockwebserver.MockResponse().setSocketPolicy(okhttp3.mockwebserver.SocketPolicy.DISCONNECT_AFTER_REQUEST)
                }
                val items = held.joinToString(",") { """{"id":"$it","title":"Ferie","source":"rig","model":"m","last_seq":1}""" }
                return okhttp3.mockwebserver.MockResponse().setBody("""{"conversations":[$items],"has_more":false,"next_cursor":""}""")
            }
        }
        rig.start()
        try {
            TokenStore(context).baseUrl = rig.url("/").toString()
            db.writableDatabase.execSQL("UPDATE conversation SET ref=?, rig_key='rig' WHERE id=?", arrayOf<Any>(ref, full))
            show(null)
            chooseDelete("Ferie")
            compose.onNodeWithText("Slet").performClick()
            compose.waitUntil(20000) { compose.onAllNodesWithText(DeleteConversationText.RIG_LATER).fetchSemanticsNodes().isNotEmpty() }
            assertEquals("control: the rig did delete it", emptySet<String>(), held.toSet())
            for (claim in listOf("ikke slettet", "kunne ikke")) {
                org.junit.Assert.assertFalse(claim, claim in DeleteConversationText.RIG_LATER)
            }
            org.junit.Assert.assertTrue("ikke bekræftet" in DeleteConversationText.RIG_LATER)
            val client = dk.ternedal.modelrig.net.ConversationClient(rig.url("/").toString(), "t")
            val next = dk.ternedal.modelrig.logic.ConversationSync.pull(client, db.syncLocal(), "rig")
            assertEquals("the next sync has nothing left to do", dk.ternedal.modelrig.logic.ConversationSync.Result(0, 0), next)
            assertEquals(setOf(empty, other), kept())
        } finally {
            rig.shutdown()
        }
    }

    /** Bound to another rig than the one the phone is on: this rig not having it settles nothing. */
    @Test
    fun anotherRigsConversationIsSaidToBeLeft() = withRig { rig, asked ->
        TokenStore(context).baseUrl = rig.url("/").toString()
        db.writableDatabase.execSQL("UPDATE conversation SET ref='aaaaaaaa-0000-4000-8000-000000000003', rig_key='elsewhere' WHERE id=?", arrayOf<Any>(full))
        show(null)
        chooseDelete("Ferie")
        compose.onNodeWithText("Slet").performClick()
        compose.waitUntil(5000) { compose.onAllNodesWithText(DeleteConversationText.RIG_LATER).fetchSemanticsNodes().isNotEmpty() }
        assertEquals(1, asked.size)
    }

    private fun withRig(test: (okhttp3.mockwebserver.MockWebServer, List<String>) -> Unit) {
        val rig = okhttp3.mockwebserver.MockWebServer()
        val asked = java.util.concurrent.CopyOnWriteArrayList<String>()
        rig.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest): okhttp3.mockwebserver.MockResponse {
                if (request.method == "DELETE") asked.add(request.path.orEmpty())
                return okhttp3.mockwebserver.MockResponse().setResponseCode(404).setBody("""{"error":"unknown conversation"}""")
            }
        }
        rig.start()
        try { test(rig, asked) } finally { rig.shutdown() }
    }

    /** Anders 24/12: the answer deletes on the rig too, at once when it answers; if not, it says so. */
    @Test
    fun theAnswerAlsoDeletesOnTheRig() {
        val rig = okhttp3.mockwebserver.MockWebServer()
        val asked = java.util.concurrent.CopyOnWriteArrayList<String>()
        var up = false
        rig.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest): okhttp3.mockwebserver.MockResponse {
                if (request.method != "DELETE") return okhttp3.mockwebserver.MockResponse().setResponseCode(404)
                asked.add(request.path.orEmpty())
                return if (up) okhttp3.mockwebserver.MockResponse().setBody("""{"deleted":true}""")
                else okhttp3.mockwebserver.MockResponse().setResponseCode(503)
            }
        }
        rig.start()
        try {
            TokenStore(context).baseUrl = rig.url("/").toString()
            val refs = listOf(full to "aaaaaaaa-0000-4000-8000-000000000001", empty to "aaaaaaaa-0000-4000-8000-000000000002")
            for ((id, ref) in refs) {
                db.writableDatabase.execSQL("UPDATE conversation SET ref=?, rig_key='rig' WHERE id=?", arrayOf<Any>(ref, id))
            }
            show(null)
            chooseDelete("Ferie")
            assertEquals("the dialog alone asks nothing of the rig", 0, asked.size)
            compose.onNodeWithText("Slet").performClick()
            compose.waitUntil(5000) { compose.onAllNodesWithText(DeleteConversationText.RIG_LATER).fetchSemanticsNodes().isNotEmpty() }
            assertEquals("gone here also when the rig fails", setOf(empty, other), kept())
            up = true
            compose.onNodeWithText("Tom").performTouchInput { longClick() }
            compose.waitForIdle()
            compose.onNodeWithText("Slet").performClick()
            compose.waitForIdle()
            compose.onNodeWithText("Slet").performClick()
            compose.waitUntil(5000) { asked.size == 2 }
            assertEquals(refs.map { "/api/v1/conversations/${it.second}" }, asked)
            assertEquals(setOf(other), kept())
        } finally {
            rig.shutdown()
        }
    }
}
