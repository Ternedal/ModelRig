package dk.ternedal.modelrig.logic

import dk.ternedal.modelrig.net.ConversationClient
import dk.ternedal.modelrig.net.ConversationGoneException

/**
 * Unified U1-S3b: what the rig's conversation authority holds reaches this phone.
 *
 * Pull only, into the phone's own database, which stays the screen's source. For each
 * rig conversation newer than what the phone has taken (`conversation.rig_seq`), one page
 * at a time and atomically ([Local.applyFromRig], one transaction that re-reads what it
 * depends on):
 * - a conversation the phone does not have is created under the same id (`ref`) and bound
 *   to this rig (`rig_key`); one bound to another rig is left alone;
 * - a message whose client id the conversation does not hold is added (text and media
 *   references; a media-only message too);
 * - one it holds provisionally (a reply saved incomplete) or with other text is replaced
 *   by the rig's: the rig is the authority;
 * - `rig_seq` moves forward only with the page it covers, so a failed page is read again.
 *
 * One pull at a time per process.
 *
 * U1-S3c (#2541, 17/12: "markér som slettet, behold lokalt"): a conversation the rig
 * answers 410 for is marked deleted on the rig (`conversation.rig_deleted_at`) and kept,
 * read-only, until the user deletes it here. Only an explicit 410 marks: absence from the
 * list alone does not. A bound conversation missing from a list walked to its end is asked
 * for (one message read); 404, an error or anything else leaves it as it is. Renames are
 * not followed yet.
 *
 * Anders, 24/12: "Slet" also deletes on the rig. What the user removed here ([Local.removedHere])
 * is never taken again; found on the rig's list, it is deleted there, on whichever rig it is. So
 * a rig that was off, an error or a new pairing needs no queue: the next pull settles it.
 */
object ConversationSync {

    data class Applied(val accepted: Boolean, val created: Boolean, val added: Int, val replaced: Int)

    /** The phone's side of a sync: the local database, behind an interface for tests. */
    interface Local {
        /** The last rig seq taken for this rig id (0 if none), or null if it is another rig's. */
        fun rigSeq(ref: String, rigKey: String): Long?

        /** The user removed this conversation here; never undone. */
        fun removedHere(ref: String): Boolean

        /** U1-S3c: the rig ids of this rig's conversations not yet marked deleted. */
        fun boundRefs(rigKey: String): List<String>

        /** U1-S3c: marks this rig's conversation deleted on the rig; false if it was not. */
        fun markRigDeleted(ref: String, rigKey: String): Boolean

        /** Applies one page atomically; not accepted if the conversation is another rig's. */
        fun applyFromRig(
            conv: ConversationClient.RemoteConversation,
            rigKey: String,
            messages: List<ConversationClient.RemoteMessage>,
            lastSeq: Long,
        ): Applied
    }

    data class Result(
        val conversationsCreated: Int,
        val messagesAdded: Int,
        val messagesReplaced: Int = 0,
        val markedDeleted: Int = 0,
        /** Conversations removed here that this pull deleted on the rig. */
        val deletedOnRig: Int = 0,
    )

    private val single = Any()

    /**
     * Pulls everything new from the rig [rigKey] names. [normalize] is the app's display
     * form of a message (the same it applies to its own replies before saving), so the
     * rig's text and the phone's compare equal when they are the same reply.
     */
    fun pull(
        client: ConversationClient,
        local: Local,
        rigKey: String,
        normalize: (String) -> String = { it },
        maxPages: Int = 50,
        // The conversation list is walked to its end every pull (its cursor is not kept,
        // so a capped walk never reached conversations past the cap; same fix as the
        // desktop, #2613). This only guards against a rig that never ends the list; a
        // cursor seen twice ends it too. [maxPages] bounds message pages per conversation.
        maxListPages: Int = 10_000,
    ): Result = synchronized(single) {
        if (client.availability() != ConversationClient.Availability.AVAILABLE) return@synchronized Result(0, 0)
        val listed = HashSet<String>()
        val taken = try {
            take(client, local, rigKey, normalize, maxPages, maxListPages, listed)
        } catch (e: Exception) {
            // One conversation that cannot be read must not keep the removed ones on the rig: the
            // list alone is walked, as far as it goes. The failure is still the caller's, the first
            // one: another on the way out goes along with it, never instead of it.
            try {
                deleteRemoved(client, local, listed + idsOnly(client, maxListPages))
            } catch (second: Exception) {
                if (second !== e) e.addSuppressed(second)
            }
            throw e
        }
        // After the walk, so it reads one list.
        taken.copy(deletedOnRig = deleteRemoved(client, local, listed))
    }

