package dk.ternedal.modelrig.desktop

import dk.ternedal.modelrig.desktop.net.ConversationClient
import dk.ternedal.modelrig.desktop.net.ConversationGoneException
import dk.ternedal.modelrig.desktop.net.ConversationTurnRefusedException
import dk.ternedal.modelrig.desktop.net.RecordedTurn
import java.security.MessageDigest

/**
 * Unified U1-S4: when a desktop chat turn is written to the rig's conversation
 * authority, and how conversations on the rig reach the desktop. The same rules as
 * Android's U1-S3 after its review (#2610): `ConversationRecording`, `ConversationSync`,
 * `RecordedRigTurn`. See the design doc, section 11.
 */
object ConversationRecording {

    /** A conversation's local binding to a rig (`conversation.rig_key`). */
    sealed interface Binding {
        data object Gone : Binding
        data object Unbound : Binding
        /**
         * U1-S3c-2: the rig this conversation is bound to reported it deleted. It is kept here,
         * read-only (Anders 17/12, #2541 comment 7812736026, the same rule as Android).
         */
        data object DeletedOnRig : Binding
        data class Bound(val rigKey: String) : Binding
    }

    /**
     * Nothing of a conversation bound to another rig is sent to [rigKey] -- not its history,
     * not to the model, not to the cloud -- nor anything of one that is gone.
     */
    fun checkBinding(binding: Binding, rigKey: String?) {
        when (binding) {
            Binding.Gone -> throw ConversationTurnRefusedException(ConversationTurnRefusedException.REFUSED)
            // Refused here, before anything is sent -- the rig, the model or the cloud.
            Binding.DeletedOnRig -> throw ConversationGoneException(fromRig = false)
            Binding.Unbound -> Unit
            is Binding.Bound -> if (binding.rigKey != rigKey) {
                throw ConversationTurnRefusedException(ConversationTurnRefusedException.OTHER_RIG)
            }
        }
    }

    /**
     * The authority's check of a turn, separate from creating its conversation (#2613
     * review 6388492104): the binding, and -- when the local source is the rig and it
     * keeps conversations -- that the rig has not deleted the conversation and can be
     * asked. Read-only: nothing is created or bound. Fails closed like the preflight.
     */
    fun validateTurn(
        client: ConversationClient,
        localIsRig: Boolean,
        conversationRef: String?,
        rigKey: String?,
        binding: () -> Binding,
        bind: () -> Boolean,
    ) {
        checkBinding(binding(), rigKey)
        if (!localIsRig || conversationRef == null) return
        if (client.availability() != ConversationClient.Availability.AVAILABLE) {
            // #2613 review 6389671763: the binding may have changed while the probe ran;
            // read once more before the cloud even when the rig keeps no conversations now.
            checkBinding(binding(), rigKey)
            return
        }
        client.existsForTurn(conversationRef)
        // #2613 review 6388845975: the local binding is established here, before the
        // cloud, as the eager preflight did -- only the rig-side create waits. A binding
        // that cannot be made (another rig won it, the row is gone, the database fails)
        // ends the turn; then the binding is read once more.
        val bound = try {
            rigKey != null && bind()
        } catch (_: Exception) {
            throw ConversationTurnRefusedException(ConversationTurnRefusedException.REFUSED)
        }
        if (!bound) throw ConversationTurnRefusedException(ConversationTurnRefusedException.OTHER_RIG)
        checkBinding(binding(), rigKey)
    }

    /**
     * The whole preflight of a normal chat turn: the binding, whether the rig records the
     * turn (O6), and the binding again right before the chat (a sync may have bound the
     * conversation elsewhere meanwhile). Returns the record, or null for an unrecorded turn.
     */
    fun prepareTurn(
        client: ConversationClient,
        localIsRig: Boolean,
        conversationRef: String?,
        userMessageId: String,
        userText: String,
        model: String,
        rigKey: String?,
        binding: () -> Binding,
        bind: () -> Boolean,
        // The route the turn is meant for: what a conversation created by this turn is
        // recorded as (Codex P2 on #2613: a cloud-first turn is not a "rig" conversation).
        source: String = "rig",
        // The probe's answer when it is not AVAILABLE (the turn is then unrecorded).
        onNotKept: (ConversationClient.Availability) -> Unit = {},
    ): RecordedTurn? {
        checkBinding(binding(), rigKey)
        val recorded = forRigTurn(
            client, localIsRig, conversationRef, userMessageId, userText, title = userText, model = model,
            source = source,
            boundToThisRig = { rigKey != null && bind() }, onNotKept = onNotKept,
        )
        checkBinding(binding(), rigKey)
        return recorded
    }

