package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationGoneException
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/**
 * U1-S3c (P1.1 on #2629): every sending path checks the database before anything leaves
 * the phone. The check itself, and a source guard that every send call in AppUi.kt sits
 * after a check in the same block (the Compose paths have no UI test).
 */
class RigReadOnlyTest {
    @Test
    fun aMarkedConversationIsRefusedLocally() {
        RigReadOnly.check({ false }, 1L)
        RigReadOnly.check({ true }, null) // a new conversation is not marked
        try {
            RigReadOnly.check({ it == 7L }, 7L)
            fail("a marked conversation passed")
        } catch (e: ConversationGoneException) {
            assertFalse("a local refusal says nothing new about the rig", e.fromRig)
        }
    }

    private val appUi = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt")

    // Every call that sends a turn, a voice turn or a card decision.
    private val sends = listOf(
        ".voiceConverseStream(", ".toolsConfirm(", ".ragChatStream(", ".toolsChatStream(",
        "CloudClient(key).chatStream(", "RecordedRigTurn.run(", "RecordedRigTurn.tools(",
    )

    @Test
    fun everySendInAppUiFollowsAReadOnlyCheck() {
        val lines = appUi.readLines()
        var checked = 0
        for ((i, line) in lines.withIndex()) {
            if (sends.none { line.contains(it) }) continue
            checked++
            // The nearest check above it, within the same send block (120 lines).
            val window = lines.subList(maxOf(0, i - 120), i)
            assertTrue(
                "line ${i + 1} sends without a RigReadOnly.check before it: ${line.trim()}",
                window.any { it.contains("RigReadOnly.check(db::isRigDeleted") },
            )
        }
        assertTrue("the guard found no sends; the list is stale", checked >= 10)
        assertEquals(4, appUi.readText().split("RigReadOnly.check(db::isRigDeleted").size - 1)
    }
}
