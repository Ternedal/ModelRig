package dk.ternedal.modelrig.desktop

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse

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

    @Test
    fun theSectionsSayIt() {
        for (said in listOf(desktopControlCenterAuditError("failed (401)"), desktopGitHubConnectorError("failed (401)"),
            desktopControlCenterScheduleHistoryError("failed (401)"))) {
            assertEquals(UNAUTHORIZED_TEXT, said)
        }
    }
}
