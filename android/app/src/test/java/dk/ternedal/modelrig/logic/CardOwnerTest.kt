package dk.ternedal.modelrig.logic

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** U1-S3c (P2.4 on #2629, rev. 3): a card is decided only by its own conversation, on its own rig. */
class CardOwnerTest {
    private val owner = CardOwner(conversation = 7L, navigation = 3, rigBase = "http://rig:8080", rigToken = "t")

    @Test
    fun aCardIsDecidedOnlyWhereItWasProposed() {
        assertTrue(owner.allows(7L, 3, "http://rig:8080", "t"))
        assertTrue("a trailing slash is the same rig", owner.allows(7L, 3, "http://rig:8080/", "t"))
        assertFalse("another conversation", owner.allows(8L, 3, "http://rig:8080", "t"))
        assertFalse("A -> B -> A", owner.allows(7L, 5, "http://rig:8080", "t"))
        assertFalse("another rig", owner.allows(7L, 3, "http://other:8080", "t"))
        assertFalse("another token", owner.allows(7L, 3, "http://rig:8080", "u"))
        assertFalse("no conversation on screen", owner.allows(null, 3, "http://rig:8080", "t"))
    }
}