    /**
     * The ids for a rig turn, or null when nothing is to be recorded: the local source is
     * not the rig, the rig does not keep conversations now, the conversation has no rig id,
     * or the turn has no text. Fails closed once the rig keeps conversations: a create the
     * rig refuses, or a conversation that cannot be bound to this rig, ends the turn.
     */
    fun forRigTurn(
        client: ConversationClient,
        localIsRig: Boolean,
        conversationRef: String?,
        userMessageId: String,
        userText: String,
        title: String,
        model: String,
        boundToThisRig: () -> Boolean = { true },
        source: String = "rig",
        onNotKept: (ConversationClient.Availability) -> Unit = {},
    ): RecordedTurn? {
        if (!localIsRig || conversationRef == null || userText.isBlank()) return null
        val kept = client.availability()
        if (kept != ConversationClient.Availability.AVAILABLE) { onNotKept(kept); return null }
        if (!boundToThisRig()) throw ConversationTurnRefusedException(ConversationTurnRefusedException.OTHER_RIG)
        try {
            client.ensure(conversationRef, title, source, model)
        } catch (e: ConversationGoneException) {
            throw e
        } catch (_: Exception) {
            throw ConversationTurnRefusedException(ConversationTurnRefusedException.STORE_UNAVAILABLE)
        }
        return RecordedTurn(conversationRef, userMessageId)
    }

    /**
     * O5: writes a turn the cloud answered to the rig, if the conversation is this rig's. Never
     * throws. U1-S3c-2: [stillWritable] (not marked deleted on the rig) is read again before
     * each step that writes to the rig; [onGone] runs only when the rig's own 410 is confirmed
     * by its read of the conversation ([ConversationClient.confirmGone]).
     */
    fun recordCloudTurn(
        client: ConversationClient,
        localIsRig: Boolean,
        conversationRef: String?,
        userMessageId: String,
        userText: String,
        reply: String,
        title: String,
        model: String,
        boundToThisRig: () -> Boolean = { true },
        stillWritable: () -> Boolean = { true },
        onGone: () -> Unit = {},
    ): Boolean {
        if (!localIsRig || conversationRef == null || userText.isBlank() || reply.isBlank()) return false
        return try {
            if (!stillWritable()) return false
            if (client.availability() != ConversationClient.Availability.AVAILABLE) return false
            if (!stillWritable() || !boundToThisRig() || !stillWritable()) return false
            client.ensure(conversationRef, title, "cloud", model)
            if (!stillWritable()) return false
            client.append(conversationRef, userMessageId, "user", userText)
            if (!stillWritable()) return false
            client.append(conversationRef, ConversationClient.replyMessageId(userMessageId), "assistant", reply)
            true
        } catch (e: ConversationGoneException) {
            if (e.fromRig && client.confirmGone(conversationRef)) runCatching { onGone() }
            false
        } catch (_: Exception) {
            false
        }
    }
}

/**
 * Pull only, into the desktop's own database. Each page is applied by the database in one
 * transaction: deduped by client id, the rig's text winning over a provisional or different
 * local copy, media reconciled, the cursor moved with it -- or none of it.
 *
 * Anders, 24/12: "Slet" also deletes on the rig. What the user removed here ([Local.removedHere])
 * is never taken again; found on the rig's list, it is deleted there, on whichever rig it is. So
 * a rig that was off, an error or a new pairing needs no queue: the next pull settles it.
 */
object ConversationSync {

    data class Applied(val accepted: Boolean, val created: Boolean, val added: Int, val replaced: Int)

    interface Local {
        /**
         * The rig seq taken so far (0 if unknown), or null when the conversation is another
         * rig's or marked deleted on the rig.
         */
        fun rigSeq(ref: String, rigKey: String): Long?

        /** The user removed this conversation here; never undone. */
        fun removedHere(ref: String): Boolean

        /** U1-S3c-2: the rig ids of the conversations bound to [rigKey] and not marked deleted. */
        fun boundRefs(rigKey: String): List<String>

        /** U1-S3c-2: marks the conversation deleted on [rigKey]; kept, read-only. True if it marked it now. */
        fun markRigDeleted(ref: String, rigKey: String): Boolean

        fun applyFromRig(
            conv: ConversationClient.RemoteConversation,
            rigKey: String,
            messages: List<ConversationClient.RemoteMessage>,
            lastSeq: Long,
        ): Applied
    }

