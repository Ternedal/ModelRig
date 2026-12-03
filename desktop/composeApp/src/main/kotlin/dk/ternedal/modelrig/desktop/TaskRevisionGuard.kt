package dk.ternedal.modelrig.desktop

// Kaliv #2: a task's revision only moves forward. The floor is the highest
// revision ever observed for the task, kept apart from the snapshot on
// screen, so a revisionless reply can not reset it: after rev 5, neither rev 4
// nor a response without a revision is published for that task (#2515
// review). A rig that never sends revisions (older backend) keeps working:
// with no floor recorded, everything is admitted.
class TaskRevisionGuard {
    private var floorRunId: String? = null
    private var floorRevision: Long? = null

    /** True if a response for [runId] with [revision] may be published; records it if so. */
    @Synchronized
    fun admit(runId: String, revision: Long?): Boolean {
        val floor = floorRevision
        if (floorRunId == runId && floor != null) {
            if (revision == null || revision < floor) return false
        }
        if (floorRunId != runId) {
            floorRunId = runId
            floorRevision = null
        }
        // Admitted means revision >= floor, so the new floor is the revision.
        if (revision != null) floorRevision = revision
        return true
    }
}
