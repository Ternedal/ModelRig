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
// an app restart); a fresh guard then admits the first response again. Across
// that boundary no stale reply can arrive, because its request belonged to the
// discarded screen, but a rig whose database was rolled back is not detected.
// Persisting the floors with the retained run reference is a separate follow-up.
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

    companion object {
        const val MAX_TASKS = 256
    }
}
