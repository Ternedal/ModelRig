package dk.ternedal.modelrig.ui

import android.content.Context
import android.content.Intent
import androidx.compose.ui.test.assertHeightIsAtLeast
import androidx.compose.ui.test.assertIsOff
import androidx.compose.ui.test.assertIsOn
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isToggleable
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.unit.dp
import androidx.test.core.app.ApplicationProvider
import dk.ternedal.modelrig.MainActivity
import dk.ternedal.modelrig.data.FakeKeystore
import dk.ternedal.modelrig.data.TokenStore
import dk.ternedal.modelrig.ui.chat.KalivMenuItem
import dk.ternedal.modelrig.ui.chat.kalivMenuFooter
import dk.ternedal.modelrig.ui.chat.kalivMenuItems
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
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config

/** U5-V6e: the menu and the settings, in the app itself. Nothing that was in the old list may have got lost. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], qualifiers = "w411dp-h891dp-xxhdpi")
class MenuAndSettingsTest {
    @get:Rule
    val compose = createEmptyComposeRule()

    private val context: Context = ApplicationProvider.getApplicationContext()
    private lateinit var app: ActivityController<MainActivity>
    private val store get() = TokenStore(context)

    @Before
    fun clean() {
        FakeKeystore.install()
        context.deleteDatabase("modelrig.db")
        store.onboardingSeen = true
        store.lastUpdateCheckAt = System.currentTimeMillis() // no update check from a test
    }

    @After
    fun close() {
        if (::app.isInitialized) app.pause().stop().destroy()
        FakeKeystore.remove()
        context.deleteDatabase("modelrig.db")
    }

    private fun shown(text: String) = compose.onAllNodesWithText(text).fetchSemanticsNodes().isNotEmpty()
    private fun until(text: String) = compose.waitUntil("\"$text\" is shown", 10_000) { shown(text) }
    private fun gone(text: String) = compose.waitUntil("\"$text\" is gone", 10_000) { !shown(text) }
    private fun back() {
        compose.runOnUiThread { app.get().onBackPressedDispatcher.onBackPressed() }
        compose.waitForIdle()
    }

    private fun open(rig: Boolean = true, cloud: Boolean = true, source: String = "rig") {
        // Nothing listens on that port, so no request gets anywhere.
        if (rig) assertTrue(store.saveRigConnection("http://127.0.0.1:1", "token"))
        if (cloud) assertTrue(store.saveCloudConfiguration("key", "m"))
        store.chatMode = source
        app = Robolectric.buildActivity(MainActivity::class.java, Intent(Intent.ACTION_MAIN)).setup()
        until("Hvad kan jeg hjælpe med?")
    }

    private fun openMenu() {
        compose.onNodeWithContentDescription("Åbn menu").performClick()
        until("Handlingslog")
    }

    private fun pick(item: String) {
        openMenu()
        compose.onNodeWithText(item).performScrollTo().performClick()
        compose.waitForIdle()
    }

    private fun nextStarted(): Intent? = shadowOf(app.get()).nextStartedActivity

    @Test
    fun itHasThePlacesInTheirOrder() {
        open()
        openMenu()
        val y = KalivMenuItem.entries.map { item ->
            compose.onNodeWithText(item.label).assertHeightIsAtLeast(48.dp).fetchSemanticsNode().positionInRoot.y
        }
        assertEquals(y.sorted(), y)
        assertTrue(shown("Chat: din rig"))
        assertTrue(shown("Skifter ikke selv til cloud"))
    }

    @Test
    fun whatNeedsTheRigFollowsTheRig() {
        val rigAlone = listOf(KalivMenuItem.TASKS, KalivMenuItem.MEDIA)
        assertEquals(KalivMenuItem.entries, kalivMenuItems(hasRig = true, rigChosen = true))
        assertEquals(KalivMenuItem.entries - rigAlone, kalivMenuItems(hasRig = true, rigChosen = false))
        assertEquals(KalivMenuItem.entries - rigAlone - KalivMenuItem.MEMORY, kalivMenuItems(hasRig = false, rigChosen = false))
        assertEquals("Chat: Ollama Cloud", kalivMenuFooter(rigChosen = false, cloudStepsIn = false).first)
        assertTrue(kalivMenuFooter(rigChosen = true, cloudStepsIn = true).second.startsWith("Kan skifte til cloud"))

        open(source = "cloud")
        openMenu()
        assertFalse(shown("Opgaver"))
        assertFalse(shown(MediaEntry.LABEL))
        assertTrue(shown("Chat: Ollama Cloud"))
    }

    /** Each place by its own sign, and Back from it to the chat with the menu shut. */
    @Test
    fun eachPlaceIsReachedAndLeft() {
        open()
        for ((item, sign) in listOf(
            "Samtaler" to "Samtaler", "Dokumenter" to "Dokumenter", "Hukommelse" to "Hukommelse", "Planer" to "Planer", "Modeller" to "Modeller",
            "Rig-status" to "Rig-status", "Enheder" to "Enheder", "Handlingslog" to "Handlingslog", "Indstillinger" to "Til chat →",
        )) {
            pick(item)
            gone("Hvad kan jeg hjælpe med?")
            until(sign)
            back()
            until("Hvad kan jeg hjælpe med?")
            assertFalse("the menu is open again after $item", shown("Chat: din rig"))
        }
    }

    @Test
    fun tasksAndMediaAreOpenedAsTheyWere() {
        open()
        pick("Opgaver")
        assertTrue(nextStarted()!!.getBooleanExtra(MainActivity.EXTRA_AGENT3_TASK, false))
        gone("Chat: din rig")
        pick(MediaEntry.LABEL)
        assertTrue(nextStarted()!!.getBooleanExtra(MainActivity.EXTRA_MEDIA_GENERATE, false))
    }

    @Test
    fun backShutsTheMenuAndOnlyThenLeaves() {
        open()
        openMenu()
        back()
        gone("Handlingslog")
        assertFalse(app.get().isFinishing)
        assertFalse("Back is free to leave the app", app.get().onBackPressedDispatcher.hasEnabledCallbacks())
        openMenu() // and the button opens it again
        compose.onNodeWithText("Chat").performClick()
        gone("Handlingslog")
    }

    private fun flip(title: String, was: Boolean) {
        val row = compose.onNode(hasText(title) and isToggleable()).performScrollTo()
        if (was) row.assertIsOn() else row.assertIsOff()
        row.performClick()
        if (was) row.assertIsOff() else row.assertIsOn()
    }

    @Test
    fun theChoicesAreOffFromTheStartAndAreKept() {
        open()
        pick("Indstillinger")
        until("Til chat →")
        flip("Brug cloud, når riggen er nede", was = false)
        flip("Stemmesvar fra cloud", was = false)
        flip("Dokumentuddrag må sendes til cloud", was = false)
        assertEquals(listOf(true, true, true), listOf(store.autoCloudFallback, store.voiceUsesCloud, store.allowRagCloud))
        back()
        openMenu()
        assertTrue("the chat has the new choice", shown("Kan skifte til cloud, hvis riggen ikke svarer"))
        back()
        pick("Indstillinger")
        until("Til chat →")
        flip("Brug cloud, når riggen er nede", was = true)
        flip("Stemmesvar fra cloud", was = true)
        flip("Dokumentuddrag må sendes til cloud", was = true)
        assertEquals(listOf(false, false, false), listOf(store.autoCloudFallback, store.voiceUsesCloud, store.allowRagCloud))
    }

    @Test
    fun theLookIsChosenInTheSettings() {
        val was = store.darkMode
        open()
        pick("Indstillinger")
        until("Til chat →")
        flip("Mørkt udseende", was = was)
        assertEquals(!was, store.darkMode)
    }

    @Test
    fun personsToolsAndTheUpdateAreThere() {
        open()
        pick("Indstillinger")
        until("Til chat →")
        compose.onNodeWithText("Personer").performScrollTo().performClick()
        assertTrue(nextStarted()!!.getBooleanExtra(MainActivity.EXTRA_PERSONS, false))
        compose.onNodeWithText("Værktøjer").performScrollTo().performClick()
        until("Værktøjer på riggen")
        compose.onNodeWithText("Luk").performClick()
        gone("Værktøjer på riggen")
        assertTrue(shown("Krop"))
        compose.onNodeWithText("Søg efter opdatering").performScrollTo().performClick()
        until("Hvad kan jeg hjælpe med?") // the chat owns the answer
    }

    @Test
    fun withoutARigNothingIsSaidAboutOne() {
        open(rig = false, source = "cloud")
        pick("Indstillinger")
        until("Til chat →")
        for (title in listOf("Brug cloud, når riggen er nede", "Stemmesvar fra cloud", "Dokumentuddrag må sendes til cloud", "Personer", "Værktøjer", "Krop")) {
            assertFalse(title, shown(title))
        }
        assertTrue(shown("Mørkt udseende"))
    }

    @Test
    fun theToolBrakeIsStillInTheChat() {
        open()
        compose.onNodeWithContentDescription("Mere om samtalen").performClick()
        until("Værktøjer på riggen")
        assertTrue(shown("Ny samtale"))
        assertTrue(shown("Kapaciteter"))
        compose.onNodeWithText("Værktøjer på riggen").performClick()
        until("Luk")
    }
}
