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
        data class Bound(val rigKey: String) : Binding
    }

    /**
     * Nothing of a conversation bound to another rig is sent to [rigKey] -- not its history,
     * not to the model, not to the cloud -- nor anything of one that is gone.
     */
    fun checkBinding(binding: Binding, rigKey: String?) {
        when (binding) {
            Binding.Gone -> throw ConversationTurnRefusedException(ConversationTurnRefusedException.REFUSED)
            Binding.Unbound -> Unit
            is Binding.Bound -> if (binding.rigKey != rigKey) {
                throw ConversationTurnRefusedException(ConversationTurnRefusedException.OTHER_RIG)
            }
        }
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
    ): RecordedTurn? {
        checkBinding(binding(), rigKey)
        val recorded = forRigTurn(
            client, localIsRig, conversationRef, userMessageId, userText, title = userText, model = model,
            boundToThisRig = { rigKey != null && bind() },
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
    ): RecordedTurn? {
        if (!localIsRig || conversationRef == null || userText.isBlank()) return null
        if (client.availability() != ConversationClient.Availability.AVAILABLE) return null
        if (!boundToThisRig()) throw ConversationTurnRefusedException(ConversationTurnRefusedException.OTHER_RIG)
        try {
            client.ensure(conversationRef, title, "rig", model)
        } catch (e: ConversationGoneException) {
            throw e
        } catch (_: Exception) {
            throw ConversationTurnRefusedException(ConversationTurnRefusedException.STORE_UNAVAILABLE)
        }
        return RecordedTurn(conversationRef, userMessageId)
    }

    /** O5: writes a turn the cloud answered to the rig, if the conversation is this rig's. Never throws. */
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
    ): Boolean {
        if (!localIsRig || conversationRef == null || userText.isBlank() || reply.isBlank()) return false
        return try {
            if (client.availability() != ConversationClient.Availability.AVAILABLE) return false
            if (!boundToThisRig()) return false
            client.ensure(conversationRef, title, "cloud", model)
            client.append(conversationRef, userMessageId, "user", userText)
            client.append(conversationRef, ConversationClient.replyMessageId(userMessageId), "assistant", reply)
            true
        } catch (_: Exception) {
            false
        }
    }
}

/**
 * Pull only, into the desktop's own database. Each page is applied by the database in one
 * transaction: deduped by client id, the rig's text winning over a provisional or different
 * local copy, media reconciled, the cursor moved with it -- or none of it.
 */
object ConversationSync {

    data class Applied(val accepted: Boolean, val created: Boolean, val added: Int, val replaced: Int)

    interface Local {
        /** The rig seq taken so far (0 if unknown), or null when the conversation is another rig's. */
        fun rigSeq(ref: String, rigKey: String): Long?
        fun applyFromRig(
            conv: ConversationClient.RemoteConversation,
            rigKey: String,
            messages: List<ConversationClient.RemoteMessage>,
            lastSeq: Long,
        ): Applied
    }

    data class Result(val conversationsCreated: Int, val messagesAdded: Int, val messagesReplaced: Int = 0)

    private val single = Any()

    /** A rig's key: a hash of its device token, never the token. Null without a token. */
    fun rigKey(token: String?): String? {
        if (token.isNullOrBlank()) return null
        val d = MessageDigest.getInstance("SHA-256").digest(("kaliv-u1-rig\u0000" + token).toByteArray(Charsets.UTF_8))
        return d.copyOf(12).joinToString("") { "%02x".format(it) }
    }

    fun pull(client: ConversationClient, local: Local, rigKey: String, maxPages: Int = 50): Result = synchronized(single) {
        if (client.availability() != ConversationClient.Availability.AVAILABLE) return Result(0, 0)
        var created = 0
        var added = 0
        var replaced = 0
        var cursor: String? = null
        var pages = 0
        do {
            val page = client.list(cursor)
            for (rc in page.items) {
                val have = local.rigSeq(rc.id, rigKey) ?: continue
                if (rc.lastSeq <= have) continue
                var after = have
                var msgPages = 0
                while (msgPages < maxPages) {
                    val msgs = try {
                        client.messages(rc.id, after)
                    } catch (_: ConversationGoneException) {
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
            cursor = page.next
            pages++
        } while (page.hasMore && cursor != null && pages < maxPages)
        return Result(created, added, replaced)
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

    fun run(
        config: KalivChatTurnConfig,
        conversationRef: String?,
        userMessageId: String,
        userText: String,
        history: List<dk.ternedal.modelrig.desktop.net.ChatMessage>,
        binding: () -> ConversationRecording.Binding,
        bind: (rigKey: String) -> Boolean,
        cloudBaseUrl: String = "https://ollama.com",
        onDelta: (dk.ternedal.modelrig.desktop.net.ChatResult.Source, String) -> Unit,
    ): dk.ternedal.modelrig.desktop.net.ChatResult.Source {
        val token = config.deviceToken.ifBlank { null }
        val localIsRig = config.localPath == RIG_CHAT_PATH
        val rigKey = rigKeyFor(config.localPath, token)
        val recorded = ConversationRecording.prepareTurn(
            ConversationClient(config.localUrl, token), localIsRig, conversationRef, userMessageId, userText,
            model = config.localModel, rigKey = rigKey, binding = binding,
            bind = { rigKey != null && bind(rigKey) },
        )
        val local = dk.ternedal.modelrig.desktop.net.OllamaClient(
            baseUrl = config.localUrl, chatPath = config.localPath, bearer = token,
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
            localRecord = recorded,
        ).chatStream(history, onDelta)
    }
}

/** U1-S4 (P2.4): what the chat shows for an error. The authority's refusals by type. */
internal object ChatErrorText {
    fun of(err: Throwable, safe: (String?) -> String): String = when (err) {
        is ConversationTurnRefusedException -> ConversationTurnRefusedException.textFor(err.reason)
        is ConversationGoneException -> ConversationGoneException.TEXT
        else -> safe(err.message)
    }
}
