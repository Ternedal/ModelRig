package dk.ternedal.modelrig.logic

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TaskRevisionFloorPersistenceTest {
    @Test
    fun codecRoundTripsAndRejectsEverythingElse() {
        assertEquals("run-1@9", TaskRevisionFloorCodec.encode("run-1", 9))
        assertEquals("run-1" to 9L, TaskRevisionFloorCodec.decode("run-1@9"))
        assertNull(TaskRevisionFloorCodec.encode("", 1))
        assertNull(TaskRevisionFloorCodec.encode("a@b", 1))
        assertNull(TaskRevisionFloorCodec.encode("run-1", -1))
        // Every value encode() accepts must decode again (#2517 review).
        listOf(0L, 1L, 9L, Long.MAX_VALUE).forEach { revision ->
            assertEquals("run-1" to revision, TaskRevisionFloorCodec.decode(TaskRevisionFloorCodec.encode("run-1", revision)))
        }
        listOf(null, "", "run-1", "@9", "run-1@", "run-1@-1", "run-1@9x", "a@b@9", "run-1@1e3",
            "run-1@9223372036854775808", "run-1@99999999999999999999").forEach {
            assertNull(TaskRevisionFloorCodec.decode(it))
        }
    }

    @Test
    fun aPersistedFloorSurvivesARestart() {
        // First screen publishes rev 9 and persists it; the app restarts.
        val before = TaskRevisionGuard()
        assertTrue(before.admit("A", 9))
        val persisted = TaskRevisionFloorCodec.encode("A", before.floor("A")!!)
        val after = TaskRevisionGuard()
        TaskRevisionFloorCodec.decode(persisted)?.let { (id, rev) -> after.seed(id, rev) }
        assertFalse(after.admit("A", 8))     // rolled-back rig is refused
        assertFalse(after.admit("A", null))  // and cannot downgrade to no revision
        assertTrue(after.admit("A", 9))
        assertTrue(after.admit("B", 1))      // other tasks are unaffected
    }

    @Test
    fun seedingOnlyEverRaisesAFloor() {
        val guard = TaskRevisionGuard()
        assertTrue(guard.admit("A", 7))
        guard.seed("A", 3)
        assertEquals(7L, guard.floor("A"))
        guard.seed("A", 11)
        assertEquals(11L, guard.floor("A"))
        guard.seed("A", -1)
        assertEquals(11L, guard.floor("A"))
    }

    @Test
    fun evictionForgetsAFloorAsDocumented() {
        val guard = TaskRevisionGuard(maxTasks = 1)
        assertTrue(guard.admit("A", 5))
        assertTrue(guard.admit("B", 1))
        assertNull(guard.floor("A"))
        assertTrue(guard.admit("A", 1))
    }

    @Test
    fun aFailedWriteIsReportedAndRetried() {
        val written = mutableListOf<String>()
        var accept = false
        val persistence = TaskRevisionFloorPersistence { value -> written += value; accept }
        assertFalse(persistence.record("A", 9))
        assertFalse(persistence.durable)
        accept = true
        assertTrue(persistence.record("A", 9))      // retried, not skipped as unchanged
        assertTrue(persistence.durable)
        assertTrue(persistence.record("A", 9))      // unchanged and on disk: no rewrite
        assertEquals(listOf("A@9", "A@9"), written)
    }

    @Test
    fun aThrowingWriteIsAFailureNotACrash() {
        val persistence = TaskRevisionFloorPersistence { throw IllegalStateException("disk full") }
        assertFalse(persistence.record("A", 3))
        assertFalse(persistence.durable)
    }

    @Test
    fun aLaterFailureClearsDurability() {
        var accept = true
        val persistence = TaskRevisionFloorPersistence { accept }
        assertTrue(persistence.record("A", 1))
        accept = false
        assertFalse(persistence.record("A", 2))
        assertFalse(persistence.durable)
    }

    @Test
    fun aFailureForAnotherTaskDoesNotBlockRewritingTheFirst() {
        // #2517 re-review: A@9 ok, B@1 fails, A@9 again with working storage.
        val written = mutableListOf<String>()
        var accept = true
        val persistence = TaskRevisionFloorPersistence { value -> written += value; accept }
        assertTrue(persistence.record("A", 9))
        accept = false
        assertFalse(persistence.record("B", 1))
        accept = true
        assertTrue(persistence.record("A", 9))
        assertTrue(persistence.durable)
        assertEquals(listOf("A@9", "B@1", "A@9"), written)
    }
}
