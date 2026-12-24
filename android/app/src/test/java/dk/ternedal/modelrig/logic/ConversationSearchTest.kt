package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.ui.chat.previewFromMarkdown
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ConversationSearchTest {
    private fun line(text: String, q: String) = ConversationSearch.line(text, q, ::previewFromMarkdown)

    @Test
    fun theLineShowsTheMatch() {
        assertEquals("Tag færgen til Bornholm", line("Tag **færgen** til Bornholm", "FÆRGEN"))
        val far = line("Indledning ".repeat(40) + "og så færgen kl. 8", "færgen")
        assertTrue(far, far.startsWith("… ") && "færgen kl. 8" in far)
        assertTrue(far, far.removePrefix("… ").startsWith("Indledning"))
        val long = line("x".repeat(300) + "færgen", "færgen")
        assertEquals("one long word: from the match", "… færgen", long)
        val link = line("Se [kortet](https://eksempel.dk/faerge) her", "eksempel.dk")
        assertTrue("a match only in an address: $link", "eksempel.dk" in link)
        assertTrue(line("Linje\n".repeat(200) + "færgen", "færgen").length <= 92)
    }

    @Test
    fun anAnswerForOtherWordsIsNotUsed() {
        val found = ConversationSearch.Found("fær", mapOf(1L to "a"))
        assertEquals(mapOf(1L to "a"), ConversationSearch.lines(found, " fær "))
        assertNull(ConversationSearch.lines(found, "færge"))
        assertNull(ConversationSearch.lines(null, "fær"))
    }
}
