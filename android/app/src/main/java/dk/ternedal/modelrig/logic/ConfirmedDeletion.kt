package dk.ternedal.modelrig.logic

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.withContext
import kotlin.coroutines.CoroutineContext

/**
 * U1-S3c's confirmed deletion, for a turn that learned it (Codex review 6428979906 on #2643):
 * the rig answered 410 for this conversation. It is marked deleted here only when the error is
 * the rig's own ([dk.ternedal.modelrig.net.ConversationGoneException.fromRig]) and the
 * authority's own read confirms it ([confirm], `ConversationClient.confirmGone`), as the text
 * turns do (P2.1 on #2629, rev. 2). Returns whether it was marked.
 */
object ConfirmedDeletion {
    fun mark(
        err: Throwable?,
        ref: String?,
        rigKey: String?,
        confirm: (String) -> Boolean,
        mark: (String) -> Boolean,
    ): Boolean {
        if (err !is dk.ternedal.modelrig.net.ConversationGoneException || !err.fromRig) return false
        if (ref == null || rigKey == null) return false
        return confirm(ref) && mark(rigKey)
    }

    /**
     * Rev. 1 (P2-CD1 on #2643): a failed turn's mark *and* the screen's read-only state, as one
     * step that a Stop cannot split. The whole step runs [NonCancellable]: the read and the
     * database mark run on [io], and [onMarked] runs back on the caller's dispatcher even when
     * the turn was cancelled meanwhile. A database marked deleted therefore never leaves a
     * screen that still offers to write. Any failure on the way (reference, read, mark) leaves
     * the conversation unmarked (fail-closed). Returns whether it was marked.
     *
     * [conv] is the turn's own conversation; [rigKey] and [confirm] are the rig the turn ran on.
     */
    suspend fun markAfterFailure(
        err: Throwable,
        conv: Long?,
        rigKey: String?,
        ref: (Long) -> String?,
        confirm: (String) -> Boolean,
        markDb: (Long, String) -> Boolean,
        onMarked: (Long) -> Unit,
        io: CoroutineContext = Dispatchers.IO,
    ): Boolean = withContext(NonCancellable) {
        if (conv == null) return@withContext false
        val marked = withContext(io) {
            runCatching { mark(err, ref(conv), rigKey, confirm) { key -> markDb(conv, key) } }.getOrDefault(false)
        }
        if (marked) onMarked(conv)
        marked
    }
}
