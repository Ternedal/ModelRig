package dk.ternedal.modelrig.logic

/**
 * A voice result belongs to the conversation and navigation generation that
 * initiated it. Checking the conversation ID alone misses A -> B -> A changes.
 *
 * Pure policy: caller owns the immutable turn snapshot and checks this before
 * persisting a completed result. This is not a DB lock or a network cancel.
 */
internal fun mayPersistCompletedVoiceTurn(
    originalConversationId: Long?,
    selectedConversationId: Long?,
    originalNavigationRevision: Int,
    currentNavigationRevision: Int,
    playbackStopped: Boolean,
): Boolean =
    !playbackStopped &&
        originalConversationId == selectedConversationId &&
        originalNavigationRevision == currentNavigationRevision

/**
 * U1-S3e rev. 2 (review P2.3 on #2643): whether the screen lets go of the conversation a voice
 * turn made and removed again (empty). Only while the screen still shows that conversation
 * and nothing navigated since; a newer conversation or navigation is left alone.
 */
internal fun releaseRemovedVoiceConversation(
    made: Long,
    removed: Boolean,
    selectedConversationId: Long?,
    originalNavigationRevision: Int,
    currentNavigationRevision: Int,
): Boolean = removed && selectedConversationId == made && originalNavigationRevision == currentNavigationRevision

/**
 * U1-S3e rev. 4 (review P2.4b/P2.4c on #2643): what the rig's journal says about a recorded
 * voice turn, read after its stream ended. The phone keeps only what the rig recorded, so the
 * phone's reading of the stream never decides what is stored under the turn's ids.
 * Rev. 5 (P2.4d, P2.4e): no stronger conclusion than the read allows.
 */
enum class VoiceReceipt {
    /** Both of the turn's messages are in the conversation, as the rig holds them. */
    SAVED,
    /** One of them is (a transcript the rig kept alone, section 15): kept, the sync settles it. */
    PARTIAL,
    /** The journal was read to its end and holds neither: nothing is stored here. */
    MISSING,
    /** The journal was not read to its end, or not at all: kept, the next sync brings the turn. */
    UNREAD,
}

/** [read] returns true only when the journal was read to its end (it may also throw). */
internal fun readVoiceReceipt(read: () -> Boolean, user: () -> Boolean, reply: () -> Boolean): VoiceReceipt {
    val complete = runCatching { read() }.getOrDefault(false)
    val hasUser = user()
    val hasReply = reply()
    return when {
        hasUser && hasReply -> VoiceReceipt.SAVED
        hasUser || hasReply -> VoiceReceipt.PARTIAL
        complete -> VoiceReceipt.MISSING
        else -> VoiceReceipt.UNREAD
    }
}

/**
 * U1-S3e rev. 3 (review P2.3a on #2643): removes the empty conversation a voice turn made, and
 * then decides about the screen, both shielded from cancellation. The removal runs on [io];
 * [afterRemoval] runs back in the caller's context (the screen's), with the removal's result.
 * A Stop (an already cancelled coroutine) therefore still lets the screen go, and the rest of
 * the caller's `finally` still runs.
 */
internal suspend fun removeEmptyVoiceConversation(
    io: kotlin.coroutines.CoroutineContext,
    remove: () -> Boolean,
    afterRemoval: (removed: Boolean) -> Unit,
) = kotlinx.coroutines.withContext(kotlinx.coroutines.NonCancellable) {
    val removed = kotlinx.coroutines.withContext(io) { runCatching { remove() }.getOrDefault(false) }
    afterRemoval(removed)
}
