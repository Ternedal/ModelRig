package dk.ternedal.modelrig.desktop

// Kaliv #2: a task's revision only moves forward. The floor is the highest
// revision ever observed for EACH task, kept apart from the snapshot on screen,
// so neither a revisionless reply nor a switch to another task can reset it:
// after rev 9 for task A, neither rev 8 nor a response without a revision is
// published for A -- also after A was left for task B and resumed (#2515
// review). A rig that never sends revisions (older backend) keeps working: with
// no floor recorded for a task, everything is admitted.
//
// Scope: the guard lives as long as the screen that `remember`s it. Compose
// drops it when that screen leaves the composition (navigating away, not only
// an app restart). The floor of the most recently published task is persisted
// per rig next to the retained run reference (see TaskRevisionFloorCodec) and
// seeded into the next guard, so the task that is reattached after a restart
// keeps its floor and a rig whose database was rolled back is refused. Other
// tasks' floors are not persisted.
//
// Eviction: beyond maxTasks, the least recently used task's floor is dropped,
// and that task is then treated as never seen -- its next response is admitted
// whatever its revision. The bound is generous for a single screen; a task
// that is evicted and later resumed loses its rollback protection.
class TaskRevisionGuard(private val maxTasks: Int = MAX_TASKS) {
    // Access-ordered; the least recently used task is evicted first, so
    // memory is bounded however many tasks one screen visits.
    private val floors = LinkedHashMap<String, Long>(16, 0.75f, true)

    /** True if a response for [runId] with [revision] may be published; records it if so. */
    @Synchronized
    fun admit(runId: String, revision: Long?): Boolean {
        val floor = floors[runId]
        if (floor != null && (revision == null || revision < floor)) return false
        if (revision != null) {
            floors[runId] = revision  // admitted, so revision >= floor
            while (floors.size > maxTasks) floors.remove(floors.keys.first())
        }
        return true
    }

    /** Highest revision recorded for [runId], or null if none (or evicted). */
    @Synchronized
    fun floor(runId: String): Long? = floors[runId]

    /**
     * Restores a floor persisted by an earlier screen (or app run), so a rig
     * whose database was rolled back is caught across that boundary too. Only
     * ever raises a floor.
     */
    @Synchronized
    fun seed(runId: String, revision: Long) {
        if (revision < 0) return
        val current = floors[runId]
        if (current == null || revision > current) {
            floors[runId] = revision
            while (floors.size > maxTasks) floors.remove(floors.keys.first())
        }
    }

    companion object {
        const val MAX_TASKS = 256
    }
}
