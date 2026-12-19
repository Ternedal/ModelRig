package dk.ternedal.modelrig.logic

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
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

    @Test
    fun aRecordedTurnSavesTheRigsFinalReply() {
        assertEquals("Goddag, hvordan går det?", voiceReplyToSave(true, " Goddag, hvordan går det? ", "Goddag"))
        // A complete turn without chunks still saves its reply.
        assertEquals("Goddag!", voiceReplyToSave(true, "Goddag!", ""))
        // Unrecorded: the earlier contract (the spoken chunks).
        assertEquals("Goddag", voiceReplyToSave(false, "Goddag, hvordan går det?", " Goddag "))
        // No done (not a finished turn): the chunks, as before.
        assertEquals("Go", voiceReplyToSave(true, null, "Go"))
    }
}
