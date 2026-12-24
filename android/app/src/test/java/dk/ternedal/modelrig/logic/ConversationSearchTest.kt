package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.ui.chat.previewFromMarkdown
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ConversationSearchTest {
    private fun line(text: String, q: String) = ConversationSearch.line(text, ConversationSearch.words(q), ::previewFromMarkdown)

    @Test
    fun theLineShowsTheWholeMatch() {
        assertEquals("Tag færgen til Bornholm", line("Tag **færgen** til Bornholm", "FÆRGEN"))
        val far = line("Indledning ".repeat(40) + "og så færgen kl. 8", "færgen")!!
        assertEquals("… og så færgen kl. 8", far)
        assertEquals("one long word: from the match", "… færgen", line("x".repeat(300) + "færgen", "færgen"))
        val phrase = "et ganske langt citat ".repeat(12).trim()
        for (text in listOf(phrase, "Hør her: $phrase og mere", "ord ".repeat(100) + phrase + " slut".repeat(100))) {
            assertTrue(text, phrase in line(text, phrase)!!)
        }
        val cut = line("Linje\n".repeat(200) + "færgen" + "\nLinje".repeat(200), "færgen")!!
        assertTrue(cut, "færgen" in cut && cut.startsWith("… ") && cut.endsWith(" …") && cut.length < 100)
    }

    @Test
    fun aPhraseIsFoundAcrossFormattingAndLineBreaks() {
        for (text in listOf("den **sene** færge", "den\nsene\n\nfærge", "- den *sene* `færge`", "den [sene](https://x.dk/y) færge", "# den sene  færge", "```kotlin\nden sene færge\n```")) {
            assertTrue(text, "den sene færge" in line(text, " den  sene\nfærge ")!!)
        }
        assertTrue("inside a word", "færge" in line("fær**ge**n", "færge")!!)
        assertTrue("a match only in an address", "eksempel.dk" in line("Se [kortet](https://eksempel.dk/faerge) her", "eksempel.dk")!!)
        assertTrue("signs alone", "%" in line("100 % dækning", "%")!!)
        assertNull(line("den tidlige færge", "sene færge"))
        assertNull(line("noget", "  "))
    }
}
