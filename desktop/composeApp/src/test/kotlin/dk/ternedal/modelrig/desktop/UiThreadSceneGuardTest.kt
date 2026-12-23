package dk.ternedal.modelrig.desktop

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals

/** A test that builds its own scene around the workspace would bring the race back unseen. */
class UiThreadSceneGuardTest {
    private val own = Regex("""(?<!: )\bImageComposeScene\s*\(""")

    /** Files whose scenes hold no IO work (the backdrop, the mark alone) or name their own UI-thread order. */
    private val allowed = mapOf("UiThreadScene.kt" to 1, "BackdropTest.kt" to 4, "KalivPresenceTest.kt" to 2)

    @Test
    fun everyWorkspaceSceneIsBuiltByTheSharedHelper() {
        val tests = File("src/test/kotlin").walkTopDown().filter { it.extension == "kt" && it.name != "UiThreadSceneGuardTest.kt" }
        val found = tests.associate { it.name to own.findAll(it.readText()).count() }.filterValues { it > 0 }
        assertEquals(allowed.toSortedMap(), found.toSortedMap(), "scenes built outside UiThreadScene.kt")
    }
}
