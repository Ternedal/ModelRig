package dk.ternedal.modelrig.desktop

import java.security.MessageDigest
import kotlin.test.Test
import kotlin.test.assertEquals

/** U4-P3: the same Kaliv by default on Windows and on Android. */
class KalivPersonaTest {
    private fun sha(text: String) =
        MessageDigest.getInstance("SHA-256").digest(text.toByteArray()).joinToString("") { "%02x".format(it) }

    /** The checksum that Android's KalivPersonaTest holds its own copy to. */
    @Test
    fun theDefaultIsAndroidsLetterForLetter() =
        assertEquals("d4d0cc233ea98e2015f60107cf5c69aed6c0d89d7ee252396d75ce49bc6c623a", sha(KalivPersona.DEFAULT))

    @Test
    fun nothingStoredAndTheOldDefaultAreTheDefault() {
        val old = javaClass.getResource("/persona-before-u4p3.txt")!!.readText()
        for (stored in listOf(null, "", " \n", old, "$old\n")) assertEquals(KalivPersona.DEFAULT, KalivPersona.orDefault(stored))
    }

    @Test
    fun theUsersOwnWordsAreLeftAsTheyAre() {
        val old = javaClass.getResource("/persona-before-u4p3.txt")!!.readText()
        for (own in listOf("Svar som en pirat.", "  Kort. \n", "$old\nOg vær sjov.", KalivPersona.DEFAULT)) {
            assertEquals(own, KalivPersona.orDefault(own))
        }
    }
}
