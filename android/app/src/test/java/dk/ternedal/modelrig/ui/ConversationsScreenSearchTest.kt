package dk.ternedal.modelrig.ui

import android.content.Context
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.width
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.unit.dp
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.logic.RigDeletedText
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
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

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
        val layouts = mutableListOf<TextLayoutResult>()
        compose.onNodeWithText(long).assertIsDisplayed().performSemanticsAction(SemanticsActions.GetTextLayoutResult) { it(layouts) }
        val laid = layouts.single()
        val last = laid.lineCount - 1
        val seen = "lines ${laid.lineCount}, size ${laid.size}, bottom ${laid.getLineBottom(last)}, end ${laid.getLineEnd(last, visibleEnd = true)} of ${long.length}"
        assertTrue("wrapped: $seen", laid.lineCount > 2)
        assertFalse("no line is cut: $seen", (0..last).any { laid.isLineEllipsized(it) })
        assertEquals("to the last character: $seen", long.length, laid.getLineEnd(last, visibleEnd = true))
        // The height the row really gave the text, not the flag of the copy that semantics lays out.
        val given = compose.onNodeWithText(long).fetchSemanticsNode().size.height
        if (given + 1 < laid.getLineBottom(last)) throw IllegalStateException("the row cuts the text at $given: $seen")
    }
}
