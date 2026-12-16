package dk.ternedal.modelrig.desktop.net

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * What the app says when the rig refuses a message (#2591).
 *
 * The sentence used to end "Intet blev sendt til modellen på rig'en". The worker proves the
 * lock again before every call it makes to Ollama, and one request can make more than one
 * (document chat embeds the question before it generates the answer), so a refusal can come
 * after an earlier call went to the model. What holds in every case is that the message got
 * no answer, and that is what the sentence says.
 */
class RefusalWordingTest {
    @Test
    fun `a refused message says it got no answer, not that nothing was sent`() {
        val sentence = RigRefusalText.of(RigRefusal.EGRESS_LOCK)
        assertEquals(RigRefusalText.EGRESS_LOCK, sentence)
        assertTrue(sentence.contains("Ollama-låsen ikke er verificeret"), sentence)
        assertTrue(sentence.endsWith("Der kom intet svar."), sentence)
        assertFalse(sentence.contains("sendt"), sentence)
    }

    @Test
    fun `a refusal after part of the answer has its own sentence`() {
        val sentence = RigRefusalText.of(RigRefusal.EGRESS_LOCK, afterContent = true)
        assertEquals(RigRefusalText.EGRESS_LOCK_INTERRUPTED, sentence)
        assertEquals(sentence, RigRefusedException(RigRefusal.EGRESS_LOCK, afterContent = true).message)
        assertTrue(sentence.contains("Ollama-låsen ikke er verificeret"), sentence)
        assertFalse(sentence.contains("intet svar"), sentence)
        assertFalse(sentence.contains("sendt"), sentence)
    }

    @Test
    fun `the answered-then-refused turn keeps its own sentence`() {
        assertFalse(RigRefusalText.EGRESS_LOCK_FOLLOW_UP.contains("sendt"))
        assertTrue(RigRefusalText.EGRESS_LOCK_FOLLOW_UP != RigRefusalText.EGRESS_LOCK)
    }
}
