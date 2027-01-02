package dk.ternedal.modelrig.ui

import dk.ternedal.modelrig.net.ModelRigException
import dk.ternedal.modelrig.net.RefusedAct
import dk.ternedal.modelrig.net.RigRefusal
import dk.ternedal.modelrig.net.RigRefusalText
import dk.ternedal.modelrig.net.RigRefusedException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * What the app says when the rig refuses a save in Viden.
 *
 * Neither sentence promises that nothing was sent (#2591). For a save: the rig proves the
 * lock again before every batch it embeds,
 * and a photo is read by a model before its text is embedded, so a save can be refused
 * part-way. What holds is that nothing was saved (the rig writes a source in one
 * transaction, when all of it is embedded), and that is what the sentence says.
 */
class SaveRefusalWordingTest {
    private val refusedSave = RigRefusedException(RigRefusal.EGRESS_LOCK, RefusedAct.SAVE)
    private val refusedMessage = RigRefusedException(RigRefusal.EGRESS_LOCK)

    @Test
    fun `a refused save has its own sentence, which does not say that nothing was sent`() {
        val sentence = RigRefusalText.of(RigRefusal.EGRESS_LOCK, RefusedAct.SAVE)
        assertEquals(RigRefusalText.EGRESS_LOCK_SAVE, sentence)
        assertEquals(sentence, refusedSave.message)
        assertTrue(sentence, sentence.contains("Ollama-låsen ikke er verificeret"))
        assertTrue(sentence, sentence.endsWith("Intet blev gemt."))
        assertFalse(sentence, sentence.contains("sendt"))
    }

    @Test
    fun `a refused message says it got no answer, not that nothing was sent`() {
        val sentence = RigRefusalText.of(RigRefusal.EGRESS_LOCK)
        assertTrue(sentence, sentence.contains("Ollama-låsen ikke er verificeret"))
        assertTrue(sentence, sentence.endsWith("Der kom intet svar."))
        assertFalse(sentence, sentence.contains("sendt"))
    }

    @Test
    fun `a refusal after part of the answer has its own sentence`() {
        val sentence = RigRefusalText.of(RigRefusal.EGRESS_LOCK, RefusedAct.MESSAGE_AFTER_CONTENT)
        assertEquals(RigRefusalText.EGRESS_LOCK_INTERRUPTED, sentence)
        assertTrue(sentence, sentence.contains("Ollama-låsen ikke er verificeret"))
        assertFalse(sentence, sentence.contains("intet svar"))
        assertFalse(sentence, sentence.contains("sendt"))
    }

    @Test
    fun `a refused message keeps the sentence it had`() {
        assertSame(RefusedAct.MESSAGE, refusedMessage.act)
        assertEquals(RigRefusalText.EGRESS_LOCK, refusedMessage.message)
        assertEquals(RigRefusalText.EGRESS_LOCK, RigRefusalText.of(RigRefusal.EGRESS_LOCK))
        assertEquals(RigRefusalText.EGRESS_LOCK, safeErrorText(refusedMessage, "x"))
        assertEquals(RigRefusalText.EGRESS_LOCK, refusalTextOr(refusedMessage, "x"))
    }

    @Test
    fun `wherever a failure is shown, a refused save is worded from its code`() {
        assertEquals(RigRefusalText.EGRESS_LOCK_SAVE, safeErrorText(refusedSave, "Indlæsning fejlede."))
        assertEquals(RigRefusalText.EGRESS_LOCK_SAVE, refusalTextOr(refusedSave, "Kunne ikke gemme i Dokumenter."))
        assertFalse("still not a message the app shows verbatim", hasAppAuthoredMessage(refusedSave))
    }

    @Test
    fun `refusalTextOr keeps the one sentence for every other failure`() {
        val others = listOf(
            ModelRigException("PDF ingest failed (502)"),
            ModelRigException("ingest failed (403)"),
            UserFacingException("filen er tom"),
            java.io.IOException("failed to connect to /10.0.0.5:8080"),
            IllegalStateException("kunne ikke laese filen"),
        )
        for (err in others) {
            assertEquals(err.toString(), "Kunne ikke gemme i Dokumenter.", refusalTextOr(err, "Kunne ikke gemme i Dokumenter."))
        }
    }

    // ---- the screens: AppUi.kt is not run by a unit test, so its source is pinned ------------------

    private val main = File("src/main/java/dk/ternedal/modelrig")
    private val appUi = File(main, "ui/AppUi.kt").readText()

    @Test
    fun `every place that words a refusal passes on what was refused`() {
        val wordings = main.walkTopDown().filter { it.extension == "kt" }
            .flatMap { f -> Regex("""RigRefusalText\.of\(err\.refusal[^)]*\)""").findAll(f.readText()).map { f.name to it.value } }
            .toList()
        assertEquals(
            "the chat screen's wording and safeErrorText",
            listOf("AppUi.kt" to "RigRefusalText.of(err.refusal, err.act)", "SafeErrorText.kt" to "RigRefusalText.of(err.refusal, err.act)", "SafeErrorText.kt" to "RigRefusalText.of(err.refusal, err.act)"),
            wordings.sortedBy { it.first },
        )
    }

    @Test
    fun `every save in Viden words its failure through a function that knows a refusal`() {
        val saves = Regex("""\.ingest(Text|Pdf|Image|Docx|Pptx|Html)\(""").findAll(appUi).toList()
        assertEquals("the save calls in the screens", 17, saves.size)
        val wordedBy = saves.map { call ->
            val failure = appUi.indexOf("onFailure", call.range.first)
            assertTrue("no failure branch after ${call.value}", failure >= 0)
            // What is shown has to BE the function's answer: comments are taken out, and the
            // call has to be what is assigned (a call whose answer is dropped does not count).
            val tail = appUi.substring(failure, failure + 400).lines().joinToString("\n") { it.substringBefore("//") }
            val shown = Regex("""\b\w+ = (friendlyError\(it\)|safeErrorText\(it, |refusalTextOr\(it, )""").find(tail)
                ?: throw AssertionError("the failure after ${call.value} is not worded by a function that knows a refusal:\n$tail")
            shown.groupValues[1]
        }
        // The attach button, the share sheet, the photo button and the knowledge screen.
        assertEquals(setOf("friendlyError(it)", "safeErrorText(it, ", "refusalTextOr(it, "), wordedBy.toSet())
    }

    @Test
    fun `the share sheet says a refusal as a refusal and everything else as before`() {
        assertTrue(appUi.contains("""ingestError = refusalTextOr(it, "Kunne ikke gemme i Dokumenter.")"""))
        assertFalse("the fixed sentence for every failure is gone", appUi.contains("""ingestError = "Kunne ikke gemme i Dokumenter.""""))
    }
}
