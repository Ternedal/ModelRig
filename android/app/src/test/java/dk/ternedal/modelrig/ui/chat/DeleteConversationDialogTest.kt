package dk.ternedal.modelrig.ui.chat

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import dk.ternedal.modelrig.logic.DeleteConversationText
import dk.ternedal.modelrig.logic.RecordedRigTurn.Binding
import dk.ternedal.modelrig.ui.theme.ModelRigTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class DeleteConversationDialogTest {
    @get:Rule
    val compose = createComposeRule()

    private var kept = 0
    private var deleted = 0

    private fun show(binding: Binding) = compose.setContent {
        ModelRigTheme(dark = true) {
            DeleteConversationDialog(DeleteConversationText.body("Ferie", binding)!!, onKeep = { kept++ }, onDelete = { deleted++ })
        }
    }

    @Test
    fun showingItDeletesNothingAndKeepKeeps() {
        show(Binding.Bound("rig-a"))
        compose.onNodeWithText(DeleteConversationText.body("Ferie", Binding.Bound("rig-a"))!!).assertIsDisplayed()
        assertEquals(0 to 0, kept to deleted)
        compose.onNodeWithText("Behold").performClick()
        assertEquals(1 to 0, kept to deleted)
    }

    @Test
    fun onlyDeleteDeletes() {
        show(Binding.DeletedOnRig)
        compose.onNodeWithText("Slet").performClick()
        assertEquals(0 to 1, kept to deleted)
    }

    @Test
    fun onlyTheRigsOwnWordMakesItFinal() {
        val bound = DeleteConversationText.body("Ferie", Binding.Bound("rig-a"))!!
        assertTrue("kun fra telefonen" in bound && "komme tilbage" in bound)
        assertFalse("fortrydes" in bound)
        assertEquals("a sync may bind it while the dialog is open", bound, DeleteConversationText.body("Ferie", Binding.Unbound))
        val final = DeleteConversationText.body("", Binding.DeletedOnRig)!!
        assertTrue("(uden titel)" in final && "kan ikke fortrydes" in final)
        assertFalse("komme tilbage" in final)
        assertNull("nothing left to ask about", DeleteConversationText.body("Ferie", Binding.Gone))
    }
}
