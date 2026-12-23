package dk.ternedal.modelrig.desktop

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** A new test that hosts the workspace on the default dispatcher would bring the flake back. */
class UiThreadTest {
    @Test
    fun everySceneInAFileThatHostsTheWorkspaceNamesItsDispatcher() {
        val hosts = File("src/test/kotlin").walkTopDown()
            .filter { it.extension == "kt" && it.name != "UiThreadTest.kt" && it.name != "UiThread.kt" }
            .map { it.name to it.readText() }
            .filter { (_, text) -> "DesktopWorkspace(" in text && "ImageComposeScene(" in text }.toList()
        assertTrue(hosts.size >= 5, "found only ${hosts.map { it.first }}")
        val bare = hosts.flatMap { (name, text) ->
            Regex("""ImageComposeScene\(""").findAll(text).map { it.range.last }.filter { open ->
                var depth = 1
                var end = open + 1
                while (end < text.length && depth > 0) { if (text[end] == '(') depth++ else if (text[end] == ')') depth--; end++ }
                "coroutineContext" !in text.substring(open, end)
            }.map { "$name:${text.take(it).count { c -> c == '\n' } + 1}" }
        }
        // The one scene in these files that draws only the mark, with nothing loaded behind it.
        assertEquals(listOf("KalivPresenceTest.kt"), bare.map { it.substringBefore(':') })
    }

    @Test
    fun itsDispatcherIsTheThreadItRunsOn() {
        val seen = java.util.concurrent.CompletableFuture<Boolean>()
        UiThread.dispatch(UiThread) { seen.complete(java.awt.EventQueue.isDispatchThread()) }
        assertTrue(seen.get(10, java.util.concurrent.TimeUnit.SECONDS))
        assertTrue(UiThread.run { java.awt.EventQueue.isDispatchThread() })
    }
}
