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

    /** Rev. 4/5: the rig's journal decides, and no stronger than the read allows. */
    @Test
    fun theReceiptSaysWhatTheRigHolds() {
        fun r(read: () -> Boolean, user: Boolean, reply: Boolean) = readVoiceReceipt(read, { user }, { reply })
        assertEquals(VoiceReceipt.SAVED, r({ true }, user = true, reply = true))
        // P2.4e: one of the two (the transcript kept alone, or a page short): kept, not saved.
        assertEquals(VoiceReceipt.PARTIAL, r({ true }, user = true, reply = false))
        assertEquals(VoiceReceipt.PARTIAL, r({ false }, user = true, reply = false))
        assertEquals(VoiceReceipt.PARTIAL, r({ true }, user = false, reply = true))
        // P2.4d: absent is MISSING only after a complete read.
        assertEquals(VoiceReceipt.MISSING, r({ true }, user = false, reply = false))
        assertEquals(VoiceReceipt.UNREAD, r({ false }, user = false, reply = false))
        assertEquals(VoiceReceipt.UNREAD, r({ error("rig away") }, user = false, reply = false))
        assertEquals(VoiceReceipt.SAVED, r({ error("rig away") }, user = true, reply = true))
        assertEquals(VoiceReceipt.PARTIAL, r({ false }, user = false, reply = true))
        assertEquals(VoiceReceipt.PARTIAL, r({ error("rig away") }, user = true, reply = false))
        // The checks are made after the read.
        var pulled = false
        assertEquals(VoiceReceipt.SAVED, readVoiceReceipt({ pulled = true; true }, { pulled }, { pulled }))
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
                // The body must have started before the cancel below: a job cancelled before it
                // starts never runs its body, and the test would then prove nothing (a race).
                val started = kotlinx.coroutines.CompletableDeferred<Unit>()
                val job = launch(main) {
                    started.complete(Unit)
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
                started.await()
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
