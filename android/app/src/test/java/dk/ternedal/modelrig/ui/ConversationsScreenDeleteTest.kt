package dk.ternedal.modelrig.ui

import android.content.Context
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createAndroidComposeRule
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
}
