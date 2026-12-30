package dk.ternedal.modelrig.logic

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** A 403 is explained as the tool layer only where the tools were asked for. */
class RigForbiddenTextTest {
    @Test
    fun onlyTheToolsAreExplainedAsTheTools() {
        for (what in listOf("tools chat", "confirm")) {
            assertEquals(RigForbiddenText.TOOLS_REFUSED, RigForbiddenText.of("$what failed (403)"))
        }
        for (what in listOf("tools list", "tools toggle", "conversation list", "models", "devices", "rag chat", "chat")) {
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

    /** Read as the user reads it: the switch is something to look at, not what happened. */
    @Test
    fun aBareStatusDoesNotSayThatTheToolLayerIsOff() {
        val said = RigForbiddenText.of("tools chat failed (403)")!!
        assertFalse(said.contains("er slået fra"))
        assertTrue(said.contains("Tjek") && said.contains("KALIV_TOOLS_ENABLED=1"))
        assertTrue(RigForbiddenText.of("the tool layer is disabled")!!.contains("er slået fra"))
    }

    /** The mapping is private to a Compose file, so its order is read in the source. */
    @Test
    fun theChatAsksForThisSentenceAfterTheClouds() {
        val source = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()
        val body = source.substringAfter("private fun friendlyError(msg: String): String {").substringBefore("\n}\n")
        val cloud = body.indexOf("CloudFailureText.of(msg)?.let { return it }")
        val rig = body.indexOf("RigForbiddenText.of(msg)?.let { return it }")
        assertTrue(cloud in 0 until rig)
        assertTrue(rig < body.indexOf("msg.contains("))
        assertFalse(body.contains("(403)"))
    }
}
