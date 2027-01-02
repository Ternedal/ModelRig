package dk.ternedal.modelrig.ui

import android.content.Context
import android.content.Intent
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onRoot
import androidx.test.core.app.ApplicationProvider
import com.github.takahirom.roborazzi.captureRoboImage
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.data.ChatDb
import dk.ternedal.modelrig.data.FakeKeystore
import dk.ternedal.modelrig.data.TokenStore
import org.junit.Test
import org.junit.Rule
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/** U5-V7c against the approved design: the app itself on a tablet, with dates that do not move. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [36], qualifiers = "w1280dp-h800dp-land-hdpi")
class TabletPicturesTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    private fun take(name: String, dark: Boolean, list: Boolean = true) {
        val context: Context = ApplicationProvider.getApplicationContext()
        FakeKeystore.install()
        context.deleteDatabase("modelrig.db")
        TokenStore(context).apply {
            onboardingSeen = true
            lastUpdateCheckAt = System.currentTimeMillis()
            chatMode = "rig"
            darkMode = dark
            model = "qwen3:14b"
            saveRigConnection("http://127.0.0.1:1", "token")
        }
        val db = ChatDb(context)
        for ((i, c) in listOf(
            Triple("Rejseplan til Lissabon", "Hvordan kommer jeg ind til byen?", "Tag metroen fra lufthavnen til Baixa."),
            Triple("Fejl i Docker build", "Hvad kører der?", "Se med docker ps."),
            Triple("Underventil i øl", "Hvad betyder underventil i ølbrygning?", "Hold gæringstemperaturen stabil, og giv gæren tid."),
        ).withIndex()) {
            val id = db.newConversation("rig", "qwen3:14b", c.first)
            db.addMessage(id, "user", c.second)
            db.addMessage(id, "assistant", c.third)
            db.writableDatabase.execSQL("UPDATE conversation SET updated_at=? WHERE id=?", arrayOf<Any>(1_700_000_000_000L + i * 86_400_000L, id))
        }
        val app = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_MAIN)).setup()
        try {
            for (text in listOf("Hvad betyder underventil i ølbrygning?", "Din rig svarer ikke") + listOf("Se med docker ps.").filter { list }) {
                compose.waitUntil(text, 10_000) { compose.onAllNodesWithText(text).fetchSemanticsNodes().isNotEmpty() }
            }
            compose.waitForIdle()
            compose.onRoot().captureRoboImage("src/test/screenshots/$name.png")
        } finally {
            app.pause().stop().destroy()
            FakeKeystore.remove()
            context.deleteDatabase("modelrig.db")
        }
    }

    @Test fun landscapeDark() = take("tablet_landscape_dark", dark = true)
    @Test fun landscapeLight() = take("tablet_landscape_light", dark = false)

    @Test
    @Config(qualifiers = "w800dp-h1280dp-port-hdpi")
    fun portraitDark() = take("tablet_portrait_dark", dark = true, list = false)
}
