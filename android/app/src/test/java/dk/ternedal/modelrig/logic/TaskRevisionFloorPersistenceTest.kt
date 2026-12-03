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
        listOf(null, "", "run-1", "@9", "run-1@", "run-1@-1", "run-1@9x", "a@b@9", "run-1@1e3",
            "run-1@9999999999999999999").forEach {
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
}
