package dk.ternedal.modelrig.ui

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * What the app says on a 401 (rig run 20/12, F4, #2275 7887490859).
 *
 * Device tokens do not expire. The rig answers 401 "invalid token" only when the token
 * is no longer in its store: the device was revoked, its token rotated, or it was paired
 * again (backend store.go TouchByTokenHash). The old sentence blamed an expiry and sent
 * people looking for a timeout; the sentence now names what happened and what to do.
 */
class UnauthorizedWordingTest {
    private val source = File("src/main/java/dk/ternedal/modelrig/ui/AppUi.kt").readText()

    private fun unauthorizedBranch(): String {
        val start = source.indexOf("msg.contains(\"(401)\") ->")
        assertTrue("the 401 branch of friendlyError is missing", start >= 0)
        val end = source.indexOf("msg.contains(\"(404)\")", start)
        assertTrue("the 401 branch is no longer followed by the 404 branch", end > start)
        return source.substring(start, end)
    }

    @Test
    fun `a 401 does not claim the pairing expired`() {
        val branch = unauthorizedBranch()
        assertFalse(branch, branch.contains("udløbet"))
    }

    @Test
    fun `a 401 says the rig no longer knows the device and how to fix it`() {
        val branch = unauthorizedBranch()
        assertTrue(branch, branch.contains("Rig'en kender ikke længere denne enhed"))
        assertTrue(branch, branch.contains("tilbagekaldt eller parret på ny"))
        assertTrue(branch, branch.contains("genpar under Indstillinger"))
    }

    @Test
    fun `no other sentence in the app still blames an expired pairing`() {
        assertFalse(source.contains("Parringen er nok udløbet"))
    }

    @Test
    fun `no screen says that the pairing expired`() {
        val blaming = File("src/main/java").walkTopDown().filter { it.extension == "kt" }
            .filter { it.readText().contains("Parringen mangler eller er udløbet") }.map { it.name }.toList()
        assertTrue("$blaming", blaming.isEmpty())
        assertFalse(UNAUTHORIZED_TEXT.contains("udløbet"))
    }
}
