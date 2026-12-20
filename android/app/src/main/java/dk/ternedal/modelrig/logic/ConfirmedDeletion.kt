package dk.ternedal.modelrig.logic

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
}
