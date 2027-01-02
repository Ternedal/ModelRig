package dk.ternedal.modelrig.ui

import android.content.Context
import android.content.Intent
import android.view.WindowManager
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.data.FakeKeystore
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.logic.PersonalMemoryText
import dk.ternedal.modelrig.net.MemoryProblem
import java.util.concurrent.CopyOnWriteArrayList
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.json.JSONArray
import org.json.JSONObject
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
import org.robolectric.RuntimeEnvironment
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config

/**
 * The whole app against a rig that answers over HTTP: from the chat's menu to the memories and back.
 * The other tests begin at the screen, so none of them would see a menu that leads nowhere.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w411dp-h891dp-xxhdpi")
class PersonalMemoryJourneyTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    private val context: Context = ApplicationProvider.getApplicationContext()
    private val rig = MockWebServer()
    private lateinit var app: ActivityController<MainActivity>

    @Volatile private var kept: JSONObject? = memory("m1", "Jeg bor på Nørrebro")
    @Volatile private var refusal: MockResponse? = null
    private val asked = CopyOnWriteArrayList<String>()
    private val tokens = CopyOnWriteArrayList<String?>()

    private fun memory(id: String, value: String) = JSONObject()
        .put("id", id).put("version", "$id.0").put("kind", "fact").put("subject", "user").put("predicate", "verbatim_user_statement")
        .put("value", value).put("review_status", "confirmed").put("source_type", "user_explicit").put("created_at", 1.0)
        .put("updated_at", 1.0).put("expires_at", JSONObject.NULL).put("can_correct", true).put("can_forget", true)

    private fun answer(code: Int, body: String) =
        MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(body)

    @Before
    fun aRigWithOneMemory() {
        rig.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.path.orEmpty()
                if (!path.startsWith("/api/v1/memories/")) return answer(404, "{}")
                if (request.method != "POST") return answer(405, "{}") // as the rig: it has no other way in
                val body = JSONObject(request.body.readUtf8())
                asked += path.substringAfterLast('/') + if (body.has("id")) " ${body["id"]} ${body["version"]}" else ""
                tokens += request.getHeader("Authorization")
                refusal?.let { return it }
                return when (path.substringAfterLast('/')) {
                    "list" -> answer(200, JSONObject().put("memories", JSONArray(listOfNotNull(kept))).put("next_cursor", "").toString())
                    "correct" -> answer(200, JSONObject().put("memory", memory("m2", body.getString("value")).also { kept = it }).toString())
                    "forget" -> answer(200, JSONObject().put("memory", JSONObject.NULL).toString()).also { kept = null }
                    else -> answer(404, "{}")
                }
            }
        }
        rig.start()
        FakeKeystore.install()
        context.deleteDatabase("modelrig.db")
        val store = TokenStore(context)
        store.onboardingSeen = true
        store.lastUpdateCheckAt = System.currentTimeMillis() // no update check from a test
        assertTrue(store.saveRigConnection("http://127.0.0.1:${rig.port}", "phone-token"))
        app = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_MAIN)).setup()
        until(CHAT)
    }

    @After
    fun close() {
        app.pause().stop().destroy()
        rig.shutdown()
        FakeKeystore.remove()
        context.deleteDatabase("modelrig.db")
    }

    private fun shown(text: String) = compose.onAllNodesWithText(text, substring = true).fetchSemanticsNodes().isNotEmpty()
    private fun until(text: String) = compose.waitUntil("\"$text\" is shown", 10_000) { shown(text) }
    private fun gone(text: String) = compose.waitUntil("\"$text\" is gone", 10_000) { !shown(text) }
    private fun hiddenFromPictures() = app.get().window.attributes.flags and WindowManager.LayoutParams.FLAG_SECURE != 0

    private fun openMemories() {
        compose.onNodeWithContentDescription("Åbn menu").performClick()
        until(PersonalMemoryText.TITLE)
        compose.onNodeWithText(PersonalMemoryText.TITLE).performScrollTo().performClick()
        until(PersonalMemoryText.INTRO)
        until("også dem uden adgang til hukommelsen, og også efter") // a condition of Anders' choice of 29/12
    }

    /** The phone on its side, as Android tells the app. */
    private fun turn() {
        RuntimeEnvironment.setQualifiers("w891dp-h411dp-land-xxhdpi")
        app.configurationChange()
        compose.waitForIdle()
    }

    private fun back() {
        compose.runOnUiThread { app.get().onBackPressedDispatcher.onBackPressed() }
        until(CHAT)
        assertFalse("nothing is left of the memories", shown(PersonalMemoryText.INTRO))
        assertFalse("and the chat can be photographed again", hiddenFromPictures())
    }

    @Test
    fun fromTheMenuToCorrectAndForgetAndBack() {
        assertEquals("the chat does not ask for memories", emptyList<String>(), asked)
        openMemories()
        until("Jeg bor på Nørrebro")
        assertTrue(hiddenFromPictures())

        compose.onNodeWithText(PersonalMemoryText.CORRECT).performClick()
        compose.onNode(hasSetTextAction()).performTextReplacement("Jeg bor på Vesterbro")
        val before = app.get()
        turn()
        assertTrue("the app goes on when the phone is turned", app.get() === before)
        assertTrue("and so does the draft", shown("Jeg bor på Vesterbro"))
        assertEquals("the turning asks the rig for nothing", listOf("list"), asked)
        compose.onNodeWithText(PersonalMemoryText.SAVE).performScrollTo().performClick()
        until(PersonalMemoryText.CORRECTED)
        until("Jeg bor på Vesterbro")
        assertFalse(shown("Nørrebro"))

        compose.onNodeWithText(PersonalMemoryText.FORGET).performClick()
        until(PersonalMemoryText.FORGET_TITLE)
        assertEquals("nothing is forgotten before the answer", 0, asked.count { it.startsWith("forget") })
        compose.onAllNodesWithText(PersonalMemoryText.FORGET).let { it[it.fetchSemanticsNodes().lastIndex] }.performClick()
        until(PersonalMemoryText.EMPTY)
        gone("Vesterbro")

        assertEquals(listOf("correct m1 m1.0", "forget m2 m2.0"), asked.filter { !it.startsWith("list") })
        assertEquals("all of it as this phone", setOf<String?>("Bearer phone-token"), tokens.toSet())
        back()
    }

    @Test
    fun aRigThatRefusesSaysSoAndShowsNothing() {
        refusal = answer(403, """{"error":"no","reason":"personal_memory_grant_required"}""")
        openMemories()
        until(PersonalMemoryText.of(MemoryProblem.NO_GRANT, changing = false))
        assertFalse(shown("Nørrebro"))
        assertFalse("a refusal is not an empty memory", shown(PersonalMemoryText.EMPTY))
        back()
    }

    @Test
    fun aRigWithMemoryOffSaysSo() {
        refusal = answer(404, "404 page not found\n")
        openMemories()
        until(PersonalMemoryText.of(MemoryProblem.OFF, changing = false))
        back()
    }

    private companion object {
        const val CHAT = "Hvad kan jeg hjælpe med?"
    }
}
