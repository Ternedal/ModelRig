package dk.ternedal.modelrig.logic

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** U1-S3c (P2.4 on #2629, rev. 2): a turn's reply is its own; the screen is its only while it stays. */
class TurnOwnerTest {
    @Test
    fun theReplyIsTheTurnsAndTheScreenOnlyWhileItStays() {
        val a = TurnOwner(navigationAtStart = 4, conversation = 10L)
        assertTrue(a.owns(4, 10L))
        a.append("Hej ")
        // A -> B: the screen is B's.
        assertFalse(a.owns(5, 11L))
        a.append("med dig")
        // A -> B -> A: back on A, but in a later navigation: still not the turn's screen.
        assertFalse(a.owns(6, 10L))
        // The same conversation under another navigation revision, or another conversation
        // under the same revision: neither is the turn's.
        assertFalse(a.owns(4, 11L))
        assertFalse(a.owns(4, null))
        // Whatever the screen did, the reply is whole and the turn's.
        assertEquals("Hej med dig", a.text())
        assertEquals(10L, a.conversation)
    }

    @Test
    fun anUnsavedConversationIsOwnedOnlyWhileTheScreenIsStillUnsaved() {
        val t = TurnOwner(1, null)
        assertTrue(t.owns(1, null))
        assertFalse(t.owns(1, 3L))
        assertFalse(t.owns(2, null))
    }
}
