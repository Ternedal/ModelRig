package dk.ternedal.modelrig.logic

/**
 * U1-S3c (P1.1 on #2629, rev. 4): when a text turn is taken, and what happens to a message
 * from the offline queue. The chat screen runs every turn through this; a queued message
 * leaves the queue only when its turn was admitted, i.e. its user message is stored in its
 * conversation.
 */
object TurnAdmission {
    sealed interface Result {
        /** The user message is stored in [conversation]; the turn may be sent. */
        data class Admitted(val conversation: Long) : Result
        /** The conversation is deleted on the rig: read-only, nothing is sent. */
        data object DeletedOnRig : Result
        /** The user message could not be stored: nothing is sent. */
        data object NotStored : Result
    }

    /** Whether a new turn may start at all (checked before the draft is touched). */
    fun mayStart(busy: Boolean, cardOpen: Boolean, readOnlyOnScreen: Boolean): Boolean =
        !busy && !cardOpen && !readOnlyOnScreen

    /**
     * Admits the turn against the database: [conversation] null means a new one, made by
     * [newConversation]. [store] stores the user message and says whether it is stored.
     */
    fun admit(
        conversation: Long?,
        isRigDeleted: (Long) -> Boolean,
        newConversation: () -> Long,
        store: (Long) -> Boolean,
    ): Result {
        if (conversation != null && isRigDeleted(conversation)) return Result.DeletedOnRig
        val id = conversation ?: newConversation()
        if (!store(id)) return if (isRigDeleted(id)) Result.DeletedOnRig else Result.NotStored
        return Result.Admitted(id)
    }

    /** A queued message leaves the queue exactly when its turn was admitted. */
    fun <T> settleQueued(item: T?, result: Result, remove: (T) -> Unit) {
        if (item != null && result is Result.Admitted) remove(item)
    }
}
