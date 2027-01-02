package dk.ternedal.modelrig.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Who a draft belongs to, and who it is for (review of #2820). */
class ChatDraftTest {
    private val draft = ChatDraft().apply { text = "t"; picture = "p"; documents = true; documentSource = "a.pdf" }

    private fun isEmpty() = draft.text.isEmpty() && draft.picture == null && !draft.documents && draft.documentSource == null

    @Test
    fun itComesBackWholeToItsOwnConversation() {
        draft.leave(1, "rig", "m1")
        assertTrue(draft.returnTo(1))
        assertEquals("rig", draft.mode("cloud", hasRig = true, hasCloud = true))
        assertEquals("m1", draft.model("standard"))
        assertEquals(listOf("t", "p", true, "a.pdf"), listOf(draft.text, draft.picture, draft.documents, draft.documentSource))
        assertFalse(draft.held)
    }

    @Test
    fun anotherConversationGetsNothing() {
        draft.leave(1, "rig", "m1")
        assertFalse(draft.returnTo(2))
        assertTrue(isEmpty())
        assertEquals("standard", draft.model("standard"))
    }

    @Test
    fun aChatLeftBeforeItWasReadIsReadAgain() {
        draft.leave(1, null, null)
        assertFalse(draft.returnTo(1))
        assertEquals("t", draft.text)
    }

    /** Also when it is what was stored all along, which a comparison of stored values cannot see. */
    @Test
    fun aChoiceIsAChoice() {
        draft.leave(1, "rig", "m1")
        draft.choose("cloud")
        draft.chooseModel("standard")
        assertTrue(draft.returnTo(1))
        assertEquals("cloud", draft.mode("cloud", hasRig = true, hasCloud = true))
        assertEquals("standard", draft.model("standard"))
        assertFalse("it was chosen", draft.held)
        draft.leave(1, "rig", "m1") // and it holds for that one return
        assertEquals("rig", draft.mode("cloud", hasRig = true, hasCloud = true))
    }

    /** P2.1 on #2824: written in a conversation that another device deleted meanwhile. */
    @Test
    fun itGoesOnToTheOneItWasWrittenFor() {
        draft.leave(1, "rig", "m1")
        val new = draft.goOn()
        assertEquals(listOf("t", "p", true, null), listOf(new.text, new.picture, new.documents, new.documentSource))
        assertTrue(new.returnTo(null))
        assertEquals("the stored choice is the cloud", "rig", new.mode("cloud", hasRig = true, hasCloud = true))
        assertEquals("m1", new.model("standard"))
        assertFalse(new.held)

        draft.text = "skrevet for sent" // the chat that is left still holds the old one
        assertEquals("t", new.text)
    }

    @Test
    fun andAsksWhenThatIsNotKnownOrGone() {
        draft.leave(1, null, null) // the conversation was not read yet
        assertTrue(draft.goOn().apply { returnTo(null); mode("cloud", hasRig = true, hasCloud = true) }.held)
        draft.leave(1, "rig", "m1")
        assertTrue(draft.goOn().apply { returnTo(null); mode("rig", hasRig = false, hasCloud = true) }.held)
        draft.leave(1, "rig", "m1")
        draft.hold()
        assertTrue("a question not answered yet", draft.goOn().held)
    }

    /** The saved conversation is read after the choice was made; the choice is newer. */
    @Test
    fun aChoiceMadeBeforeItWasReadIsNotOverruled() {
        draft.choose("cloud")
        draft.leave(1, null, null) // left again before it was read
        assertFalse(draft.returnTo(1))
        assertEquals("cloud" to "saved", draft.over("rig" to "saved"))
        draft.chosen()
        assertEquals("rig" to "saved", draft.over("rig" to "saved"))
        draft.chooseModel("y")
        draft.clear()
        assertEquals("not for another conversation", "rig" to "saved", draft.over("rig" to "saved"))
    }

    @Test
    fun withItsSourceGoneItIsHeldUntilSomeoneChooses() {
        draft.leave(1, "rig", "m1")
        assertEquals("cloud", draft.mode("rig", hasRig = false, hasCloud = true))
        assertTrue(draft.held)
        assertFalse("no documents in the cloud", draft.documents)
        draft.text = ""
        assertTrue("the picture is still there", draft.held)
        draft.picture = null
        assertFalse("nothing left to hold", draft.held)

        draft.text = "ny"
        draft.leave(1, "cloud", "m")
        assertEquals("rig", draft.mode("cloud", hasRig = true, hasCloud = false))
        assertTrue(draft.held)
        draft.choose("rig")
        assertFalse(draft.held)
    }

    @Test
    fun anEmptyOneIsNotHeld() {
        draft.clear()
        assertTrue(isEmpty())
        draft.hold()
        assertFalse(draft.held)
    }

    @Test
    fun takenAlongItLeavesTheFilterBehind() {
        draft.carry()
        assertNull(draft.documentSource)
        assertEquals("t", draft.text)
    }
}
