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
 * U1-S3e rev. 2 (review P2.4 on #2643): the reply a finished voice turn saves. A recorded
 * turn saves the rig's final `done.reply`, which is what the rig records under the derived id
 * (section 15), with or without chunks. An unrecorded turn keeps the earlier contract: the
 * spoken chunks.
 */
internal fun voiceReplyToSave(recorded: Boolean, doneReply: String?, chunks: String): String =
    if (recorded && doneReply != null) doneReply.trim() else chunks.trim()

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
