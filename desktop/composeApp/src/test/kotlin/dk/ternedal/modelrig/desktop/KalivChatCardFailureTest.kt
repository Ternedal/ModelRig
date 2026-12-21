package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.DesktopMediaJobRef
import dk.ternedal.modelrig.desktop.net.DesktopMediaKind
import dk.ternedal.modelrig.desktop.net.ToolsException
import java.io.File
import java.io.IOException
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * The normal chat's confirmation card (App.kt) follows the same worker semantics as
 * the agent cockpit (#2524): 410/409/400 release the card with the rig's outcome and
 * save any media it carries; only an unresolved failure keeps the card -- with its
 * media. Before, every failure kept the modal card, and a consumed confirmation (409)
 * could never be retried away: the chat was locked until restart.
 */
class KalivChatCardFailureTest {
    private val jobs = listOf(
        DesktopMediaJobRef("0123456789abcdef0123456789abcdef", DesktopMediaKind.IMAGE),
        DesktopMediaJobRef("fedcba9876543210fedcba9876543210", DesktopMediaKind.VIDEO),
    )

    private fun status(code: Int) = ToolsException("confirm failed ($code)", status = code)

    @Test
    fun terminalFailuresReleaseTheCardAndKeepItsMedia() {
        for (code in listOf(410, 409, 400)) {
            val f = chatCardFailure(status(code), jobs)
            assertFalse(f.keepCard, "$code")
            assertEquals(jobs, f.jobs, "$code: media carried by the card is saved, never dropped")
            val text = f.message!!
            assertTrue(text.isNotBlank())
            if (code == 410) assertTrue(text.contains("ikke udført")) else {
                assertTrue(text.contains("kan ikke bekræftes"), "$code")
                assertFalse(text.contains("ikke udført") || text.contains("Udført"), "$code: no outcome claimed")
            }
        }
    }

    @Test
    fun unresolvedFailuresKeepCardAndMedia() {
        for (err in listOf<Throwable>(IOException("reset"), status(500), status(502), status(503), RuntimeException("x"))) {
            val f = chatCardFailure(err, jobs)
            assertTrue(f.keepCard, err.toString())
            assertNull(f.message)
            assertTrue(f.jobs.isEmpty(), "kept media stays on the card, not saved twice")
        }
    }

    @Test
    fun releaseWithoutMediaSavesJustTheLine() {
        val f = chatCardFailure(status(409), emptyList())
        assertFalse(f.keepCard)
        assertTrue(f.jobs.isEmpty())
    }

    /**
     * App.kt: the failure branch uses the policy. The media the card carries is taken from the
     * policy (failure.jobs) before anything changes, so it is shown and saved with the line in any
     * order. #2658 (ChatGPT 6440338800 P2-A3b): the card is released as the rig has it BEFORE the
     * save; the old order (save, then release) left a card the rig no longer holds on screen when
     * the save failed, and every new decision on it got 409 again.
     */
    @Test
    fun appWiring() {
        val src = File("src/main/kotlin/dk/ternedal/modelrig/desktop/App.kt").readText()
        val failure = src.substring(src.indexOf("fun decide(approve: Boolean)"))
            .let { it.substring(it.indexOf("}.onFailure { e ->"), it.indexOf("busy = false")) }
        assertTrue(failure.contains("chatCardFailure(e, pendingCardJobs)"))
        val keep = failure.substring(failure.indexOf("if (failure.keepCard)"), failure.indexOf("} else {"))
        assertFalse(keep.contains("pendingCard = null") || keep.contains("pendingCardJobs = emptyList()"))
        val release = failure.substring(failure.indexOf("} else {"))
        val save = release.indexOf("db.addMessage(cid, \"assistant\", text, DesktopMediaContract.encodeRefs(jobs))")
        assertTrue(save >= 0)
        assertTrue(release.contains("mediaJobs = jobs"))
        val captured = release.indexOf("val jobs = failure.jobs")
        assertTrue(captured >= 0, "the card's media is not taken from the policy")
        listOf("pendingCard = null", "pendingCardTurnConfig = null", "pendingCardError = null", "pendingCardJobs = emptyList()").forEach {
            val at = release.indexOf(it)
            assertTrue(at in (captured + 1) until save, "$it after the media is captured and before it is saved")
        }
    }
}
