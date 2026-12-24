package dk.ternedal.modelrig.ui

import android.content.Context
import androidx.activity.ComponentActivity
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performTextReplacement
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.logic.ConversationSearch
import dk.ternedal.modelrig.logic.InterruptedReply
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** U5-V6c: the real history screen finds a conversation by what was said in it. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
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

    @Test
    fun aFailedSearchSaysSoAndKeepsTheTitles() {
        compose.setContent {
            ModelRigTheme(dark = true) { ConversationsScreen(db, TokenStore(context), null, {}, {}, {}, {}) }
        }
        waitFor("Husk billet")
        db.writableDatabase.execSQL("ALTER TABLE message RENAME TO away")
        search("ferie")
        waitFor(ConversationSearch.TITLES_ONLY)
        compose.onNodeWithText("Ferie").assertIsDisplayed()
    }

    @Test
    fun theDatabaseSearchTakesWordsLiterally() {
        assertEquals("the newest match", mapOf(ferie to "Ærøfærgen sejler klokken otte"), db.searchMessages("ærøfærgen"))
        assertEquals(setOf(kode), db.searchMessages("100 %").keys)
        assertEquals("no wildcards", emptySet<Long>(), db.searchMessages("1_0").keys + db.searchMessages("sejler%otte").keys)
        assertEquals("this phone's own line is not said", emptySet<Long>(), db.searchMessages("afbrudt").keys + db.searchMessages(InterruptedReply.NOTE).keys)
        assertEquals(emptyMap<Long, String>(), db.searchMessages(" "))
        assertEquals("stopped", emptyMap<Long, String>(), db.searchMessages("sejler", stop = { true }))
    }
}
