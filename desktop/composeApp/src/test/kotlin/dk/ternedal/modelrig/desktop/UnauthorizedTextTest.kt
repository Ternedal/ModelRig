package dk.ternedal.modelrig.desktop

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** Rig tokens do not expire, so a 401 does not say that they did (rig run 20/12, F4). */
class UnauthorizedTextTest {
    @Test
    fun onlyTheTwoSealedFilesStillSayThatThePairingExpired() {
        val blaming = File("src/main/kotlin").walkTopDown().filter { it.extension == "kt" }
            .filter { it.readText().contains("Parringen mangler eller er udløbet") }.map { it.name }.toSet()
        // Sealed by DC-L16; they change only through a registered transition.
        assertEquals(setOf("ControlCenterDialog.kt", "DevControlPilotStatusSection.kt"), blaming)
        assertFalse(UNAUTHORIZED_TEXT.contains("udløbet"))
    }

    /** Model pulls, tool cards and pairing share the hint, and the address need not be the rig. */
    @Test
    fun theGeneralHintDoesNotClaimWhoRefused() {
        for (raw in listOf("pull failed (401)", "tools confirm failed (401)", "models failed (401)")) {
            val hint = apiErrorHint(raw)
            assertTrue(hint.contains("Er det riggen, så"), hint)
            assertFalse(hint.contains("kender ikke denne enhed"), hint)
            assertFalse(hint.contains("udløbet"), hint)
        }
        assertFalse(apiErrorHint("x 401 y").contains("Ikke godkendt"), "a number that is no status")
    }

    @Test
    fun theSectionsSayIt() {
        for (said in listOf(desktopControlCenterAuditError("failed (401)"), desktopGitHubConnectorError("failed (401)"),
            desktopControlCenterScheduleHistoryError("failed (401)"))) {
            assertEquals(UNAUTHORIZED_TEXT, said)
        }
    }
}
