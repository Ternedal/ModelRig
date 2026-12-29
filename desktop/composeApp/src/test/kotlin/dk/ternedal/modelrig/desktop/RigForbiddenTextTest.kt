package dk.ternedal.modelrig.desktop

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull

/** A 403 is explained as the tool layer only where the tools were asked for. */
class RigForbiddenTextTest {
    @Test
    fun onlyTheToolsAreExplainedAsTheTools() {
        for (what in listOf("tools chat", "tools confirm", "tools audit")) {
            assertEquals(RigForbiddenText.TOOLS_REFUSED, RigForbiddenText.of("$what failed (403)"))
        }
        for (what in listOf("models", "pull", "delete", "rag chat", "chat")) {
            val said = RigForbiddenText.of("$what failed (403)")!!
            assertEquals(RigForbiddenText.REFUSED, said)
            assertFalse(said.contains("KALIV_") || said.contains("ool-lag"))
        }
    }

    @Test
    fun theRigsOwnWordsAreStillNamedAsTheCause() {
        assertEquals(RigForbiddenText.TOOL_LAYER_OFF, RigForbiddenText.of("the tool layer is disabled"))
    }

    @Test
    fun anotherStatusIsNotTouched() {
        for (other in listOf("models failed (401)", "tools chat failed (503)", "models failed (4031)", "403", "")) {
            assertNull(RigForbiddenText.of(other))
        }
    }

    @Test
    fun theHintUsesIt() {
        assertEquals(RigForbiddenText.REFUSED, apiErrorHint("delete failed (403)"))
        assertEquals(RigForbiddenText.TOOLS_REFUSED, apiErrorHint("tools chat failed (403)"))
        assertEquals(RigForbiddenText.REFUSED, apiErrorHint("all chat sources failed: chat failed (403)"))
    }
}
