package dk.ternedal.modelrig.logic

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** U1-S3c-3 (owner decision 19/12): "Prøv igen" for an unanswered message after a reopen. */
class ReopenRetryTest {
    @Test
    fun onlyAnUnansweredLastMessageIsOfferedARetry() {
        assertTrue(ReopenRetry.offers(listOf("user"), busy = false, rigDeleted = false))
        assertTrue(ReopenRetry.offers(listOf("user", "assistant", "user"), busy = false, rigDeleted = false))
        assertFalse("answered", ReopenRetry.offers(listOf("user", "assistant"), busy = false, rigDeleted = false))
        assertFalse("empty", ReopenRetry.offers(emptyList(), busy = false, rigDeleted = false))
        assertFalse("a turn is running", ReopenRetry.offers(listOf("user"), busy = true, rigDeleted = false))
        assertFalse("deleted on the rig", ReopenRetry.offers(listOf("user"), busy = false, rigDeleted = true))
    }

    /** The screen: ids restored for user rows, the bubble only from the rule, retry reuses the id. */
    @Test
    fun theChatScreenRestoresIdsAndOffersTheRetry() {
        val ui = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        assertTrue(ui.contains("clientMessageId = if (m.role == \"user\") m.clientId else null,"))
        val offer = ui.indexOf("dk.ternedal.modelrig.logic.ReopenRetry.offers(msgs.map { it.role }, busy, deletedOnRig)")
        assertTrue(offer > 0)
        assertTrue(ui.substring(offer, offer + 300)
            .contains("messages.add(Msg(\"assistant\", dk.ternedal.modelrig.logic.ReopenRetry.TEXT, error = true, at = null))"))
        assertEquals("one offer", 1, Regex("""ReopenRetry\.offers\(""").findAll(ui).count())
        // The bubble is an error bubble: it offers retry, and retry sends under the saved id.
        assertTrue(ui.contains("onRetry = if (m.error) ({ retry(i) }) else null,"))
        assertTrue(ui.contains("val userMessageId = userMsg.clientMessageId ?: dk.ternedal.modelrig.net.ConversationClient.newMessageId()"))
        // Read inside the load, with the deletion mark, on IO.
        assertTrue(ui.contains("Triple(db.conversationMeta(openConvId), db.loadMessagesWithMedia(openConvId), db.isRigDeleted(openConvId))"))
    }
}
