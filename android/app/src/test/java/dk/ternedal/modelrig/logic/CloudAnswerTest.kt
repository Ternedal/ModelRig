package dk.ternedal.modelrig.logic

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CloudAnswerTest {
    private val marks = mutableListOf<CloudAnswer>()
    private val words = mutableListOf<String>()
    private fun deltas(fallback: Boolean = false) = CloudAnswer.marking("m:cloud", fallback, { marks += it }, { words += it })

    @Test
    fun theFirstWordsMarkTheAnswerOnce() {
        val d = deltas()
        d("Hej"); d(" Anders")
        assertEquals(listOf(CloudAnswer("m:cloud", false)), marks)
        assertEquals(listOf("Hej", " Anders"), words)
    }

    /** A stream that breaks off after a word is still the cloud's word. */
    @Test
    fun aBrokenAnswerIsMarkedAndAnEmptyOneIsNot() {
        deltas()("")
        assertTrue(marks.isEmpty())
        runCatching { deltas(fallback = true).let { it("Halv"); error("connection lost") } }
        assertEquals(listOf(CloudAnswer("m:cloud", true)), marks)
    }

    @Test
    fun theChoiceAndTheFallbackReadDifferently() {
        assertEquals("☁ Ollama Cloud · m:cloud", CloudAnswer("m:cloud", false).label)
        assertEquals("☁ via cloud (rig utilgængelig)", CloudAnswer("m:cloud", true).label)
    }

    /** "Nothing happens, and it is refused" only while no decision was sent. */
    @Test
    fun theCardPromisesARefusalOnlyBeforeADecision() {
        for (left in listOf(-1, 0, 1, 60)) for (sent in listOf(false, true)) for (busy in listOf(false, true)) {
            val text = ToolConfirmationPolicy.clockText(left, sent, busy)
            assertEquals("$left $sent $busy", left > 0 && !sent && !busy, "afvist" in text)
            assertEquals("$left $sent $busy", busy, "Beslutningen er sendt" in text)
        }
        assertFalse(ToolConfirmationPolicy.clockText(9, true, false) == ToolConfirmationPolicy.clockText(9, false, false))
    }
}
