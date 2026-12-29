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

    /** Whether a new turn may start at all (checked before the draft is touched). [loading]: ConversationOpen. */
    fun mayStart(busy: Boolean, cardOpen: Boolean, readOnlyOnScreen: Boolean, loading: Boolean): Boolean =
        !busy && !cardOpen && !readOnlyOnScreen && !loading

    /**
     * What a send takes (rev. 5): a message from the queue takes its own text and no picture,
     * and the draft -- text and picture -- stays as it is; a send of the draft takes both and
     * leaves the composer empty.
     */
    data class Taken(val text: String, val image: String?, val draftAfter: String, val imageAfter: String?)

    fun take(draft: String, draftImage: String?, queued: String?): Taken =
        if (queued != null) Taken(queued.trim(), null, draft, draftImage)
        else Taken(draft.trim(), draftImage, "", null)

    /**
     * The composer after a refused send (rev. 5): a queued message stays in the queue, so the
     * composer stays as it is; a draft's text and picture come back, ahead of anything typed
     * since, and a picture chosen since is kept.
     */
    fun restore(current: String, currentImage: String?, taken: Taken, fromQueue: Boolean): Pair<String, String?> {
        if (fromQueue) return current to currentImage
        val text = when {
            taken.text.isEmpty() -> current
            current.isBlank() -> taken.text
            else -> taken.text + "\n" + current
        }
        return text to (currentImage ?: taken.image)
    }

    /**
     * Admits the turn against the database: [conversation] null means a new one, made by
     * [newConversation]. [store] stores the user message and says whether it is stored.
     * A storage error (an exception from the database) is a refusal like any other: nothing is
     * sent (rev. 5). Cancellation is not swallowed.
     */
    fun admit(
        conversation: Long?,
        isRigDeleted: (Long) -> Boolean,
        newConversation: () -> Long,
        store: (Long) -> Boolean,
    ): Result = try {
        if (conversation != null && isRigDeleted(conversation)) {
            Result.DeletedOnRig
        } else {
            val id = conversation ?: newConversation()
            if (store(id)) Result.Admitted(id)
            else if (isRigDeleted(id)) Result.DeletedOnRig
            else Result.NotStored
        }
    } catch (e: kotlin.coroutines.cancellation.CancellationException) {
        throw e
    } catch (_: Exception) {
        Result.NotStored
    }

    /** A queued message leaves the queue exactly when its turn was admitted. */
    fun <T> settleQueued(item: T?, result: Result, remove: (T) -> Unit) {
        if (item != null && result is Result.Admitted) remove(item)
    }
}
