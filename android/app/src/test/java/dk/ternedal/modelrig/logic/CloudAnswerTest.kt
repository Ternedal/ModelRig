package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ModelRigClient
import dk.ternedal.modelrig.net.ToolTurn
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CloudAnswerTest {
    private val marks = mutableListOf<CloudAnswer>()
    private val got = mutableListOf<String>()
    private fun words(fallback: Boolean = false) = CloudWords(fallback, { marks += it }, { got += it })

    @Test
    fun theFirstWordsMarkTheAnswerOnce() {
        val w = words()
        w.add("m:cloud", "Hej"); w.add("m:cloud", " Anders")
        assertEquals(listOf(CloudAnswer("m:cloud", false)), marks)
        assertEquals(listOf("Hej", " Anders"), got)
    }

    /** A stream that breaks off after a word is still the cloud's word. */
    @Test
    fun aBrokenAnswerIsMarkedAndAnEmptyOneIsNot() {
        words().add("m:cloud", "")
        assertTrue(marks.isEmpty())
        runCatching { words(fallback = true).add("m:cloud", "Halv"); error("connection lost") }
        assertEquals(listOf(CloudAnswer("m:cloud", true)), marks)
    }

    @Test
    fun theMarkIsNotShownOnAnErrorOrBesideNoWords() {
        val by = CloudAnswer("m:cloud", false)
        assertEquals("☁ Ollama Cloud · m:cloud", CloudAnswer.shown(by, error = false, text = "Hej"))
        assertEquals("☁ via cloud (rig utilgængelig)", CloudAnswer.shown(by.copy(fallback = true), error = false, text = "Hej"))
        assertNull(CloudAnswer.shown(by, error = true, text = "Fejl"))
        assertNull("an emoji-only answer ends up empty", CloudAnswer.shown(by, error = false, text = " "))
        assertNull(CloudAnswer.shown(null, error = false, text = "Hej"))
    }

    /** A tool turn as the rig sends it, through the real client's parser. */
    private fun turn(extra: String, answer: String = "Svar."): ToolTurn {
        val server = MockWebServer().apply { start() }
        try {
            server.enqueue(MockResponse().setBody("""{"status":"answered","answer":"$answer"$extra}"""))
            return ModelRigClient(server.url("/").toString().trimEnd('/'), "t").toolsConfirm("c", true)
        } finally {
            server.shutdown()
        }
    }

    @Test
    fun aToolAnswerIsTheCloudsOnlyWhenTheRigSaysSo() {
        assertEquals(CloudAnswer("m", false, onRig = true), CloudAnswer.ofTool(turn(""","origin":"cloud""""), "m"))
        assertEquals(CloudAnswer("m", false, onRig = true), CloudAnswer.ofTool(turn(""","origin":"cloud","answer_fallback":null"""), "m"))
        for ((why, extra) in listOf(
            // The app sends no cloud address when the key is gone; the rig then answers "local".
            "local, or the cloud key was gone" to ""","origin":"local"""",
            "an older rig" to "",
            "an unknown origin" to ""","origin":"elsewhere"""",
            "the rig's receipt" to ""","origin":"cloud","answer_fallback":"model_unavailable"""",
            "a code this app does not know" to ""","origin":"cloud","answer_fallback":"new_code"""",
            "a receipt with a refusal" to
                ""","origin":"cloud","answer_fallback":"egress_lock_unverified","refusal":{"reason":"egress_lock_unverified","detail":"x"}""",
            "the timer's fixed text" to ""","origin":"cloud","answer_source":"client_action"""",
        )) assertNull(why, CloudAnswer.ofTool(turn(extra), "m"))
        assertEquals(CloudAnswer("m", false), CloudAnswer.ofVoice(true, "m", "Svar"))
        for ((why, by) in listOf(
            "the rig answered" to CloudAnswer.ofVoice(false, "m", "Svar"),
            "no model named" to CloudAnswer.ofVoice(true, " ", "Svar"),
            "no model at all" to CloudAnswer.ofVoice(true, null, "Svar"),
            "nothing said" to CloudAnswer.ofVoice(true, "m", " "),
        )) assertNull(why, by)
        assertNull("no words", CloudAnswer.ofTool(turn(""","origin":"cloud"""", answer = " "), "m"))
    }

    /** Every state of the card, by what the user is told. */
    @Test
    fun theCardClaimsOnlyWhatThePhoneKnows() {
        val counting = "Udløber om 9 s — sker der intet, bliver handlingen afvist."
        val unknown = "Udfaldet er ikke bekræftet — tryk igen for at få riggens svar."
        fun text(left: Int, card: String?, decided: String? = null, working: String? = null) =
            ToolConfirmationPolicy.clockText(left, card, decidedFor = decided, workingOn = working)

        assertEquals("untouched", counting, text(9, "a"))
        assertEquals("expired untouched", ToolConfirmationPolicy.LOCAL_EXPIRY_TEXT, text(0, "a"))
        for (left in listOf(9, 0, -1)) {
            // Local checks and the request look the same from here, so nothing is said to be sent.
            assertEquals("in progress", "Behandler din beslutning …", text(left, "a", decided = "a", working = "a"))
            assertEquals("answer lost, or stopped locally", unknown, text(left, "a", decided = "a"))
        }
        assertEquals("another card's decision", counting, text(9, "a", decided = "b", working = "b"))
        assertEquals("no id: null is not a match", counting, text(9, null))
        for (left in listOf(9, 0)) for (d in listOf(null, "a")) for (w in listOf(null, "a")) {
            assertTrue("never claims it was sent", "sendt" !in text(left, "a", d, w))
        }
    }
}
