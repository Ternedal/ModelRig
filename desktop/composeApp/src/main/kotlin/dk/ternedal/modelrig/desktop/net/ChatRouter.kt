package dk.ternedal.modelrig.desktop.net

/** A chat answer tagged with which source produced it. */
data class ChatResult(val content: String, val source: Source) {
    enum class Source { LOCAL, CLOUD }
}

private const val LEGACY_LOCAL_IDENTITY =
    "Du er Kaliv, en personlig AI-assistent der kører på Anders' egen maskine."

private const val LEGACY_LOCAL_TOOL_CLAIM =
    "- Du er en lokal assistent med værktøjer (bl.a. læse riggens status og " +
        "tilføje noter) når de er slået til. Kald et værktøj når det giver mening."

// Android's longer line; a text can be copied from one app's settings to the other's.
private const val ANDROID_LOCAL_TOOL_CLAIM =
    "- Du er en lokal assistent med værktøjer (bl.a. læse riggens status og " +
        "tilføje noter) når de er slået til. Kald et værktøj når det giver mening — " +
        "beskriv det ikke bare, og pral ikke med evner du ikke bruger."

private const val CLOUD_EXECUTION_IDENTITY =
    "KØRSELSIDENTITET: Denne modelkørsel foregår via en cloud-model. " +
        "Den foregår ikke på brugerens egen maskine; påstå ikke at den gør."

private const val CLOUD_TOOL_BOUNDARY =
    "- Brug kun værktøjer, hvis den aktuelle kørselsvej eksplicit stiller dem til rådighed."

/**
 * Build the messages for the source that is actually about to execute.
 *
 * The normal desktop chat owns exactly one product system prompt per route. A
 * fallback therefore replaces the preferred route's system identity instead of
 * reusing it. Arbitrary configured prose is preserved. Only the two exact
 * product-owned legacy local claims are rewritten on cloud, so old defaults do
 * not instruct a cloud model to claim local execution.
 */
internal fun messagesForChatSource(
    source: ChatResult.Source,
    conversation: List<ChatMessage>,
    localSystem: String,
    cloudSystem: String,
): List<ChatMessage> {
    val configured = when (source) {
        ChatResult.Source.LOCAL -> localSystem.trim()
        ChatResult.Source.CLOUD -> cloudSystem.trim()
    }
    val system = when (source) {
        ChatResult.Source.LOCAL -> configured
        ChatResult.Source.CLOUD -> {
            val cloudSafe = configured.split(CLOUD_EXECUTION_IDENTITY)
                .map { it.trim() }.filter { it.isNotEmpty() }.joinToString("\n\n")
                .replace(LEGACY_LOCAL_IDENTITY, "Du er Kaliv, en personlig AI-assistent.")
                .replace(ANDROID_LOCAL_TOOL_CLAIM, CLOUD_TOOL_BOUNDARY)
                .replace(LEGACY_LOCAL_TOOL_CLAIM, CLOUD_TOOL_BOUNDARY)
                .trim()
            listOf(CLOUD_EXECUTION_IDENTITY, cloudSafe)
                .filter { it.isNotBlank() }
                .joinToString("\n\n")
        }
    }

    val turns = conversation.filterNot { it.role == "system" }
    return buildList {
        if (system.isNotBlank()) add(ChatMessage("system", system))
        addAll(
            when (source) {
                ChatResult.Source.LOCAL -> turns
                ChatResult.Source.CLOUD -> cloudCurrentMessage(turns)
            },
        )
    }
}

/**
 * Anders 2026-10-26 (#2275, samarbejdsaftale v1.1 §3): only the current user
 * message may reach Ollama Cloud; earlier turns stay local. Applied to every
 * cloud attempt the router makes, cloud-first and fallback alike.
 */
internal fun cloudCurrentMessage(turns: List<ChatMessage>): List<ChatMessage> =
    listOfNotNull(turns.lastOrNull { it.role == "user" })

/** Leading instructions plus the current user message: the cloud shape without route systems. */
internal fun cloudTurnWithoutRouteSystems(messages: List<ChatMessage>): List<ChatMessage> =
    messages.takeWhile { it.role == "system" } + cloudCurrentMessage(messages.filterNot { it.role == "system" })

/**
 * Local-first router with Ollama Cloud fallback.
 *
 * Tries the local source (local Ollama, or the ModelRig backend). On a
 * pre-output failure it falls back to Ollama Cloud ONLY when autoFallback is on
 * (opt-in): local-first means the rig failing does not silently send the
 * conversation to cloud by default -- the error is surfaced and the user chooses.
 * When the user has explicitly preferred cloud (preferLocal=false), cloud is
 * their choice and local is the fallback.
 *
 * When route systems are supplied, each attempt receives messages rebuilt for
 * the source that is actually executing. This keeps execution identity truthful
 * across local -> cloud and cloud -> local fallback.
 */
