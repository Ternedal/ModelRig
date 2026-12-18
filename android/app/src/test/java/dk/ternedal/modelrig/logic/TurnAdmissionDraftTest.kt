package dk.ternedal.modelrig.logic

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * U1-S3c (P1.1 on #2629, rev. 5): a send never costs the user text or a picture. A queued
 * message is sent as itself and leaves the draft alone; a refused draft send gets its text and
 * picture back.
 */
class TurnAdmissionDraftTest {
    @Test
    fun aQueuedMessageLeavesTheDraftAndItsPictureAlone() {
        val taken = TurnAdmission.take("kladde A", "billede", queued = " kø B ")
        assertEquals("kø B", taken.text)
        assertEquals(null, taken.image)
        assertEquals("kladde A", taken.draftAfter)
        assertEquals("billede", taken.imageAfter)
        // Refused: the composer is exactly as the user left it (B is still in the queue).
        assertEquals("kladde A" to "billede", TurnAdmission.restore("kladde A", "billede", taken, fromQueue = true))
    }

    @Test
    fun aRefusedDraftSendGetsItsTextAndPictureBack() {
        val taken = TurnAdmission.take(" hej ", "billede", queued = null)
        assertEquals("hej", taken.text)
        assertEquals("billede", taken.image)
        assertEquals("", taken.draftAfter)
        assertEquals(null, taken.imageAfter)
        assertEquals("hej" to "billede", TurnAdmission.restore("", null, taken, fromQueue = false))
        // Typed since: both texts are kept, the sent one first; a picture chosen since stays.
        assertEquals("hej\nmere" to "nyt", TurnAdmission.restore("mere", "nyt", taken, fromQueue = false))
        // A picture-only send gets its picture back and leaves typed text alone.
        val pictureOnly = TurnAdmission.take("", "billede", queued = null)
        assertEquals("skrevet" to "billede", TurnAdmission.restore("skrevet", null, pictureOnly, fromQueue = false))
    }
}
