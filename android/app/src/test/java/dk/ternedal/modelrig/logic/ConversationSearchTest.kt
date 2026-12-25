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

    /** P2.3b on #2705: one kind of space, whatever stands in the message and however it is formatted. */
    @Test
    fun everyKindOfSpaceIsOneSpace() {
        for (gap in listOf(" ", "\t", "\r", "\n", "\r\n", "\u00a0", "\u2009", " \t ", "\n\t")) {
            for (text in listOf("den${gap}**sene**${gap}færge", "den${gap}sene${gap}færge", "- den${gap}`sene`${gap}[færge](https://x.dk)")) {
                assertTrue(text, "den sene færge" in line(text, "den${gap}sene færge")!!)
            }
            assertTrue(ConversationSearch.inTitle("den${gap}sene", ConversationSearch.words("Den  sene")))
        }
    }

    /** P2.3a on #2705: whatever ignoreCase calls equal is found, for every character there is a partner for. */
    @Test
    fun theQuickNoNeverRefusesAMatch() {
        val missed = mutableListOf<String>()
        val partners = HashMap<Char, MutableSet<Char>>()
        val all = (Char.MIN_VALUE..Char.MAX_VALUE).filterNot { it.isSurrogate() }
        for (c in all) partners.getOrPut(Character.toLowerCase(Character.toUpperCase(c))) { mutableSetOf() }.add(c)
        var pairs = 0
        for (group in partners.values) if (group.size > 1) for (c in group) for (q in group) {
            val text = "før x${c}x **efter**"
            val asked = ConversationSearch.words("x${q}x efter")
            if (!previewFromMarkdown(text).contains(asked, ignoreCase = true)) continue
            pairs++
            if (line(text, asked) == null) missed.add("%04x/%04x".format(c.code, q.code))
        }
        assertTrue("$pairs", pairs > 2000)
        assertEquals(emptyList<String>(), missed)
        assertTrue("the case from the review", line("x\u0345", "x\u03b9") != null)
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
