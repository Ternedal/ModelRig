package dk.ternedal.modelrig.ui

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.activity.ComponentActivity
import androidx.activity.compose.LocalActivityResultRegistryOwner
import androidx.activity.result.ActivityResultRegistry
import androidx.activity.result.ActivityResultRegistryOwner
import androidx.activity.result.contract.ActivityResultContract
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.longClick
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.unit.dp
import androidx.core.app.ActivityOptionsCompat
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.logic.DeleteConversationText
import dk.ternedal.modelrig.logic.RigDeletedText
import dk.ternedal.modelrig.net.ConversationClient.RemoteConversation
import dk.ternedal.modelrig.net.ConversationClient.RemoteMessage
import dk.ternedal.modelrig.ui.chat.ConvRowUi
import dk.ternedal.modelrig.ui.chat.ConversationHistory
import dk.ternedal.modelrig.ui.chat.ConversationsList
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Semaphore
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** U5-V6c: the real history screen finds a conversation by what was said in it. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
@GraphicsMode(GraphicsMode.Mode.NATIVE) // real text measuring
class ConversationsScreenSearchTest {
    @get:Rule
    val compose = createAndroidComposeRule<ComponentActivity>()

    private val context: Context = ApplicationProvider.getApplicationContext()
    private lateinit var db: ChatDb
    private var ferie = 0L
    private var kode = 0L

    @Before
    fun setUp() {
        context.deleteDatabase("modelrig.db")
        db = ChatDb(context)
        ferie = db.newConversation("rig", "m", "Ferie")
        db.addMessage(ferie, "user", "Hvornår sejler Ærøfærgen?")
        db.addMessage(ferie, "assistant", "Ærøfærgen sejler klokken otte")
        db.addMessage(ferie, "assistant", "Husk billet")
        kode = db.newConversation("rig", "m", "Kode")
        db.addMessage(kode, "assistant", "100 % dækning", provisional = true)
    }

    @After
    fun tearDown() {
        db.close()
        context.deleteDatabase("modelrig.db")
    }

    /** The system's file picker, choosing [uri] at once. */
    private fun picking(uri: Uri) = object : ActivityResultRegistryOwner {
        override val activityResultRegistry = object : ActivityResultRegistry() {
            override fun <I, O> onLaunch(requestCode: Int, contract: ActivityResultContract<I, O>, input: I, options: ActivityOptionsCompat?) {
                dispatchResult(requestCode, Activity.RESULT_OK, Intent().setData(uri))
            }
        }
    }

    private fun search(text: String) = compose.onNode(hasSetTextAction()).performTextReplacement(text)

    private fun waitFor(text: String) = compose.waitUntil(10_000) {
        compose.onAllNodesWithText(text).fetchSemanticsNodes().isNotEmpty()
    }

    @Test
    fun aMessageIsFoundAndTheMatchIsShown() {
        compose.setContent {
            ModelRigTheme(dark = true) { ConversationsScreen(db, TokenStore(context), null, {}, {}, {}, {}) }
        }
        waitFor("Husk billet")
        search("ærøFÆRGEN")
        waitFor("Ærøfærgen sejler klokken otte")
        compose.onNodeWithText("Ferie").assertIsDisplayed()
        compose.onAllNodesWithText("Kode").assertCountEquals(0)

        search("kode") // a title still matches, with its usual preview
        waitFor("Kode")
        compose.onAllNodesWithText("Ferie").assertCountEquals(0)

        search("findes ikke")
        waitFor("Ingen match på \"findes ikke\"")

        search("")
        waitFor("Husk billet")
        compose.onNodeWithText("Kode").assertIsDisplayed()
    }

