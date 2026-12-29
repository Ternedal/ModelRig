package dk.ternedal.modelrig.desktop

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** A 403 is explained as the tool layer only where the tools were asked for. */
class ForbiddenTextTest {
    @Test
    fun onlyTheToolsAreExplainedAsTheTools() {
        for (what in listOf("tools chat", "tools confirm")) {
            assertEquals(ForbiddenText.TOOLS_REFUSED, ForbiddenText.of("$what failed (403)"))
        }
        for (what in listOf("tools audit", "models", "pull", "delete", "rag chat", "chat")) {
            val said = ForbiddenText.of("$what failed (403)")!!
            assertEquals(ForbiddenText.REFUSED, said)
            assertFalse(said.contains("KALIV_") || said.contains("ool-lag"))
            assertFalse(said.startsWith("Rig'en"), "the message does not say who refused")
        }
    }

    @Test
    fun theRigsOwnWordsAreStillNamedAsTheCause() {
        assertEquals(ForbiddenText.TOOL_LAYER_OFF, ForbiddenText.of("the tool layer is disabled"))
    }

    @Test
    fun anotherStatusIsNotTouched() {
        for (other in listOf("models failed (401)", "tools chat failed (503)", "models failed (4031)", "403", "")) {
            assertNull(ForbiddenText.of(other))
        }
    }

    /** Read as the user reads it: the switch is something to look at, not what happened. */
    @Test
    fun aBareStatusDoesNotSayThatTheToolLayerIsOff() {
        val said = ForbiddenText.of("tools chat failed (403)")!!
        assertFalse(said.contains("er slået fra"))
        assertTrue(said.contains("Tjek") && said.contains("KALIV_TOOLS_ENABLED=1"))
        assertTrue(ForbiddenText.of("the tool layer is disabled")!!.contains("er slået fra"))
    }

    @Test
    fun theHintUsesIt() {
        assertEquals(ForbiddenText.REFUSED, apiErrorHint("delete failed (403)"))
        assertEquals(ForbiddenText.TOOLS_REFUSED, apiErrorHint("tools chat failed (403)"))
        assertEquals(ForbiddenText.REFUSED, apiErrorHint("all chat sources failed: chat failed (403)"))
    }
}
