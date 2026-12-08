package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.DesktopMediaJobRef
import dk.ternedal.modelrig.desktop.net.DesktopRecentMediaJob

/**
 * #2475: put back the media jobs the rig recorded for a conversation that no message
 * shows -- the app died between the rig's answer and its own save.
 *
 * [stillOwns] is the whole UI-ownership test (publication epoch, the open conversation,
 * nothing in flight) and is read fresh twice: before anything is written, and again
 * before anything is shown. [addMissing] must be serialized/atomic per conversation
 * (it decides what is missing and writes it in one step), so overlapping restores can
 * never save a job twice. A restore that loses ownership after writing leaves the
 * saved row for the next open; it never shows it in another context.
 */
internal object KalivMediaRestore {
    suspend fun restore(
        fetchRecent: suspend () -> List<DesktopRecentMediaJob>?,
        stillOwns: () -> Boolean,
        addMissing: suspend (List<DesktopRecentMediaJob>) -> List<DesktopMediaJobRef>,
        publish: (List<DesktopMediaJobRef>) -> Unit,
    ): List<DesktopMediaJobRef> {
        val recent = fetchRecent() ?: return emptyList()
        if (recent.isEmpty() || !stillOwns()) return emptyList()
        val added = addMissing(recent)
        if (added.isNotEmpty() && stillOwns()) publish(added)
        return added
    }
}
