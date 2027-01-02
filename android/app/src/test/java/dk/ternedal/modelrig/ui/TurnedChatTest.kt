package dk.ternedal.modelrig.ui

import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.performTextInput
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.data.FakeKeystore
import dk.ternedal.modelrig.data.TokenStore
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config

/**
 * #2726 and #2734 together: a tablet that is paired, with a conversation open and a draft in the
 * field, is turned. #2726 alone could only show this for the pairing screen.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w800dp-h1280dp-port-hdpi")
class TurnedChatTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    private val context: Context = ApplicationProvider.getApplicationContext()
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
        ChatDb(context).use { db ->
            val first = db.newConversation("rig", "m", "Ferie")
            db.addMessage(first, "user", "Hvor går turen hen?")
            db.addMessage(first, "assistant", "Til Bornholm.")
        }
    }

    @After
    fun close() {
        try {
            app?.pause()?.stop()?.destroy()
        } finally {
            FakeKeystore.remove()
            context.deleteDatabase("modelrig.db")
        }
    }

    private fun shown(text: String) = compose.onAllNodesWithText(text, substring = true).fetchSemanticsNodes().size

    @Test
    fun theConversationAndTheDraftAreStillThere() {
        val app = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_MAIN)).setup().also { app = it }
        compose.waitUntil("the conversation is open", 10_000) { shown("Til Bornholm.") == 1 }
        compose.onNode(hasSetTextAction()).performTextInput("Og hvornår")
        val before = app.get()

        app.configurationChange(
            Configuration(before.resources.configuration).apply {
                orientation = Configuration.ORIENTATION_LANDSCAPE
                screenWidthDp = 1280
                screenHeightDp = 800
            },
        )
        compose.waitForIdle()

        assertSame("turning started the app again", before, app.get())
        assertEquals("the draft", 1, shown("Og hvornår"))
        // The answer is the line in the list beside it as well; the question is only in the chat.
        assertEquals("the conversation", 1, shown("Hvor går turen hen?"))
    }
}