    /** The unreadable ones too: the rig can delete those. */
    private fun deleteRemoved(client: ConversationClient, local: Local, listed: Set<String>): Int =
        listed.count { local.removedHere(it) && client.delete(it) == ConversationClient.Deletion.DELETED }

    private fun idsOnly(client: ConversationClient, maxListPages: Int): Set<String> {
        val ids = HashSet<String>()
        val seen = HashSet<String>()
        var cursor: String? = null
        runCatching {
            repeat(maxListPages) {
                val page = client.list(cursor)
                ids.addAll(page.listedIds)
                cursor = page.next?.takeIf { page.hasMore && seen.add(it) } ?: return ids
            }
        }
        return ids
    }

    /**
     * Whether the rig is done with a conversation just removed here, asked at once. Its "never had
     * it" only counts from the rig the conversation is bound to: another one's says nothing.
     */
    fun deletedNow(client: ConversationClient?, removed: Removed, rigKey: String?): Boolean =
        when (client?.delete(removed.ref)) {
            ConversationClient.Deletion.DELETED -> true
            ConversationClient.Deletion.NOT_THERE -> removed.rigKey == rigKey
            ConversationClient.Deletion.FAILED, null -> false
        }

    /** A conversation removed here that the rig [rigKey] names is known to have. */
    data class Removed(val ref: String, val rigKey: String)

    private fun take(
        client: ConversationClient,
        local: Local,
        rigKey: String,
        normalize: (String) -> String,
        maxPages: Int,
        maxListPages: Int,
        listed: HashSet<String>,
    ): Result {
        var created = 0
        var added = 0
        var replaced = 0
        var marked = 0
        var cursor: String? = null
        var pages = 0
        val seenCursors = HashSet<String>()
        var walkedToEnd = false
        var inconsistent = false
        do {
            val page = client.list(cursor)
            // A conversation named again on a later page: the list moved under the walk, or is
            // inconsistent. The pages are still applied, but the walk does not count as complete
            // (P2.5 on #2629, rev. 4), so nothing missing is asked for this time.
            for (id in page.listedIds) if (!listed.add(id)) inconsistent = true
            for (rc in page.items) {
                listed.add(rc.id)
                val have = local.rigSeq(rc.id, rigKey) ?: continue
                if (rc.lastSeq <= have) continue
                val r = takeMessages(client, local, rigKey, rc, have, normalize, maxPages).result
                created += r.conversationsCreated
                added += r.messagesAdded
                replaced += r.messagesReplaced
                marked += r.markedDeleted
            }
            val next = page.next
            if (next != null && !seenCursors.add(next)) break // a repeated cursor: not walked to the end
            if (!page.hasMore && next == null) walkedToEnd = true
            cursor = next
            pages++
        } while (page.hasMore && cursor != null && pages < maxListPages)
        // Only a list walked to its end says what the rig no longer lists; even then only
        // the rig's own 410 marks a conversation deleted.
        if (walkedToEnd && !inconsistent) {
            for (ref in local.boundRefs(rigKey)) {
                if (ref in listed) continue
                // The authority's own read of it: only its 410 marks (P2.1 rev. 2); 404, an
                // error or no answer leaves it as it is.
                if (client.confirmGone(ref) && local.markRigDeleted(ref, rigKey)) marked++
            }
        }
        return Result(created, added, replaced, marked)
    }