    /** P2.2 on #2824: beside the chat the list lives through many turns. */
    @Test
    fun theLineFollowsTheMessagesAndNotTheClock() {
        val fails = AtomicBoolean(false)
        compose.setContent {
            ModelRigTheme(dark = true) {
                ConversationsScreen(db, TokenStore(context), null, {}, {}, {}, {}, pane = true, lastMessage = { id ->
                    if (fails.get() && id == ferie) error("the file is locked") else db.lastMessage(id)
                })
            }
        }
        waitFor("Husk billet")
        val at = db.listConversations().first { it.id == ferie }.updatedAt
        // In one: nobody can read the conversation with another time in between.
        db.writableDatabase.beginTransaction()
        try {
            db.addMessage(ferie, "assistant", "Husk også pas")
            db.writableDatabase.execSQL("UPDATE conversation SET updated_at=? WHERE id=?", arrayOf<Any>(at, ferie))
            db.writableDatabase.setTransactionSuccessful()
        } finally { db.writableDatabase.endTransaction() }
        db.addMessage(kode, "user", "Og nu?") // the list is read again
        waitFor("Husk også pas")
        waitFor("Og nu?")

        fails.set(true)
        db.addMessage(ferie, "assistant", "Husk solcreme")
        db.addMessage(kode, "user", "Så?")
        waitFor("Så?")
        compose.onNodeWithText("Husk også pas").assertIsDisplayed() // not an empty line
        fails.set(false)
        db.addMessage(kode, "user", "Færdig")
        waitFor("Husk solcreme")
    }

    @Test
    fun theLineIsTheLastOfTheMessages() {
        for (id in listOf(ferie, kode, db.newConversation("rig", "m", "Tom"))) {
            assertEquals(db.loadMessages(id).lastOrNull()?.second, db.lastMessage(id))
        }
    }

    @Test
    fun aFailedSearchNeverSaysNoMatch() {
        compose.setContent {
            ModelRigTheme(dark = true) { ConversationsScreen(db, TokenStore(context), null, {}, {}, {}, {}) }
        }
        waitFor("Husk billet")
        db.writableDatabase.execSQL("ALTER TABLE message RENAME TO away")
        search("ferie")
        waitFor(ConversationHistory.FAILED)
        compose.onNodeWithText("Ferie").assertIsDisplayed()
        search("billet")
        waitFor("Ingen titel matcher \"billet\"")
        compose.onNodeWithText(ConversationHistory.FAILED).assertIsDisplayed()
        compose.onAllNodesWithText("Ingen match på \"billet\"").assertCountEquals(0)
    }

    /** The first read waits until the test lets it go: A, B, A on the real screen. */
    @Test
    fun theScreenShowsNothingOldWhileItReads() {
        val gate = CountDownLatch(1)
        val asked = CopyOnWriteArrayList<String>()
        compose.setContent {
            ModelRigTheme(dark = true) {
                ConversationsScreen(db, TokenStore(context), null, {}, {}, {}, {}, searchMessages = { words, _ ->
                    asked.add(words)
                    if (asked.size > 1) gate.await(30, TimeUnit.SECONDS)
                    if (words == "billet") mapOf(ferie to "Husk billet nu") else emptyMap()
                })
            }
        }
        waitFor("Husk billet")
        search("billet")
        waitFor("Husk billet nu")
        search("noget")
        compose.waitUntil(10_000) { asked.size == 2 }
        waitFor(ConversationHistory.SEARCHING)
        compose.onAllNodesWithText("Husk billet nu").assertCountEquals(0)
        search("billet")
        compose.waitForIdle()
        compose.onNodeWithText(ConversationHistory.SEARCHING).assertIsDisplayed()
        compose.onAllNodesWithText("Husk billet nu").assertCountEquals(0)
        gate.countDown()
        waitFor("Husk billet nu")
    }

