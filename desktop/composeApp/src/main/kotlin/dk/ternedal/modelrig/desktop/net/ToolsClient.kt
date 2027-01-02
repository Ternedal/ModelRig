package dk.ternedal.modelrig.desktop.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.time.Duration

/**
 * Client for the ModelRig backend's tools + pairing endpoints. Ported 1:1 from
 * the Android client's shapes (ModelRigClient.kt) so both clients speak the
 * exact same protocol -- v1.35.0, the desktop-love release: this is what puts
 * the V5 agent layer (card + audit) on the desktop.
 *
 * Deliberately non-streaming, like Android's tools path: the worker must see
 * the WHOLE response to decide whether a tool is being called.
 */
@Serializable
private data class PairStartResponse(val code: String = "")

@Serializable
private data class PairClaimRequest(val device_name: String, val code: String)

@Serializable
private data class PairClaimResponse(val token: String = "")

@Serializable
private data class ToolMsg(val role: String, val content: String)

@Serializable
private data class ToolChatRequest(
    val message: String,
    val model: String? = null,
    val history: List<ToolMsg> = emptyList(),
    val system: String? = null,
    val conversation_id: String? = null,
    // The image jobs shown in this conversation, oldest first. With it the rig's
    // video_generate takes "det billede" to mean this conversation's newest picture; without
    // it, the owner's newest anywhere (#2459). Null is "not said" and is left out of the
    // request; an empty list says the conversation has none.
    val conversation_image_jobs: List<String>? = null,
)

@Serializable
private data class ToolConfirmRequest(val confirmation_id: String, val decision: String)

@Serializable
data class ToolStreamLine(
    // Praecis een af dem er sat pr. linje. Alle tre er nullable, saa en linje
    // vi ikke kender endnu bliver en tom ToolStreamLine og ignoreres -- nye
    // linjetyper fra en nyere worker maa ikke braekke en aeldre klient.
    val phase: String? = null,
    val result: ToolTurn? = null,
    val error: String? = null,
    // #2585: an error line can be the rig's refusal ({"error", "reason", "status": 403}).
    // Raw JSON on purpose: a status or a reason of an unexpected type must not make the
    // line undecodable, which would turn a reported error into "stream interrupted".
    val reason: JsonElement? = null,
    val status: JsonElement? = null,
)

@Serializable
data class ToolTurn(
    val status: String = "",
    val answer: String = "",
    val confirmation_id: String = "",
    val summary: String = "",
    val tool: String = "",
    // The card's own classification. `risk` is too coarse to warn with --
    // note_append, delete_model and pull_model are all risk=write -- so the
    // worker states `impact` (write / destructive / admin) and the client no
    // longer has to keep a tool-name table that goes stale.
    val risk: String = "",
    val impact: String = "",
    // #2419: the media jobs this turn queued (image_generate / video_generate),
    // additive and absent on older rigs. Kept as raw JSON on purpose: a
    // malformed entry must never make the whole turn undecodable -- the answer
    // stands, and DesktopMediaContract.refs() keeps only well-formed references.
    val media_jobs: JsonElement? = null,
    // Media tool calls the rig refused this turn, with its code. Raw JSON for the same
    // reason as media_jobs: a malformed entry never costs the answer.
    val media_refusals: JsonElement? = null,
    // #2166 A: what the human approved for THIS pc to do (a timer). Raw for the same reason.
    val client_actions: JsonElement? = null,
    // #2579/#2585: the rig refused a LATER model call of this answered turn (work was already
    // queued, so the turn stands). Raw for the same reason; only a known code is used.
    val refusal: JsonElement? = null,
    // U4-P4c: who answered. Raw for the same reason; [AnsweredBy] reads it.
    val person: JsonElement? = null,
    // Whose words the answer is: "local" or "cloud".
    val origin: JsonElement? = null,
) {
    /** Who answered, as the bubble shows it; null when the rig names nobody, and for the cloud. */
    fun answeredBy(): String? = AnsweredBy.ofTools(person, origin)

    /** The well-formed timer actions of this answer; anything off the contract is dropped. */
    fun clientActions(): List<DesktopTimerAction> = DesktopClientActions.parse(client_actions)

    /** The well-formed job references of this turn, for the chat's media bubbles. */
    fun mediaJobRefs(): List<DesktopMediaJobRef> = DesktopMediaContract.refs(media_jobs)

    /** The line under the answer when the rig refused and nothing was queued; else null. */
    fun mediaRefusalNotice(): String? =
        DesktopMediaContract.refusalNotice(DesktopMediaContract.refusals(media_refusals), mediaJobRefs().size)

    /** The line for a refused later model call of this turn (#2585); else null. The app's own sentence. */
    fun refusalNotice(): String? = RigRefusal.fromTurn(refusal)?.let(RigRefusalText::followUp)

    /**
     * The words of this turn, as shown and as saved: the answer ([ifBlank] when the rig sent
     * none) and, under it, the line for a refused later model call. Exactly the answer when
     * nothing was refused.
     *
     * The refusal is a security decision of the rig and must not be less durable than the job
     * it sits next to. As a notice beside the answer it was shown once and never saved
     * (#2586 review, P2); as part of the words it is in the stored conversation, because the
     * words are what every screen saves.
     */
    fun answerText(ifBlank: String): String =
        listOfNotNull(answer.ifBlank { ifBlank }, refusalNotice()).joinToString("\n\n")
}