    /**
     * U1-S3e rev. 4 (P2.4b/P2.4c on #2643): takes the rig's journal of one conversation, the
     * one a recorded voice turn just ran in. Its stream has ended, and the rig ends it only
     * after its journal write, so what the rig recorded is readable now. [conv] must be a
     * conversation the phone holds: its own fields are used only if the row is gone meanwhile.
     * Throws when the rig cannot be read (the caller keeps what it has; the next sync retries).
     * Rev. 5 (P2.4d): [One.complete] is true only when the journal was read to its end; a page
     * limit, a refused page, a deleted conversation or another rig's leaves it false.
     */
    fun pullOne(
        client: ConversationClient,
        local: Local,
        rigKey: String,
        conv: ConversationClient.RemoteConversation,
        normalize: (String) -> String = { it },
        maxPages: Int = 50,
    ): One = synchronized(single) {
        // Another rig's or a deleted conversation: not read at all (no call to the rig).
        val have = local.rigSeq(conv.id, rigKey) ?: return@synchronized One(Result(0, 0), complete = false)
        takeMessages(client, local, rigKey, conv, have, normalize, maxPages)
    }

    /** What [pullOne] took, and whether it read the conversation's journal to its end. */
    data class One(val result: Result, val complete: Boolean)

    /** One conversation's messages after [have], page by page (the sync's inner loop). */
    private fun takeMessages(
        client: ConversationClient,
        local: Local,
        rigKey: String,
        rc: ConversationClient.RemoteConversation,
        have: Long,
        normalize: (String) -> String,
        maxPages: Int,
    ): One {
        var created = 0
        var added = 0
        var replaced = 0
        var marked = 0
        var after = have
        var msgPages = 0
        var complete = false
        var malformed = false
        while (msgPages < maxPages) {
            val msgs = try {
                client.messages(rc.id, after)
            } catch (_: ConversationGoneException) {
                // Deleted between list and read: marked only when the authority's own
                // read of it says so (U1-S3c P2.1 rev. 2).
                if (client.confirmGone(rc.id) && local.markRigDeleted(rc.id, rigKey)) marked++
                break
            }
            // Rev. 6 (P2.4f): a page not as the rig writes it never ends a read as complete.
            if (!msgs.wellFormed) malformed = true
            if (msgs.items.isEmpty()) {
                complete = !msgs.hasMore
                break
            }
            val items = msgs.items
                .filter { it.content.isNotEmpty() || it.mediaJobs.isNotEmpty() }
                // P2.1b: only the reply is shown cleaned (as the chat shows it); the
                // user's own words stay exactly as the rig holds them.
                .map { if (it.role == "assistant") it.copy(content = normalize(it.content)) else it }
            // Rev. 7 (P2.4g): a page with a gap (or whose next_after_seq disagrees) gives its
            // rows but never moves the stored read position past rows it lacks; the read stops
            // there and the next one starts from the last trusted position.
            // Rev. 8 (P2.4h): never past a row this phone could not process in full.
            val position = msgs.trustedThrough ?: if (msgs.ordered) msgs.items.last().seq else after
            val applied = local.applyFromRig(rc, rigKey, items, position)
            if (!applied.accepted) break
            if (applied.created) created++
            added += applied.added
            replaced += applied.replaced
            if (!msgs.ordered) break
            after = msgs.items.last().seq
            msgPages++
            if (!msgs.hasMore) {
                complete = true
                break
            }
        }
        return One(Result(created, added, replaced, marked), complete && !malformed)
    }

    /**
     * The key a rig's conversations are bound to: derived from the pairing token, which is
     * per rig and the same however the rig is reached (LAN or Tailscale). Re-pairing makes
     * a new key; conversations bound to the old one are then not recorded or merged (S3c).
     */
    fun rigKey(token: String?): String? = token?.takeIf { it.isNotBlank() }?.let {
        java.security.MessageDigest.getInstance("SHA-256").digest(("kaliv-u1-rig\u0000" + it).toByteArray())
            .take(12).joinToString("") { b -> "%02x".format(b) }
    }
}
