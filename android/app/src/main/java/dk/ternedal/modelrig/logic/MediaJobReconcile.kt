package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.MediaJobRef
import dk.ternedal.modelrig.net.RecentMediaJob

/**
 * #2475: what a conversation is missing after the app died between the rig's answer
 * and its own save. Only jobs the rig recorded for exactly this conversation's ref,
 * that no message of the conversation already shows, oldest first.
 */
object MediaJobReconcile {
    fun missing(recent: List<RecentMediaJob>, conversationRef: String?, known: Set<String>): List<MediaJobRef> {
        if (conversationRef.isNullOrEmpty()) return emptyList()
        return recent
            .filter { it.conversationRef == conversationRef && it.ref.jobId !in known }
            .map { it.ref }
            .distinctBy { it.jobId }
            .reversed() // the rig lists newest first; the chat reads oldest first
    }

    /**
     * Reconcile only when nothing of this conversation is in flight: a turn or decision
     * that is still running saves its own jobs, and a reconcile meanwhile would show
     * them twice.
     */
    fun mayRun(turnInFlight: Boolean, decisionInFlight: Boolean): Boolean = !turnInFlight && !decisionInFlight

    /**
     * The restore itself. [stillOwns] (the opened conversation is still on screen, nothing in
     * flight) is read fresh twice: before anything is written and before anything is shown.
     * [addMissing] must decide and save in one serialized step (ChatDb.addMissingMediaJobs).
     * A restore that loses ownership after writing keeps the row for the next open and never
     * shows it in another context.
     */
    suspend fun restore(
        fetchRecent: suspend () -> List<RecentMediaJob>?,
        stillOwns: () -> Boolean,
        addMissing: suspend (List<RecentMediaJob>) -> List<MediaJobRef>,
        publish: (List<MediaJobRef>) -> Unit,
    ): List<MediaJobRef> {
        val recent = fetchRecent() ?: return emptyList()
        if (recent.isEmpty() || !stillOwns()) return emptyList()
        val added = addMissing(recent)
        if (added.isNotEmpty() && stillOwns()) publish(added)
        return added
    }
}