@Serializable
data class AuditEntry(
    val ts: String = "",
    val tool: String = "",
    val risk: String = "",
    val outcome: String = "",
    val origin: String = "local",
    @SerialName("result_summary")
    val rawResultSummary: String = "",
) {
    /** Operator-facing copy. Raw server evidence stays available above. */
    val result_summary: String
        get() = desktopAuditOperatorSummary(tool, rawResultSummary)
}

@Serializable
private data class AuditResponse(val entries: List<AuditEntry> = emptyList())

class ToolsException(message: String, val status: Int? = null) : RuntimeException(message)

/**
 * Operator-facing ToolsClient errors carry operation + status only. Response
 * bodies and streamed `error` fields are server-controlled and are never
 * interpolated (#1373/#1375 class: paths, tokens, internals).
 */
internal object ToolsClientErrors {
    fun http(operation: String, status: Int): String = "$operation failed ($status)"
    fun invalidResponse(operation: String): String = "$operation failed (invalid response)"
    fun remote(operation: String): String = "$operation failed (remote error)"

    const val INTERRUPTED =
        "vaerktoejsturen blev afbrudt undervejs — forbindelsen lukkede før riggen var færdig; prøv igen"

    /**
     * pair/start answers 401 only when MODELRIG_ADMIN_KEY is set and no matching
     * X-Admin-Key came (handlers.go handlePairStart). The desktop does not hold that key,
     * so it says where a code can be made instead (rig run 20/12, F5, #2275 7891000652).
     * No status number in the text: apiErrorHint would read "(401)" as refused access.
     */
    const val PAIR_START_NEEDS_ADMIN_KEY =
        "riggen kræver admin-nøglen (MODELRIG_ADMIN_KEY) for at lave en parringskode. " +
            "Lav koden på riggen med modelrig-server -pair, og indtast den på telefonen"

    /** The error for a failed pair/start: its own sentence for 401, the generic one otherwise. */
    fun pairStart(status: Int): String =
        if (status == 401) PAIR_START_NEEDS_ADMIN_KEY else http("pair/start", status)

    // pair/claim: 401 is about the code (unknown, used or run out), never about this desktop's
    // own access, so none of these carries a number that apiErrorHint would read as that.
    const val PAIR_CLAIM_REFUSED =
        "riggen godtog ikke koden. Den er forkert, allerede brugt eller udløbet. Prøv igen med en ny kode"
    const val PAIR_CLAIM_THROTTLED = "for mange forsøg på kort tid. Vent lidt, og prøv igen"
    const val PAIR_CLAIM_FAILED = "riggen kunne ikke gennemføre parringen. Prøv igen med en ny kode"