    data class Result(val conversationsCreated: Int, val messagesAdded: Int, val messagesReplaced: Int = 0, val markedDeleted: Int = 0,
        /** Conversations removed here that this pull deleted on the rig. */
        val deletedOnRig: Int = 0)

    private val single = Any()

    /** A rig's key: a hash of its device token, never the token. Null without a token. */
    fun rigKey(token: String?): String? {
        if (token.isNullOrBlank()) return null
        val d = MessageDigest.getInstance("SHA-256").digest(("kaliv-u1-rig\u0000" + token).toByteArray(Charsets.UTF_8))
        return d.copyOf(12).joinToString("") { "%02x".format(it) }
    }

    /**
     * [maxPages] bounds the message pages taken per conversation in one pull (the rest
     * comes next time, from the stored cursor). The conversation list is walked to its end
     * every time (Codex P2 on #2613: a capped list never reached conversations past it, the
     * list cursor not being kept); [maxListPages] only guards against a rig that never ends
     * it, and a cursor seen twice ends it too.
     */
    fun pull(client: ConversationClient, local: Local, rigKey: String, maxPages: Int = 50, maxListPages: Int = 10_000): Result = synchronized(single) {
        if (client.availability() != ConversationClient.Availability.AVAILABLE) return Result(0, 0)
        val listed = HashSet<String>()
        val taken = try {
            take(client, local, rigKey, maxPages, maxListPages, listed)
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
        return taken.copy(deletedOnRig = deleteRemoved(client, local, listed))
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

    private fun take(client: ConversationClient, local: Local, rigKey: String, maxPages: Int, maxListPages: Int, listed: HashSet<String>): Result {
        var created = 0
        var added = 0
        var replaced = 0
        var marked = 0
        var cursor: String? = null
        var pages = 0
        val seenCursors = HashSet<String>()
        // U1-S3c-2 (as Android after #2629): what the rig still lists, and whether the walk
        // saw the whole list once -- only that may say a conversation is no longer there.
        var walkedToEnd = false
        var inconsistent = false
        do {
            val page = client.list(cursor)
            // A conversation named again on a later page: the list moved under the walk. The
            // pages are applied, but the walk does not count as complete.
            for (id in page.listedIds) if (!listed.add(id)) inconsistent = true
            for (rc in page.items) {
                listed.add(rc.id)
                val have = local.rigSeq(rc.id, rigKey) ?: continue
                if (rc.lastSeq <= have) continue
                var after = have
                var msgPages = 0
                while (msgPages < maxPages) {
                    val msgs = try {
                        client.messages(rc.id, after)
                    } catch (_: ConversationGoneException) {
                        // Deleted between list and read: marked only when the authority's own
                        // read of it says so.
                        if (client.confirmGone(rc.id) && local.markRigDeleted(rc.id, rigKey)) marked++
                        break
                    }
                    if (msgs.items.isEmpty()) break
                    val usable = msgs.items.filter { it.content.isNotEmpty() || it.mediaJobs.isNotEmpty() }
                    val applied = local.applyFromRig(rc, rigKey, usable, msgs.items.last().seq)
                    if (!applied.accepted) break
                    if (applied.created) created++
                    added += applied.added
                    replaced += applied.replaced
                    after = msgs.items.last().seq
                    msgPages++
                    if (!msgs.hasMore) break
                }
            }
            val next = page.next
            if (next != null && !seenCursors.add(next)) break // a repeated cursor: not walked to the end
            if (!page.hasMore && next == null) walkedToEnd = true
            cursor = next
            pages++
        } while (page.hasMore && cursor != null && pages < maxListPages)
        // Only a list walked to its end says what the rig no longer lists; even then only the
        // rig's own 410 for that conversation marks it (404, an error or no answer leave it).
        if (walkedToEnd && !inconsistent) {
            for (ref in local.boundRefs(rigKey)) {
                if (ref in listed) continue
                if (client.confirmGone(ref) && local.markRigDeleted(ref, rigKey)) marked++
            }
        }
        return Result(created, added, replaced, marked)
    }
}

/**
 * U1-S4: the normal (non-RAG, non-tools) chat turn, shared by the screen and its tests
 * (ChatGPT P2.2/P2.3 on #2613). The settings are the turn's own snapshot.
 */
internal object DesktopChatTurn {
    const val RIG_CHAT_PATH = "/api/v1/chat"

    /**
     * The rig a turn talks to, or null when the local source is not the rig (a direct
     * Ollama): a token kept in the settings does not make another source that rig (P2.2).
     */
    fun rigKeyFor(localPath: String, deviceToken: String?): String? =
        if (localPath == RIG_CHAT_PATH) ConversationSync.rigKey(deviceToken?.ifBlank { null }) else null

    /**
     * #2545: the rig proves the model itself before it sends a conversation to Ollama, also
     * behind a path prefix. Every other local source must be proven from here.
     */
    fun mustProveLocalModel(localPath: String): Boolean = !localPath.trimEnd('/').endsWith(RIG_CHAT_PATH)

    fun run(
        config: KalivChatTurnConfig,
        conversationRef: String?,
        userMessageId: String,
        userText: String,
        history: List<dk.ternedal.modelrig.desktop.net.ChatMessage>,
        binding: () -> ConversationRecording.Binding,
        bind: (rigKey: String) -> Boolean,
        cloudBaseUrl: String = "https://ollama.com",
        answering: (() -> Unit) -> Unit = { it() },
        onPerson: (String) -> Unit = {},
        onDelta: (dk.ternedal.modelrig.desktop.net.ChatResult.Source, String) -> Unit,
    ): dk.ternedal.modelrig.desktop.net.ChatResult.Source {
        val token = config.deviceToken.ifBlank { null }
        val localIsRig = config.localPath == RIG_CHAT_PATH
        val rigKey = rigKeyFor(config.localPath, token)
        // Nothing of a conversation bound elsewhere goes anywhere -- not the cloud either.
        ConversationRecording.checkBinding(binding(), rigKey)
        // Cloud first: the authority's refusal (a conversation the rig deleted, a store it
        // cannot answer for) still stops the turn before the cloud, as it did when the
        // preflight ran first -- only the creation waits for the route that answers.
        if (!config.preferLocal) {
            ConversationRecording.validateTurn(
                ConversationClient(config.localUrl, token), localIsRig, conversationRef, rigKey, binding,
                bind = { rigKey != null && bind(rigKey) },
            )
        }
        // The rig's preflight runs when the rig is about to answer (#2613 review 6388292107):
        // a conversation it creates is then the rig's, with the local model -- the route
        // that runs the turn. Cloud first, the cloud answers: the rig is not touched before,
        // and O5 creates the conversation as the cloud's afterwards. Fail-closed as before:
        // the preflight's refusal ends the turn.
        val preflight: () -> dk.ternedal.modelrig.desktop.net.RecordedTurn? = {
            ConversationRecording.prepareTurn(
                ConversationClient(config.localUrl, token), localIsRig, conversationRef, userMessageId, userText,
                model = config.localModel, source = "rig",
                rigKey = rigKey, binding = binding,
                bind = { rigKey != null && bind(rigKey) },
            )
        }
        val local = dk.ternedal.modelrig.desktop.net.OllamaClient(
            baseUrl = config.localUrl, chatPath = config.localPath, bearer = token,
            proveLocalModel = mustProveLocalModel(config.localPath),
        )
        val cloud = if (config.cloudKey.isNotBlank()) {
            dk.ternedal.modelrig.desktop.net.OllamaClient(baseUrl = cloudBaseUrl, chatPath = "/api/chat", bearer = config.cloudKey, think = false)
        } else null
        return dk.ternedal.modelrig.desktop.net.ChatRouter(
            local = local,
            localModel = config.localModel,
            cloud = cloud,
            cloudModel = config.cloudModel,
            preferLocal = config.preferLocal,
            autoFallback = config.autoCloudFallback,
            localSystem = config.localSystem,
            cloudSystem = config.cloudSystem,
            localRecordFor = preflight,
            answering = answering,
        ).chatStream(history, onPerson, onDelta)
    }
}

/** U1-S4 (P2.4): what the chat shows for an error. The authority's refusals by type. */
internal object ChatErrorText {
    fun of(err: Throwable, safe: (String?) -> String): String = when (err) {
        is ConversationTurnRefusedException -> ConversationTurnRefusedException.textFor(err.reason)
        is ConversationGoneException -> ConversationGoneException.TEXT
        is ToolTurnNotSentException -> err.message.orEmpty()
        is LocalSaveRefused -> err.message.orEmpty()
        is ConversationUnreadableException -> err.message.orEmpty()
        else -> safe(err.message)
    }
}

/**
 * U1-S3c-2: when a desktop turn is taken (as Android's TurnAdmission after #2629). A turn is
 * admitted only when its user message is stored in its conversation; a conversation deleted
 * on the rig takes none, whatever the screen shows; a storage error is a refusal, not a crash.
 */
internal object DesktopTurnAdmission {
    sealed interface Result {
        data class Admitted(val conversation: Long) : Result
        data object DeletedOnRig : Result
        data object NotStored : Result
    }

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

    /** The sentence the chat shows for a refused turn. */
    fun refusalText(result: Result): String =
        if (result is Result.DeletedOnRig) ConversationGoneException.TEXT
        else "Beskeden kunne ikke gemmes på denne pc, så den blev ikke sendt."

    /** The composer after a refused send: the sent text comes back, ahead of anything typed since. */
    fun restore(current: String, sent: String): String = when {
        sent.isEmpty() -> current
        current.isBlank() -> sent
        else -> sent + "\n" + current
    }
}

/**
 * U1-S3c-2 (rev. 3, review 7844160159 P2.2): the RAG turn, after admission. A sync may mark the
 * conversation deleted on the rig between admission and the request: the mark is read again
 * right before anything is sent, as the chat and tools paths do through the binding.
 */
/**
 * N1 on #2663: this pc could not read whether the conversation is read-only. Nothing is sent
 * (fail closed), but it is not a deletion: the conversation is not locked, and a retry may work.
 */
internal class ConversationUnreadableException(text: String = TEXT) : Exception(text) {
    companion object {
        /** When the message can no longer be offered as a retry: nothing was sent, and it is written anew. */
        const val WRITE_AGAIN = "Samtalen kan ikke læses på denne pc lige nu, så intet blev sendt. Skriv beskeden igen om lidt."
        const val TEXT = "Samtalen kan ikke læses på denne pc lige nu, så intet blev sendt. Prøv igen om lidt."
    }
}

/** Whether a conversation takes messages, by [isRigDeleted]; a read that fails is said as that. */
internal fun writableOrUnreadable(isRigDeleted: () -> Boolean): Boolean =
    try { !isRigDeleted() } catch (_: Exception) { throw ConversationUnreadableException() }

/** A tool turn this pc did not send; the message is the app's own sentence and is shown as it is. */
internal sealed class ToolTurnNotSentException(text: String) : Exception(text)

/** #2663 rev. 1 (P2.4): a tool turn outside the rig's own route; nothing was sent. */
internal class ToolsNeedRigException : ToolTurnNotSentException("Værktøjer kræver forbindelse via riggen. Vælg \"Via riggen\" i indstillingerne.")

/** U1-S3c-4 rev. 1 (P2.1): the rig cannot be reached; the tool turn was not sent, so it may be retried. */
internal class ToolsRigUnreachableException : ToolTurnNotSentException("Riggen kan ikke nås, så beskeden blev ikke sendt. Prøv igen, når den kan nås.")

/** U1-S3c-4 rev. 1 (P2.1): a tool turn is sent again only when the rig records it, and so refuses a repeat. */
internal class ToolRetryNeedsRecordException : ToolTurnNotSentException(
    "Rig'en kan ikke sikre lige nu, at en handling ikke udføres to gange, så beskeden blev ikke sendt igen.")

/** U1-S3c-4 rev. 1 (P2.1): the unrecorded turn could not be marked as one that is never retried; nothing was sent. */
internal class ToolTurnNotMarkedException : ToolTurnNotSentException("Beskeden kunne ikke opdateres på denne pc, så den blev ikke sendt.")

internal object DesktopToolTurn {
    /**
     * U1-S3f-2 (as Android, #2649): the rig records the tool turn as a chat turn -- the binding
     * before and after the preflight, the O6 preflight (created as source "tools") -- through
     * [ConversationRecording.prepareTurn]. Without [conversations] or [userMessageId], or while
     * the rig keeps no conversations, the turn is unrecorded as before. [call] gets the record.
     *
     * U1-S3c-4 rev. 1 (P2.1): only a recorded turn is protected against running twice. A [retry]
     * is therefore sent only with a record, and a first turn without one is marked as never to
     * be sent again ([markNotRepeatable]) before the request: no later retry, in this session or
     * after a reopen, can offer it to a rig that has begun to record meanwhile and would take it
     * as new. A rig that did not answer the probe gets nothing, so that message stays repeatable.
     * Rev. 2 (P2.1b): the one probe decides, and binding and mark are read last.
     */
    fun <T> run(
        text: String,
        model: String?,
        stillWritable: () -> Boolean,
        conversations: ConversationClient? = null,
        localIsRig: Boolean = false,
        conversationRef: String? = null,
        userMessageId: String? = null,
        rigKey: String? = null,
        binding: () -> ConversationRecording.Binding = { ConversationRecording.Binding.Unbound },
        bind: () -> Boolean = { false },
        retry: Boolean = false,
        markNotRepeatable: () -> Boolean = { false },
        undoMark: () -> Boolean = { false },
        call: (dk.ternedal.modelrig.desktop.net.RecordedTurn?) -> T,
    ): T {
        // #2663 rev. 1 (P2.4): tools run on the rig's own route only, as Android's fixed rig
        // target. Refused before anything is sent; a rig that keeps no conversations still
        // answers unrecorded (O6 compatibility).
        if (!localIsRig) throw ToolsNeedRigException()
        if (!stillWritable()) throw ConversationGoneException(fromRig = false)
        var notKept: ConversationClient.Availability? = null
        val record = if (conversations != null && userMessageId != null) {
            ConversationRecording.prepareTurn(
                conversations, localIsRig, conversationRef, userMessageId, text,
                model = model.orEmpty(), rigKey = rigKey, binding = binding, bind = bind, source = "tools",
                onNotKept = { notKept = it },
            )
        } else null
        // The mark once more after the preflight (a sync may have marked it meanwhile).
        if (!stillWritable()) throw ConversationGoneException(fromRig = false)
        if (record == null) {
            if (retry) throw ToolRetryNeedsRecordException()
            if (notKept == ConversationClient.Availability.UNREACHABLE) throw ToolsRigUnreachableException()
            val marked = userMessageId == null || markNotRepeatable()
            // Rev. 2 (P2.1b): last before the request, whatever happened while the mark was set.
            try {
                ConversationRecording.checkBinding(binding(), rigKey)
                if (!stillWritable()) throw ConversationGoneException(fromRig = false)
            } catch (e: ConversationTurnRefusedException) {
                throw e
            } catch (e: ConversationGoneException) {
                throw e
            } catch (_: Exception) {
                // P2.1 on #2685: a read failed. This was the message's first send ([retry] ended
                // above) and nothing left this pc, so the mark is taken back: "Prøv igen" is as
                // safe as before it. When that fails too, the mark stays and the text says so.
                val undone = userMessageId == null || !marked || runCatching(undoMark).getOrDefault(false)
                throw ConversationUnreadableException(
                    if (undone) ConversationUnreadableException.TEXT else ConversationUnreadableException.WRITE_AGAIN)
            }
            if (!marked) throw ToolTurnNotMarkedException()
        }
        return call(record)
    }
}

internal object DesktopRagTurn {
    /**
     * U1-S3d (desktop): the rig records the document turn as a chat turn -- the binding before
     * and after the preflight, the O6 preflight (created as source "rag") -- through
     * [ConversationRecording.prepareTurn] with [conversations]. Without it (null), or while the
     * rig keeps no conversations, the turn is unrecorded as before. No cloud route.
     */
    fun run(
        client: dk.ternedal.modelrig.desktop.net.RagClient,
        text: String,
        model: String?,
        sourceFilter: String?,
        stillWritable: () -> Boolean,
        onSources: (List<String>) -> Unit,
        onPhase: (String) -> Unit,
        conversations: ConversationClient? = null,
        localIsRig: Boolean = false,
        conversationRef: String? = null,
        userMessageId: String? = null,
        rigKey: String? = null,
        binding: () -> ConversationRecording.Binding = { ConversationRecording.Binding.Unbound },
        bind: () -> Boolean = { false },
        // #2646 Opfølgning A: around the answering request only, after both marks and the record.
        answering: (() -> Unit) -> Unit = { it() },
        system: String? = null,
        onPerson: (String) -> Unit = {},
        onDelta: (String) -> Unit,
    ) {
        if (!stillWritable()) throw ConversationGoneException(fromRig = false)
        val record = if (conversations != null && userMessageId != null) {
            ConversationRecording.prepareTurn(
                conversations, localIsRig, conversationRef, userMessageId, text,
                model = model.orEmpty(), rigKey = rigKey, binding = binding, bind = bind, source = "rag",
            )
        } else null
        // The mark once more after the preflight (a sync may have marked it meanwhile).
        if (!stillWritable()) throw ConversationGoneException(fromRig = false)
        answering { client.chatStream(text, model, sourceFilter, onSources = onSources, onPhase = onPhase, record = record, system = system, onPerson = onPerson, onDelta = onDelta) }
    }
}