    /** P2.1a on #2705: a pull that stores pages and then fails, on the real screen. */
    @Test
    fun aPullThatFailsHalfwayLeavesNothingOld() {
        val next = Semaphore(0)
        val rig = "rig-a"
        fun remote(n: Int, title: String) = RemoteConversation("aaaaaaaa-0000-4000-8000-00000000000$n", title, "rig", "qwen", 0)
        fun id(n: Int) = "cccccccc-0000-4000-8000-00000000000$n"
        db.syncLocal().applyFromRig(remote(1, "Tur"), rig, listOf(RemoteMessage(1, "assistant", "tag toget", "windows", id(1))), 1)
        val ended = CountDownLatch(1)
        compose.setContent {
            ModelRigTheme(dark = true) {
                ConversationsScreen(db, TokenStore(context), null, {}, {}, {}, {}, pull = { local ->
                    try {
                        next.acquire()
                        local.applyFromRig(remote(1, "Tur"), rig, listOf(RemoteMessage(2, "assistant", "tag bussen", "windows", id(1))), 2)
                        next.acquire()
                        local.applyFromRig(remote(2, "Ny"), rig, listOf(RemoteMessage(1, "assistant", "eller toget", "windows", id(2))), 1)
                        next.acquire()
                        error("the rig went away")
                    } finally {
                        ended.countDown()
                    }
                })
            }
        }
        search("toget")
        waitFor("tag toget")
        next.release() // the hit is replaced while the pull goes on
        waitFor("Ingen match på \"toget\"")
        compose.onAllNodesWithText("tag toget").assertCountEquals(0)
        next.release() // a new conversation with a hit
        waitFor("eller toget")
        compose.onNodeWithText("Ny").assertIsDisplayed()
        next.release()
        assertTrue(ended.await(10, TimeUnit.SECONDS))
        compose.waitForIdle()
        compose.onNodeWithText("eller toget").assertIsDisplayed()
        search("")
        waitFor("tag bussen") // the preview too
    }

