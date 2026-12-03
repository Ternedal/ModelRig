package dk.ternedal.modelrig.logic

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TaskRevisionGuardTest {
    @Test
    fun aLowerRevisionIsNeverPublished() {
        val guard = TaskRevisionGuard()
        assertTrue(guard.admit("run-1", 5))
        assertFalse(guard.admit("run-1", 4))
        assertTrue(guard.admit("run-1", 5))
        assertTrue(guard.admit("run-1", 6))
        assertFalse(guard.admit("run-1", 5))
    }

    @Test
    fun aRevisionlessReplyCanNotResetTheFloor() {
        // The #2515 review sequence: rev 5, then no revision, then rev 4.
        val guard = TaskRevisionGuard()
        assertTrue(guard.admit("run-1", 5))
        assertFalse(guard.admit("run-1", null))
        assertFalse(guard.admit("run-1", 4))
        assertTrue(guard.admit("run-1", 7))
    }

    @Test
    fun anOlderRigWithoutRevisionsKeepsWorking() {
        val guard = TaskRevisionGuard()
        assertTrue(guard.admit("run-1", null))
        assertTrue(guard.admit("run-1", null))
        assertTrue(guard.admit("run-1", 2))
        assertFalse(guard.admit("run-1", null))
    }

    @Test
    fun eachTaskKeepsItsOwnFloor() {
        val guard = TaskRevisionGuard()
        assertTrue(guard.admit("run-1", 9))
        assertTrue(guard.admit("run-2", 1))
        assertFalse(guard.admit("run-2", null))
        assertTrue(guard.admit("run-2", 3))
    }

    @Test
    fun switchingTasksDoesNotResetTheFirstTasksFloor() {
        // The #2515 re-review sequence: A rev 9, B rev 1, A rev 8.
        val guard = TaskRevisionGuard()
        assertTrue(guard.admit("A", 9))
        assertTrue(guard.admit("B", 1))
        assertFalse(guard.admit("A", 8))
        assertFalse(guard.admit("A", null))
        assertTrue(guard.admit("A", 9))
        assertFalse(guard.admit("B", 0))
    }

    @Test
    fun memoryIsBoundedByEvictingTheLeastRecentTask() {
        val guard = TaskRevisionGuard(maxTasks = 2)
        assertTrue(guard.admit("A", 5))
        assertTrue(guard.admit("B", 5))
        assertTrue(guard.admit("A", 6))   // A is now the most recent
        assertTrue(guard.admit("C", 5))   // evicts B, the least recent
        assertFalse(guard.admit("A", 1))  // A's floor survived
        assertTrue(guard.admit("B", 1))   // B was evicted: no floor, admitted
    }
}
