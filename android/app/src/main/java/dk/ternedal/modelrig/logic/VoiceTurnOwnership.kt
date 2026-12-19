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
 */
enum class VoiceReceipt {
    /** The turn's message is in the conversation (the rig recorded it, the pull brought it). */
    SAVED,
    /** The rig was read and does not hold the turn: nothing is stored here. */
    MISSING,
    /** The rig could not be read: the conversation is kept, the next sync brings the turn. */
    UNREAD,
}

internal fun readVoiceReceipt(pull: () -> Unit, present: () -> Boolean): VoiceReceipt {
    val read = runCatching { pull() }.isSuccess
    return when {
        present() -> VoiceReceipt.SAVED
        read -> VoiceReceipt.MISSING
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