    /** P2.1a on #2705: an import whose second conversation is broken, through the screen's own menu. */
    @Test
    fun anImportThatFailsHalfwayShowsWhatItStored() {
        val file = File(context.cacheDir, "halv.json").apply {
            writeText(
                """{"format":"kaliv-conversations","conversations":[
                {"title":"Hentet","source":"rig","model":"m","messages":[{"role":"user","content":"om toget"}]}, 7]}""",
            )
        }
        val owner = picking(Uri.fromFile(file))
        compose.setContent {
            CompositionLocalProvider(LocalActivityResultRegistryOwner provides owner) {
                ModelRigTheme(dark = true) { ConversationsScreen(db, TokenStore(context), null, {}, {}, {}, {}) }
            }
        }
        waitFor("Husk billet")
        search("toget")
        waitFor("Ingen match på \"toget\"")
        compose.onNodeWithContentDescription("Mere").performClick()
        compose.onNodeWithText("Importér", substring = true).performClick()
        waitFor("om toget")
        compose.onNodeWithText("Hentet").assertIsDisplayed()
        compose.waitUntil(10_000) { compose.onAllNodesWithText("import fejlede", substring = true).fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithText("Hentet").assertIsDisplayed()
    }

    /** Rev. 3 of #2705: the import goes on after its screen is closed; the next screen shows what it stores. */
    @Test
    fun anImportThatOutlivesItsScreenIsSeenByTheNext() {
        val gate = CountDownLatch(1)
        val reading = CountDownLatch(1)
        val uri = Uri.parse("content://test/sent.json")
        val json = """{"format":"kaliv-conversations","conversations":[
            {"title":"Hentet","source":"rig","model":"m","messages":[{"role":"user","content":"om toget"}]}]}"""
        shadowOf(context.contentResolver).registerInputStreamSupplier(uri) {
            reading.countDown()
            gate.await(30, TimeUnit.SECONDS)
            json.byteInputStream()
        }
        var screen by mutableIntStateOf(1)
        val owner = picking(uri)
        compose.setContent {
            CompositionLocalProvider(LocalActivityResultRegistryOwner provides owner) {
                ModelRigTheme(dark = true) {
                    if (screen > 0) key(screen) { ConversationsScreen(db, TokenStore(context), null, {}, {}, {}, {}) }
                }
            }
        }
        waitFor("Husk billet")
        compose.onNodeWithContentDescription("Mere").performClick()
        compose.onNodeWithText("Importér", substring = true).performClick()
        compose.waitUntil(10_000) { reading.count == 0L }
        screen = 0
        compose.waitForIdle()
        screen = 2
        waitFor("Husk billet")
        search("toget")
        waitFor("Ingen match på \"toget\"")
        compose.onAllNodesWithText("Hentet").assertCountEquals(0)
        gate.countDown()
        waitFor("om toget")
        compose.onNodeWithText("Hentet").assertIsDisplayed()
    }

    /** Rev. 3 of #2705: a list read before a delete arrives after it, and the reading after a rename fails first. */
    @Test
    fun aLateOrFailedListNeverStandsAsTheAnswer() {
        val held = AtomicReference<CountDownLatch?>(null)
        val waiting = Semaphore(0)
        val fail = AtomicBoolean(false)
        compose.setContent {
            ModelRigTheme(dark = true) {
                ConversationsScreen(db, TokenStore(context), null, {}, {}, {}, {}, readList = {
                    val list = db.listConversations()
                    val hold = held.getAndSet(null)
                    if (hold != null) { waiting.release(); hold.await(30, TimeUnit.SECONDS) } // then the old list
                    else if (fail.get()) error("disk")
                    list
                })
            }
        }
        waitFor("Husk billet")
        val gate = CountDownLatch(1)
        held.set(gate)
        db.addMessage(ferie, "user", "endnu en") // a change: the list is read, and held
        compose.waitUntil(10_000) { waiting.tryAcquire() }
        fail.set(true) // every reading after the held one fails
        compose.onNodeWithText("Kode").performTouchInput { longClick() }
        compose.onNodeWithText("Slet").performClick()
        compose.onNodeWithText(DeleteConversationText.TITLE).assertIsDisplayed()
        compose.onNodeWithText("Slet").performClick()
        compose.waitForIdle()
        compose.onAllNodesWithText("Kode").assertCountEquals(0)
        waitFor(ConversationHistory.LIST_FAILED)
        gate.countDown() // the late list, with "Kode" in it, is dropped
        compose.waitForIdle()
        compose.onAllNodesWithText("Kode").assertCountEquals(0)
        compose.onNodeWithText("Ferie").assertIsDisplayed()

        compose.onNodeWithText("Ferie").performTouchInput { longClick() }
        compose.onNodeWithText("Omdøb", substring = true).performClick()
        compose.onNode(hasSetTextAction() and hasText("Ferie")).performTextReplacement("Sommer")
        compose.onNodeWithText("Gem").performClick()
        compose.waitForIdle()
        compose.onNodeWithText("Sommer").assertIsDisplayed()
        compose.onNodeWithText(ConversationHistory.LIST_FAILED).assertIsDisplayed()
        search("findes ikke")
        waitFor(ConversationHistory.LIST_UNKNOWN)
        fail.set(false) // read again without a new change
        waitFor("Ingen match på \"findes ikke\"")
        compose.onAllNodesWithText(ConversationHistory.LIST_FAILED).assertCountEquals(0)
        search("")
        waitFor("endnu en")
        compose.onNodeWithText("Sommer").assertIsDisplayed()
    }

    /** A rename the database refuses says so, and the title stays. */
    @Test
    fun aFailedRenameSaysSo() {
        compose.setContent {
            ModelRigTheme(dark = true) { ConversationsScreen(db, TokenStore(context), null, {}, {}, {}, {}) }
        }
        waitFor("Husk billet")
        compose.onNodeWithText("Ferie").performTouchInput { longClick() }
        compose.onNodeWithText("Omdøb", substring = true).performClick()
        compose.onNode(hasSetTextAction() and hasText("Ferie")).performTextReplacement("Sommer")
        db.writableDatabase.execSQL("ALTER TABLE conversation RENAME TO away")
        compose.onNodeWithText("Gem").performClick()
        compose.waitForIdle()
        compose.onNodeWithText(ConversationHistory.RENAME_FAILED).assertIsDisplayed()
        compose.onNodeWithText("Ferie").assertIsDisplayed()
    }

    /** Rev. 4 of #2705: a sync replaces a found message while the list keeps failing, on the real screen. */
    @Test
    fun aHitDoesNotOutliveItsMessageWhileTheListFails() {
        val fail = AtomicBoolean(false)
        val remote = RemoteConversation("aaaaaaaa-0000-4000-8000-000000000001", "Tur", "rig", "qwen", 0)
        fun page(seq: Long, text: String) = db.syncLocal().applyFromRig(
            remote, "rig-a", listOf(RemoteMessage(seq, "assistant", text, "windows", "cccccccc-0000-4000-8000-000000000001")), seq,
        )
        page(1, "tag toget")
        compose.setContent {
            ModelRigTheme(dark = true) {
                ConversationsScreen(db, TokenStore(context), null, {}, {}, {}, {}, readList = {
                    if (fail.get()) error("disk")
                    db.listConversations()
                })
            }
        }
        search("toget")
        waitFor("tag toget")
        fail.set(true)
        db.addMessage(ferie, "user", "noget andet")
        waitFor(ConversationHistory.LIST_FAILED)
        waitFor("tag toget") // still true, and found again
        page(2, "tag bussen")
        waitFor(ConversationHistory.LIST_UNKNOWN)
        compose.onAllNodesWithText("tag toget").assertCountEquals(0)
        search("bussen")
        waitFor("tag bussen")
        compose.onNodeWithText(ConversationHistory.LIST_FAILED).assertIsDisplayed()
        fail.set(false)
        compose.waitUntil(10_000) { compose.onAllNodesWithText(ConversationHistory.LIST_FAILED).fetchSemanticsNodes().isEmpty() }
        waitFor("tag bussen")
    }

    /** A narrow row: the mark of a conversation deleted on the rig stays, and the match is not cut. */
    @Test
    fun theMatchIsSeenWholeAlsoOnAConversationDeletedOnTheRig() {
        val long = "… og " + "et langt citat ".repeat(12).trim() + " …"
        compose.setContent {
            ModelRigTheme(dark = true) {
                Box(Modifier.width(280.dp)) {
                    ConversationsList(
                        today = listOf(
                            ConvRowUi(1, "Et", "sidste besked", "08:00", cloud = false, active = false, rigDeleted = true, match = long),
                            ConvRowUi(2, "To", "sidste besked", "08:00", cloud = false, active = false, rigDeleted = true),
                        ),
                        earlier = emptyList(), onOpen = {}, onLongPress = {},
                    )
                }
            }
        }
        compose.onAllNodesWithText(RigDeletedText.ROW).assertCountEquals(2)
        compose.onAllNodesWithText("sidste besked").assertCountEquals(0)
        // The unmerged tree: the row is one clickable node, whose first text is the title.
        val match = compose.onNodeWithText(long, useUnmergedTree = true).assertIsDisplayed()
        val layouts = mutableListOf<TextLayoutResult>()
        match.performSemanticsAction(SemanticsActions.GetTextLayoutResult) { it(layouts) }
        val laid = layouts.single()
        assertEquals(long, laid.layoutInput.text.text)
        assertFalse(laid.hasVisualOverflow)
        assertTrue("wrapped, not cut", laid.lineCount > 2 && (0 until laid.lineCount).none { laid.isLineEllipsized(it) })
        assertTrue("the row gives it all its lines", match.fetchSemanticsNode().size.height + 1 >= laid.getLineBottom(laid.lineCount - 1))
    }
}