class ChatRouter(
    private val local: OllamaClient?,
    private val localModel: String,
    private val cloud: OllamaClient?,
    private val cloudModel: String,
    private val preferLocal: Boolean = true,
    // D4 (25/07-2026): if this ever becomes automatic, it still may not carry
    // RAG document content to a cloud model. Consent has exactly two sources --
    // an explicit per-request allow_rag_cloud, or the operator's
    // KALIV_ALLOW_RAG_CLOUD -- and a router is not allowed to be a third.
    // When RAG matches, the turn stays local. See ROADMAP + the worker gate in
    // main.py (_rag_cloud_allowed), pinned by tests/worker_d4_auto_routing.py.
    private val autoFallback: Boolean = false,
    private val localSystem: String? = null,
    private val cloudSystem: String? = null,
    // U1-S4: when the local source is the rig and the rig keeps conversations, the
    // turn it runs is recorded there (U1-S2 headers). Never sent to the cloud source.
    private val localRecord: RecordedTurn? = null,
    // U1-S4 (#2613): the rig's preflight, run only when the local source is about to be
    // tried -- so a conversation is created on the rig by the route that actually runs it
    // (cloud first: only if the cloud failed). Anything it throws ends the turn as the
    // rig's refusal, never a reason for another source. Wins over [localRecord].
    private val localRecordFor: (() -> RecordedTurn?)? = null,
    // #2646 Opfølgning A (ChatGPT 6440059147 P2-A2): runs around the answering request
    // itself, after the preflight and for each source tried, so the desktop shows Kaliv as
    // answering only while a request for the answer is out. Identity by default.
    private val answering: (() -> Unit) -> Unit = { it() },
) {
    private enum class Target { LOCAL, CLOUD }

    private fun messagesFor(target: Target, messages: List<ChatMessage>): List<ChatMessage> {
        val localPrompt = localSystem
        val cloudPrompt = cloudSystem
        if (localPrompt == null || cloudPrompt == null) {
            return if (target == Target.CLOUD) cloudTurnWithoutRouteSystems(messages) else messages
        }
        val source = when (target) {
            Target.LOCAL -> ChatResult.Source.LOCAL
            Target.CLOUD -> ChatResult.Source.CLOUD
        }
        return messagesForChatSource(source, messages, localPrompt, cloudPrompt)
    }

    /**
     * A refusal by the rig ends the turn (#2576), and so does a recorded turn the rig
     * would not run (U1-S2/S4: already answered, running, or its conversation unavailable). The rig refused in order to
     * keep the conversation on the machine, so the next source is not tried and
     * the refusal is not wrapped as "all chat sources failed": it is rethrown as
     * it is. Only for the local source; the cloud client talks to no rig.
     * A model that is not proven local (#2545) ends it the same way: nothing was sent.
     */
    private fun localRecordNow(): RecordedTurn? {
        val provide = localRecordFor ?: return localRecord
        return try {
            provide()
        } catch (e: ConversationTurnRefusedException) {
            throw e
        } catch (e: ConversationGoneException) {
            throw e
        } catch (_: Exception) {
            throw ConversationTurnRefusedException(ConversationTurnRefusedException.REFUSED)
        }
    }

    private fun isLocalRefusal(target: Target, e: Exception): Boolean =
        target == Target.LOCAL && (e is RigRefusedException || e is ModelNotLocalException || e is ConversationTurnRefusedException || e is ConversationGoneException)

    fun chat(messages: List<ChatMessage>): ChatResult {
        val order =
            if (preferLocal) (if (autoFallback) listOf(Target.LOCAL, Target.CLOUD) else listOf(Target.LOCAL))
            else listOf(Target.CLOUD, Target.LOCAL)

        var lastError: Exception? = null
        for (t in order) {
            val client: OllamaClient?
            val model: String
            val src: ChatResult.Source
            when (t) {
                Target.LOCAL -> { client = local; model = localModel; src = ChatResult.Source.LOCAL }
                Target.CLOUD -> { client = cloud; model = cloudModel; src = ChatResult.Source.CLOUD }
            }
            if (client == null) continue
            try {
                return ChatResult(client.chat(model, messagesFor(t, messages)), src)
            } catch (e: Exception) {
                if (isLocalRefusal(t, e)) throw e
                lastError = e
            }
        }
        throw OllamaException("all chat sources failed: ${lastError?.message ?: "none configured"}")
    }

    /**
     * Streaming variant. Falls back to the next source only if the current one
     * fails *before* emitting anything; a mid-stream failure is surfaced (we
     * don't restart and double the output). Returns the source that answered.
     */
    fun chatStream(
        messages: List<ChatMessage>,
        // U4-P4c: who the rig says will answer. Never from the cloud, which knows no persons.
        onPerson: (String) -> Unit = {},
        onDelta: (ChatResult.Source, String) -> Unit,
    ): ChatResult.Source {
        val order =
            if (preferLocal) (if (autoFallback) listOf(Target.LOCAL, Target.CLOUD) else listOf(Target.LOCAL))
            else listOf(Target.CLOUD, Target.LOCAL)

        var lastError: Exception? = null
        for (t in order) {
            val client: OllamaClient?
            val model: String
            val src: ChatResult.Source
            when (t) {
                Target.LOCAL -> { client = local; model = localModel; src = ChatResult.Source.LOCAL }
                Target.CLOUD -> { client = cloud; model = cloudModel; src = ChatResult.Source.CLOUD }
            }
            if (client == null) continue
            var emitted = 0
            try {
                val record = if (t == Target.LOCAL) localRecordNow() else null
                client.chatStream(model, messagesFor(t, messages), record = record, answering = answering,
                    onPerson = if (t == Target.LOCAL) onPerson else { _ -> }) { d ->
                    emitted++; onDelta(src, d)
                }
                return src
            } catch (e: Exception) {
                if (isLocalRefusal(t, e)) throw e
                lastError = e
                if (emitted > 0) throw OllamaException("stream interrupted from $src: ${e.message}")
            }
        }
        throw OllamaException("all chat sources failed: ${lastError?.message ?: "none configured"}")
    }
}