    /** The error for a failed pair/claim (handlers.go handlePairClaim). */
    fun pairClaim(status: Int): String = when (status) {
        401 -> PAIR_CLAIM_REFUSED
        429 -> PAIR_CLAIM_THROTTLED
        else -> PAIR_CLAIM_FAILED
    }
}

class ToolsClient(baseUrl: String, private val bearer: String?) {
    private val base = baseUrl.trimEnd('/')
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = false }
    private val http: HttpClient = HttpClient.newBuilder()
        .connectTimeout(Duration.ofSeconds(10))
        .build()

    private fun builder(path: String): HttpRequest.Builder {
        val b = HttpRequest.newBuilder(URI.create("$base$path"))
            .header("Content-Type", "application/json")
            // The tools turn is non-streaming and the model may be cold --
            // mirror the app's generous voiceHttp budget, not the 120s chat one.
            .timeout(Duration.ofMinutes(5))
        if (!bearer.isNullOrBlank()) b.header("Authorization", "Bearer $bearer")
        return b
    }

    /**
     * Minter EN parringskode uden at bruge den — koden er til en ANDEN enhed
     * (telefonen), som selv claimer den. Desktop'en maa altsaa ikke gaa videre
     * til /pair/claim her; goer den det, er koden brugt op inden telefonen ser
     * den.
     */
    fun mintPairingCode(): String {
        val startReq = builder("/api/v1/pair/start")
            .POST(HttpRequest.BodyPublishers.ofString("{}"))
            .build()
        val resp = http.send(startReq, HttpResponse.BodyHandlers.ofString())
        if (resp.statusCode() !in 200..299)
            throw ToolsException(ToolsClientErrors.pairStart(resp.statusCode()))
        val code = json.decodeFromString<PairStartResponse>(resp.body()).code
        if (code.isEmpty()) throw ToolsException(ToolsClientErrors.invalidResponse("pair/start"))
        return code
    }

    /** Dev-mode pairing: start -> code -> claim -> token, in one call.
     *  Mirrors the phone flow; MODELRIG_ADMIN_KEY-protected rigs refuse the open
     *  start with 401, which surfaces as PAIR_START_NEEDS_ADMIN_KEY. */
    fun pair(deviceName: String): String {
        val startReq = builder("/api/v1/pair/start")
            .POST(HttpRequest.BodyPublishers.ofString("{}"))
            .build()
        val startResp = http.send(startReq, HttpResponse.BodyHandlers.ofString())
        if (startResp.statusCode() !in 200..299)
            throw ToolsException(ToolsClientErrors.pairStart(startResp.statusCode()))
        val code = json.decodeFromString<PairStartResponse>(startResp.body()).code
        if (code.isEmpty()) throw ToolsException(ToolsClientErrors.invalidResponse("pair/start"))

        val claimBody = json.encodeToString(PairClaimRequest(device_name = deviceName, code = code))
        val claimReq = builder("/api/v1/pair/claim")
            .POST(HttpRequest.BodyPublishers.ofString(claimBody))
            .build()
        val claimResp = http.send(claimReq, HttpResponse.BodyHandlers.ofString())
        if (claimResp.statusCode() !in 200..299)
            throw ToolsException(ToolsClientErrors.pairClaim(claimResp.statusCode()))
        val token = json.decodeFromString<PairClaimResponse>(claimResp.body()).token
        if (token.isEmpty()) throw ToolsException(ToolsClientErrors.invalidResponse("pair/claim"))
        return token
    }

    fun toolsChat(
        message: String,
        model: String?,
        history: List<Pair<String, String>>,
        system: String?,
        conversationImageJobs: List<String>? = null,
    ): ToolTurn {
        val body = json.encodeToString(
            ToolChatRequest(
                message = message,
                model = model,
                history = history.map { ToolMsg(it.first, it.second) },
                system = system?.takeIf { it.isNotBlank() },
                conversation_image_jobs = conversationImageJobs,
            ),
        )
        val req = builder("/api/v1/tools/chat")
            .POST(HttpRequest.BodyPublishers.ofString(body))
            .build()
        val resp = http.send(req, HttpResponse.BodyHandlers.ofString())
        if (resp.statusCode() !in 200..299) {
            RigRefusal.fromErrorBody(resp.statusCode(), resp.body())?.let { throw RigRefusedException(it) }
            throw ToolsException(ToolsClientErrors.http("tools chat", resp.statusCode()))
        }
        return json.decodeFromString<ToolTurn>(resp.body())
    }

    /**
     * Samme tur som [toolsChat], men riggen fortaeller undervejs hvad den laver.
     *
     * En vaerktoejstur kan tage lang tid -- modellen taenker, et vaerktoej
     * koerer, modellen taenker igen -- og med det gamle endpoint sker alt det
     * bag en lukket doer: brugeren ser een statisk tekst og ingen tegn paa liv
     * foer svaret lander. Her kommer fasen loebende.
     *
     * [onPhase] kaldes paa laesetraaden, ikke paa UI-traaden. Kalderen laegger
     * selv opdateringen over paa sin egen scope.
     *
     * Fail-closed som resten af stroem-laeserne: en udtoemt stroem UDEN en
     * resultatlinje er en fejl, ikke en tom succes. Et droppet socket afslutter
     * body'en praecis som en faerdig tur, saa fravaeret af resultatet er det
     * eneste der skelner dem.
     */
    fun toolsChatStream(
        message: String,
        model: String?,
        history: List<Pair<String, String>>,
        system: String?,
        conversationImageJobs: List<String>? = null,
        conversationId: String? = null,
        // U1-S3f-2: the rig records this tool turn (#2628, design doc section 14). Null:
        // unrecorded, exactly as before. Before onPhase, which callers pass as a trailing lambda.
        record: RecordedTurn? = null,
        onPhase: (String) -> Unit = {},
    ): ToolTurn {
        val body = json.encodeToString(
            ToolChatRequest(
                message = message,
                model = model,
                history = history.map { ToolMsg(it.first, it.second) },
                system = system?.takeIf { it.isNotBlank() },
                conversation_id = conversationId,
                conversation_image_jobs = conversationImageJobs,
            ),
        )
        val reqBuilder = builder("/api/v1/tools/chat/stream")
            .POST(HttpRequest.BodyPublishers.ofString(body))
        // The headers only name the turn; the body is the same either way.
        record?.let {
            reqBuilder.header(ConversationClient.CONVERSATION_HEADER, it.conversationId)
            reqBuilder.header(ConversationClient.MESSAGE_HEADER, it.clientMessageId)
        }
        val req = reqBuilder.build()
        val resp = try {
            http.send(req, HttpResponse.BodyHandlers.ofLines())
        } catch (e: java.io.IOException) {
            // A recorded turn whose request broke has an unknown fate on the rig (as RAG).
            if (record != null) throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
            throw e
        }
        if (resp.statusCode() !in 200..299) {
            val errorBody = RigRefusal.boundedBody(resp.body())
            RigRefusal.fromErrorBody(resp.statusCode(), errorBody)
                ?.let { throw RigRefusedException(it) }
            if (record != null) {
                // As the recorded chat and document turns: only the authority's own 410 is a
                // deletion; every other answer to a recorded turn is typed and fails closed.
                if (ConversationClient.isAuthorityGone(resp.statusCode(), errorBody, resp.previousResponse().isPresent)) {
                    throw ConversationGoneException()
                }
                throw ConversationTurnRefusedException.fromResponse(resp.statusCode(), errorBody)
            }
            throw ToolsException(ToolsClientErrors.http("tools chat", resp.statusCode()))
        }
        // As the document turn: a rig that records the turn says so before it runs it.
        if (record != null && resp.headers().firstValue(ConversationTurnRefusedException.USER_SEQ_HEADER)
                .orElse(null)?.toLongOrNull()?.let { it > 0 } != true
        ) {
            resp.body().close()
            throw ConversationTurnRefusedException(ConversationTurnRefusedException.NOT_RECORDED)
        }
        var turn: ToolTurn? = null
        // An error line is the worker's own failure: the rig records no answer for it (section
        // 14), so it keeps its own text and is not reported as an unknown fate.
        var failedOnRig = false
        try {
        resp.body().forEach { line ->
            if (line.isBlank()) return@forEach
            runCatching {
                json.decodeFromString(ToolStreamLine.serializer(), line)
            }.getOrNull()?.let { parsed ->
                when {
                    parsed.error != null -> {
                        // The rig's refusal travels as a line once the stream has begun (#2585).
                        RigRefusal.fromStreamError(parsed.status, parsed.reason)?.let { throw RigRefusedException(it) }
                        failedOnRig = true
                        throw ToolsException(ToolsClientErrors.remote("tools chat"))
                    }
                    parsed.result != null -> turn = parsed.result
                    parsed.phase != null -> onPhase(parsed.phase)
                }
            }
        }
        } catch (e: Exception) {
            if (record != null && !failedOnRig && e !is RigRefusedException &&
                e !is ConversationTurnRefusedException && e !is ConversationGoneException
            ) {
                throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
            }
            throw e
        }
        // A recorded turn that ends without its result has an unknown fate on the rig.
        if (turn == null && record != null) throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
        return turn ?: throw ToolsException(ToolsClientErrors.INTERRUPTED)
    }

    /** 409 = already used, 410 = expired -- both surface as thrown text, the
     *  UI shows them honestly instead of pretending. */
    fun toolsConfirm(confirmationId: String, approve: Boolean, record: RecordedTurn? = null): ToolTurn {
        val body = json.encodeToString(
            ToolConfirmRequest(confirmation_id = confirmationId,
                               decision = if (approve) "approve" else "deny"),
        )
        val reqBuilder = builder("/api/v1/tools/confirm")
            .POST(HttpRequest.BodyPublishers.ofString(body))
        // U1-S3f-2: a recorded turn's card is confirmed with that turn's headers (#2628
        // section 14); the rig refuses it without them, before the worker.
        record?.let {
            reqBuilder.header(ConversationClient.CONVERSATION_HEADER, it.conversationId)
            reqBuilder.header(ConversationClient.MESSAGE_HEADER, it.clientMessageId)
        }
        val resp = http.send(reqBuilder.build(), HttpResponse.BodyHandlers.ofString())
        if (resp.statusCode() !in 200..299) {
            if (record != null) {
                val errorBody = resp.body()?.take(4096)
                if (ConversationClient.isAuthorityGone(resp.statusCode(), errorBody, resp.previousResponse().isPresent)) {
                    throw ConversationGoneException()
                }
                // The rig's own refusals before the worker are typed; the worker's keep their status.
                ConversationTurnRefusedException.ofConfirm(resp.statusCode(), errorBody)?.let { throw it }
            }
            throw ToolsException(ToolsClientErrors.http("tools confirm", resp.statusCode()), resp.statusCode())
        }
        return json.decodeFromString<ToolTurn>(resp.body())
    }

    fun toolsAudit(limit: Int = 50): List<AuditEntry> {
        val req = builder("/api/v1/tools/audit?limit=$limit").GET().build()
        val resp = http.send(req, HttpResponse.BodyHandlers.ofString())
        if (resp.statusCode() !in 200..299)
            throw ToolsException(ToolsClientErrors.http("tools audit", resp.statusCode()))
        return json.decodeFromString<AuditResponse>(resp.body()).entries
    }
}
