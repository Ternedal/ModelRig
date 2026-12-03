package dk.ternedal.modelrig.desktop

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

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
    fun anotherTaskStartsItsOwnFloor() {
        val guard = TaskRevisionGuard()
        assertTrue(guard.admit("run-1", 9))
        assertTrue(guard.admit("run-2", 1))
        assertTrue(guard.admit("run-2", null) == false)
        assertTrue(guard.admit("run-2", 3))
    }
}
