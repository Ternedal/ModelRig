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

    /** The screen: one pure step from the saved rows (rev. 1, N2), and the retry reuses the id. */
    @Test
    fun theChatScreenRestoresIdsAndOffersTheRetry() {
        val ui = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val load = ui.indexOf("dk.ternedal.modelrig.logic.ReopenRetry.restore(msgs, busy, deletedOnRig, ::stripEmojis).forEach { r ->")
        assertTrue(load > 0)
        assertTrue(ui.substring(load, load + 300)
            .contains("Msg(r.role, r.text, at = null, mediaJobs = r.mediaJobs, clientMessageId = r.clientMessageId, error = r.error),"))
        assertEquals("one restore", 1, Regex("""ReopenRetry\.restore\(""").findAll(ui).count())
        assertEquals("no second offer", 0, Regex("""ReopenRetry\.offers\(""").findAll(ui).count())
        // The bubble is an error bubble: it offers retry, and retry sends under the saved id.
        assertTrue(ui.contains("onRetry = if (m.error) ({ retry(i) }) else null,"))
        assertTrue(ui.contains("Triple(db.conversationMeta(openConvId), db.loadMessagesWithMedia(openConvId), db.isRigDeleted(openConvId))"))
    }

    /**
     * P2.1 on #2650 (with #2649): the retry sends the retried message's own id on every route,
     * so a tool message retried after a reopen is recorded with its id and the rig's fences apply
     * before the worker (a chosen chain: confirmation_in_progress; an answer: turn_already_recorded;
     * one chain per turn). A route change between the message and its retry keeps the id too.
     */
    @Test
    fun aRetryNamesTheRetriedMessageOnEveryRoute() {
        val ui = java.io.File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val start = ui.indexOf("val userMessageId = userMsg.clientMessageId ?: dk.ternedal.modelrig.net.ConversationClient.newMessageId()")
        assertTrue(start > 0)
        val retry = ui.substring(start, ui.indexOf("// The reply saved is the turn's own (TurnOwner), not read back from the list.", start))
        // Tools (recorded, #2649), document and chat routes all take that id.
        assertTrue("tools", retry.contains("conversationRef = convRef, userMessageId = userMessageId, userText = t,"))
        assertTrue("document", Regex("""RecordedRigTurn\.rag\([^)]*userMessageId""", RegexOption.DOT_MATCHES_ALL).containsMatchIn(retry))
        assertTrue("chat", Regex("""RecordedRigTurn\.run\([^)]*userMessageId""", RegexOption.DOT_MATCHES_ALL).containsMatchIn(retry))
    }
}
