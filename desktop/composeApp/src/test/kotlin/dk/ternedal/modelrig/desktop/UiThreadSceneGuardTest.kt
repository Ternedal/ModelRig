package dk.ternedal.modelrig.desktop

import java.io.DataInputStream
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * A test that builds its own scene would bring the race back unseen, so none may. The
 * compiled test classes are read, not their source: an import alias, a typealias or a constructor
 * reference calls the same constructor there. Reflection is not covered.
 */
class UiThreadSceneGuardTest {
    /** Every method a class file refers to, as owner to name. */
    private fun calls(file: File): Set<Pair<String, String>> = DataInputStream(file.inputStream().buffered()).use { d ->
        d.skipNBytes(8)
        val n = d.readUnsignedShort()
        val utf = HashMap<Int, String>(); val single = HashMap<Int, Int>(); val pair = HashMap<Int, Pair<Int, Int>>()
        val methods = ArrayList<Pair<Int, Int>>()
        var i = 1
        while (i < n) {
            when (val tag = d.readUnsignedByte()) {
                1 -> utf[i] = d.readUTF()
                3, 4 -> d.skipNBytes(4)
                5, 6 -> { d.skipNBytes(8); i++ }
                7, 8, 16, 19, 20 -> single[i] = d.readUnsignedShort()
                9, 12, 17, 18 -> pair[i] = d.readUnsignedShort() to d.readUnsignedShort()
                10, 11 -> methods += d.readUnsignedShort() to d.readUnsignedShort()
                15 -> d.skipNBytes(3)
                else -> error("constant $tag in $file")
            }
            i++
        }
        methods.mapTo(HashSet()) { (owner, nameAndType) -> utf[single[owner]]!! to utf[pair[nameAndType]!!.first]!! }
    }

    private val root = File(UiThreadSceneGuardTest::class.java.protectionDomain.codeSource.location.toURI())

    /** All test classes with their calls; nested classes and lambdas count for the class around them. */
    private val classes: Map<String, Set<Pair<String, String>>> = root.walkTopDown().filter { it.extension == "class" }
        .groupBy { it.relativeTo(root).invariantSeparatorsPath.removeSuffix(".class")
            // Compose keeps a file's constant lambdas in ComposableSingletons$<File>Kt.
            .replace("ComposableSingletons${'$'}", "").substringBefore('$') }
        .mapValues { (_, files) -> files.flatMapTo(HashSet(), ::calls) }

    private fun buildsAScene(c: Pair<String, String>) =
        c.first == "androidx/compose/ui/ImageComposeScene" && c.second == "<init>" ||
            c.first.startsWith("androidx/compose/ui/") && (c.second.startsWith("renderComposeScene") || "LayersComposeScene" in c.second)

    private val here = "dk/ternedal/modelrig/desktop/"

    private fun isFixture(name: String) = name.startsWith("${here}Fixture") || name == "${here}UiThreadSceneGuardFixturesKt"

    @Test
    fun onlyTheSharedSceneBuildsOne() {
        val builders = classes.filterValues { it.any(::buildsAScene) }.keys.filterNot(::isFixture)
        assertEquals(setOf("${here}UiThreadScene"), builders.toSet(), "scenes built outside UiThreadScene.kt")
    }

    @Test
    fun theGuardSeesEveryWayRound() {
        val found = classes.filterKeys(::isFixture).filterValues { it.any(::buildsAScene) }.keys
        val expected = listOf("Direct", "Alias", "Typealias", "Reference", "OneShot").map { "${here}Fixture$it" } +
            "${here}UiThreadSceneGuardFixturesKt" // FixtureComposableLambda
        assertEquals(expected.toSet(), found)
        assertTrue("${here}FixtureInnocent" in classes, "the innocent fixture was not read")
    }
}
