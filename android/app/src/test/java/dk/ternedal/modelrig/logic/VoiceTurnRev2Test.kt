package dk.ternedal.modelrig.logic

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.junit.Test

/** U1-S3e rev. 2 (review 6424824792 on #2643): the screen's conversation and the saved reply. */
class VoiceTurnRev2Test {
    @Test
    fun theScreenLetsGoOfARemovedConversationItStillShows() {
        assertTrue(releaseRemovedVoiceConversation(7, removed = true, selectedConversationId = 7, originalNavigationRevision = 3, currentNavigationRevision = 3))
        // Not removed (a sync filled it): kept on screen.
        assertFalse(releaseRemovedVoiceConversation(7, removed = false, selectedConversationId = 7, originalNavigationRevision = 3, currentNavigationRevision = 3))
        // A newer conversation, or navigation since: left alone.
        assertFalse(releaseRemovedVoiceConversation(7, removed = true, selectedConversationId = 8, originalNavigationRevision = 3, currentNavigationRevision = 3))
        assertFalse(releaseRemovedVoiceConversation(7, removed = true, selectedConversationId = null, originalNavigationRevision = 3, currentNavigationRevision = 3))
        assertFalse(releaseRemovedVoiceConversation(7, removed = true, selectedConversationId = 7, originalNavigationRevision = 3, currentNavigationRevision = 4))
    }

    /** Rev. 4: the rig's journal decides what a recorded voice turn stores. */
    @Test
    fun theReceiptSaysWhatTheRigHolds() {
        assertEquals(VoiceReceipt.SAVED, readVoiceReceipt(pull = {}, present = { true }))
        assertEquals(VoiceReceipt.MISSING, readVoiceReceipt(pull = {}, present = { false }))
        assertEquals(VoiceReceipt.UNREAD, readVoiceReceipt(pull = { error("rig away") }, present = { false }))
        // A failed read after the turn had already come (an earlier sync): saved.
        assertEquals(VoiceReceipt.SAVED, readVoiceReceipt(pull = { error("rig away") }, present = { true }))
        // The check is made after the pull.
        var pulled = false
        assertEquals(VoiceReceipt.SAVED, readVoiceReceipt(pull = { pulled = true }, present = { pulled }))
    }

    /** Rev. 3 (P2.3a): a Stop (an already cancelled coroutine) still removes, decides and goes on. */
    @Test
    fun aStoppedTurnStillLetsGoAndFinishesItsCleanup() = kotlinx.coroutines.runBlocking {
        val screen = java.util.concurrent.Executors.newSingleThreadExecutor { r -> Thread(r, "screen") }
        val main = screen.asCoroutineDispatcher()
        try {
            for (alreadyCancelled in listOf(true, false)) {
                var removedOn: String? = null
                var decidedOn: String? = null
                var decided: Boolean? = null
                var restRan = false
                val job = launch(main) {
                    if (alreadyCancelled) coroutineContext[kotlinx.coroutines.Job]!!.cancel()
                    try {
                        if (!alreadyCancelled) kotlinx.coroutines.awaitCancellation()
                    } finally {
                        removeEmptyVoiceConversation(kotlinx.coroutines.Dispatchers.IO, {
                            removedOn = Thread.currentThread().name; Thread.sleep(50); true
                        }) { removed -> decided = removed; decidedOn = Thread.currentThread().name }
                        restRan = true
                    }
                }
                if (!alreadyCancelled) kotlinx.coroutines.delay(100)
                job.cancel(); job.join()
                assertEquals("decided after the removal ($alreadyCancelled)", true, decided)
                assertTrue("the rest of finally ran ($alreadyCancelled)", restRan)
                assertTrue("decided on the screen: $decidedOn", decidedOn.orEmpty().startsWith("screen"))
                assertTrue("removed off the screen: $removedOn", removedOn != null && !removedOn!!.startsWith("screen"))
            }
            // A removal that fails decides with false, and still goes on.
            var decided: Boolean? = null
            withContext(main) { removeEmptyVoiceConversation(kotlinx.coroutines.Dispatchers.IO, { error("disk") }) { decided = it } }
            assertEquals(false, decided)
        } finally {
            main.close()
        }
    }
}
