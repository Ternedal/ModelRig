package dk.ternedal.modelrig.ui

import android.content.Context
import android.content.Intent
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.data.FakeKeystore
import dk.ternedal.modelrig.data.TokenStore
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config

/** U5-V4b: "Fortsæt" in the real app on a real database, and what the database offers for it. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w411dp-h914dp-port-420dpi")
class ContinueLastConversationTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    private val context: Context = ApplicationProvider.getApplicationContext()
    private lateinit var db: ChatDb
    private var app: ActivityController<MainActivity>? = null

    @Before
    fun paired() {
        FakeKeystore.install()
        context.deleteDatabase("modelrig.db")
        TokenStore(context).apply {
            onboardingSeen = true
            lastUpdateCheckAt = System.currentTimeMillis()
            saveRigConnection("http://127.0.0.1:1", "token")
        }
        db = ChatDb(context)
    }

    @After
    fun close() {
        try {
            app?.pause()?.stop()?.destroy()
        } finally {
            db.close()
            FakeKeystore.remove()
            context.deleteDatabase("modelrig.db")
        }
    }

    /** A conversation used at [at]; with no [lines] nothing was ever said in it. */
    private fun conversation(title: String, at: Long, vararg lines: String): Long {
        val id = db.newConversation("rig", "m", title)
        lines.forEach { db.addMessage(id, "user", it) }
        db.writableDatabase.execSQL("UPDATE conversation SET updated_at=? WHERE id=?", arrayOf<Any>(at, id))
        return id
    }

    private fun shown(text: String) = compose.onAllNodesWithText(text, substring = true).fetchSemanticsNodes().size

    private fun start() {
        app = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_MAIN)).setup()
    }

    @Test
    fun theLastOneWithSomethingSaidInItIsOffered() {
        assertNull("no conversations", db.toContinue(null))
        conversation("Tom", 9)
        assertNull("an empty one is nothing to go on with", db.toContinue(null))
        val old = conversation("Gammel", 1, "a")
        val new = conversation("Ny", 2, "b")
        assertEquals(ChatDb.Continue(new, "Ny"), db.toContinue(null))
        assertEquals("not the one that is open", old, db.toContinue(new)?.id)
        val same = conversation("Samtidig", 2, "c")
        assertEquals("used at the same time: the one made last", same, db.toContinue(null)?.id)
        db.deleteConversation(same)
        db.writableDatabase.execSQL("UPDATE conversation SET rig_deleted_at=1 WHERE id=?", arrayOf<Any>(new))
        assertEquals("nothing can be sent in one deleted on the rig", old, db.toContinue(null)?.id)
        db.deleteConversation(old)
        assertNull(db.toContinue(null))
    }

    @Test
    fun fortsaetOpensTheLastConversationAndKeepsTheDraft() {
        conversation("Gammel", 1, "Hvad koster en cykel?")
        conversation("Ferie", 2, "Hvor går turen hen?")
        start()
        compose.waitUntil("the app opens the last one", 10_000) { shown("Hvor går turen hen?") == 1 }
        compose.onNodeWithContentDescription("Åbn menu").performClick()
        compose.waitUntil("the menu", 10_000) { shown("Samtaler") == 1 }
        compose.onNodeWithText("Samtaler").performClick()
        compose.waitUntil("the list", 10_000) { shown("Gammel") == 1 }
        compose.onNodeWithContentDescription("Ny samtale").performClick()
        compose.waitUntil("the start screen offers it", 10_000) { shown("Fortsæt") == 1 }
        compose.onNode(hasSetTextAction()).performTextInput("Og hvornår")

        compose.onNodeWithText("Ferie", substring = true).performClick()

        compose.waitUntil("it is open", 10_000) { shown("Hvor går turen hen?") == 1 }
        assertEquals("only that one", 0, shown("Hvad koster en cykel?"))
        assertEquals("the offer is gone", 0, shown("Fortsæt"))
        assertEquals("the draft", 1, shown("Og hvornår"))
    }

    @Test
    fun aDeletedConversationIsNoLongerOffered() {
        val id = conversation("Ferie", 1, "Hvor?")
        conversation("Tom", 2)
        start()
        compose.waitUntil("offered beside the empty one that is open", 10_000) { shown("Fortsæt") == 1 }
        db.deleteConversation(id)
        compose.waitUntil("gone", 10_000) { shown("Fortsæt") == 0 }
        assertEquals("the start screen is still there", 1, shown("Hvad kan jeg hjælpe med?"))
    }
}
