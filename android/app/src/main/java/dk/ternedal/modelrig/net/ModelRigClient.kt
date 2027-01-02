package dk.ternedal.modelrig.net

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.json.JSONArray
import dk.ternedal.modelrig.logic.AnsweredBy
import dk.ternedal.modelrig.logic.StreamContract
import dk.ternedal.modelrig.logic.StreamEvent
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/**
 * Client error whose message `safeErrorText` shows verbatim. Sealed so the
 * hierarchy is closed by the compiler: only the two leaves in this package
 * exist. `ModelRigException("...")` keeps working through the companion and
 * creates a [ModelRigClientException].
 */
sealed class ModelRigException(message: String) : RuntimeException(message) {
    companion object {
        operator fun invoke(message: String, status: Int? = null): ModelRigException = ModelRigClientException(message, status)
    }
}

/**
 * Client-authored error text (operation + status, or client validation).
 * [status] is the HTTP code where the caller branches on it (never shown).
 */
class ModelRigClientException internal constructor(message: String, val status: Int? = null) : ModelRigException(message)

/**
 * Client for the ModelRig backend. Two calls for V1:
 *   - claimPairing: POST /api/v1/pair/claim  (exchange a code for a device token)
 *   - chat:         POST /api/v1/chat         (backend proxies Ollama; non-streaming)
 *
 * Blocking OkHttp — always call from a background dispatcher (Dispatchers.IO).
 */
class ModelRigClient(baseUrl: String, private val token: String? = null) {

    private val base = baseUrl.trimEnd('/')

    private val http = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(120, TimeUnit.SECONDS)
        .build()

    /**
     * Voice turns need a much longer read timeout than text chat. The first
     * voice turn on a cold rig loads Whisper large-v3 into VRAM (~2.5 GB, tens
     * of seconds), THEN runs the LLM, THEN synthesizes speech -- easily past
     * the 120s chat timeout. Confirmed on Anders' phone 2026-07-09: the first
     * turn died with "Software caused connection abort" while the rig was still
     * working. Subsequent turns are much faster (models stay cached), but the
     * first one must be allowed to finish.
     */
    /** Fast reachability probe: GET /healthz with a 3s budget. Used to fail
     *  fast and degrade honestly when the rig cannot be reached from the phone
     *  -- e.g. cloud+tools on 4G with Tailscale off, where the normal client
     *  hangs its full read timeout on a blackholed tailnet route (on-device
     *  14/7). False on ANY failure; never throws. */
    fun quickHealth(registerCall: ((okhttp3.Call) -> Unit)? = null): Boolean = try {
        val quick = OkHttpClient.Builder()
            .connectTimeout(3, TimeUnit.SECONDS)
            .readTimeout(3, TimeUnit.SECONDS)
            .build()
        // U1-S3 (P2.5b): registered like every other call of the turn, so Stop reaches it
        // (a call registered after Stop is cancelled before it is sent).
        val call = quick.newCall(Request.Builder().url("$base/healthz").get().build())
        registerCall?.invoke(call)
        call.execute().use { it.isSuccessful }
    } catch (_: Exception) {
        false
    }

    /**
     * Riggens egne evner: `capabilities` fra GET /api/v1/health/full (Bearer). Kaldes ved
     * connect, saa fladen kan gate paa hvad den TILSLUTTEDE worker kan i stedet for at vise en
     * knap der fejler naar man trykker. Backenden har ingen /capabilities-rute; det gamle kald
     * fik altid 404 og dermed UNKNOWN (C5 F2).
     *
     * Kaster ALDRIG og returnerer [WorkerCapabilities.UNKNOWN] paa enhver fejl.
     * Et capability-probe der fejler maa ikke vaelte en forbindelse der virker,
     * og UNKNOWN betyder "alt tilgaengeligt" -- se WorkerCapabilities.
     * Ikke-dyb health/full er billig (import-checks plus et Ollama-ping paa hoejst 3 s),
     * derfor eget kort budget frem for det fulde laesetimeout.
     */
    fun workerCapabilities(): WorkerCapabilities = try {
        val quick = OkHttpClient.Builder()
            .connectTimeout(3, TimeUnit.SECONDS)
            .readTimeout(5, TimeUnit.SECONDS)
            .build()
        val rb = Request.Builder().url("$base/api/v1/health/full").get()
        token?.let { rb.header("Authorization", "Bearer $it") }
        quick.newCall(rb.build()).execute().use { resp ->
            if (!resp.isSuccessful) WorkerCapabilities.UNKNOWN
            else WorkerCapabilities.fromHealthFull(resp.body?.string())
        }
    } catch (_: Exception) {
        WorkerCapabilities.UNKNOWN
    }

    private val voiceHttp = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(5, TimeUnit.MINUTES)
        .writeTimeout(2, TimeUnit.MINUTES)  // uploading base64 audio
        .build()

    private val jsonType = "application/json".toMediaType()

    /**
     * The lock's refusal of a save in Viden (the six ingest calls), thrown as what it is.
     * Called for an error answer only: the status is looked at before the body, and the
     * body is read no further than a refusal can be long (one byte past the bound, so that
     * a longer body is seen as longer). Any other error answer returns, and the caller
     * throws its own failure as before.
     *
     * The length that counts is the length of what was received, so it is measured on the
     * bytes, before they are decoded. Decoding drops a byte order mark, and text in another
     * encoding comes out shorter when it is written as UTF-8 again: measured afterwards, an
     * answer over the bound could be taken for one inside it.
     */
    private fun throwIfSaveRefused(resp: Response) {
        RigRefusal.fromErrorBody(resp.code, boundedErrorText(resp))?.let { refusal ->
            throw RigRefusedException(refusal, RefusedAct.SAVE)
        }
    }

    /**
     * An error answer's text, read with a bound (#2589): at most [RigRefusal.MAX_BODY_BYTES]
     * bytes, measured on the bytes before decoding (see above). Null when the answer is
     * longer, empty or unreadable. Nothing past the bound is read into memory.
     */
    private fun boundedErrorText(resp: Response): String? {
        val received = runCatching { resp.peekBody(RigRefusal.MAX_BODY_BYTES + 1).bytes() }.getOrNull() ?: return null
        if (received.size > RigRefusal.MAX_BODY_BYTES) return null
        return runCatching { received.toResponseBody(resp.body?.contentType()).string() }.getOrNull()
    }

    /** Parringssvaret bærer også enhedens id — det bruges til at kende DENNE enhed i enhedslisten. */
    data class Pairing(val token: String, val deviceId: String?)

    /** En parret enhed set fra /api/v1/devices (uden token-hash — den forlader aldrig riggen). */
    data class PairedDevice(
        val id: String,
        val name: String,
        val createdAt: String?,
        val lastSeen: String?,
    )

    fun claimPairing(deviceName: String, code: String): Pairing {
        val body = JSONObject()
            .put("device_name", deviceName)
            .put("code", code)
            .toString()
            .toRequestBody(jsonType)

        val req = Request.Builder()
            .url("$base/api/v1/pair/claim")
            .post(body)
            .build()

        http.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) {
                throw ModelRigException("pairing failed (${resp.code})")
            }
            val root = JSONObject(resp.body?.string().orEmpty())
            val tok = root.optString("token")
            if (tok.isEmpty()) throw ModelRigException("pairing response missing token")
            return Pairing(tok, root.optString("device_id").takeIf { it.isNotEmpty() })
        }
    }

    fun chat(model: String, messages: List<Pair<String, String>>): String {
        val arr = JSONArray()
        for ((role, content) in messages) {
            arr.put(JSONObject().put("role", role).put("content", content))
        }
        val body = JSONObject()
            .put("model", model)
            .put("messages", arr)
            .put("stream", false)
            .toString()
            .toRequestBody(jsonType)

        val builder = Request.Builder()
            .url("$base/api/v1/chat")
            .post(body)
        token?.let { builder.header("Authorization", "Bearer $it") }

        http.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) {
                RigRefusal.fromErrorBody(resp.code, boundedErrorText(resp))?.let { refusal -> throw RigRefusedException(refusal) }
                val status = RigRefusal.chatStatus(resp.code, boundedErrorText(resp))
                throw ModelRigException("chat failed ($status)")
            }
            return JSONObject(resp.body?.string().orEmpty()).optJSONObject("message")?.optString("content").orEmpty()
        }
    }

    /**
     * Kaliv Voice: whether ASR/TTS are enabled on the rig. Returns the parsed
     * status object, or throws. Lets the UI tell the user to install the Voice
     * backends before recording (rather than failing mid-turn).
     */
    fun voiceStatus(): JSONObject {
        val builder = Request.Builder().url("$base/api/v1/voice/status").get()
        token?.let { builder.header("Authorization", "Bearer $it") }
        http.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("voice status failed (${resp.code})")
            val text = resp.body?.string().orEmpty()
            return JSONObject(text)
        }
    }

    /**
     * Kaliv Voice: one spoken turn. Uploads recorded audio (base64 WAV, 16 kHz
     * mono) to the rig, which runs ASR -> LLM -> TTS and returns the transcript,
     * the reply text, and a combined reply WAV (base64) to play back. Voice runs
     * on the rig (that's where ASR/TTS live), so it needs the rig reachable --
     * there's no cloud fallback for voice, unlike text chat.
     *
     * cloudBaseUrl/cloudKey optionally move ONLY the LLM step to Ollama Cloud,
     * so a spoken question can be answered by a large model (e.g. kimi-k2.6)
     * that a 12 GB GPU can't host. ASR and TTS stay local either way. The key
     * goes to the user's own rig over their LAN and isn't stored there.
     *
     * Returns {transcript, reply, audio_base64, time_to_first_audio_s}.
     */
    /**
     * Streaming voice turn: reads the worker's NDJSON (one JSON object per line)
     * and dispatches by "type": onTranscript once (ASR text), onChunk per spoken
     * sentence (with base64 audio to play now), onDone at the end, onError on a
     * pipeline failure. This lets the app start speaking the first sentence while
     * the rest is still generating -- the cure for the buffered endpoint's latency
     * with big cloud models. registerCall hands back the OkHttp Call so the UI can
     * cancel (barge-in / stop).
     */
    fun voiceConverseStream(
        audioB64: String,
        language: String = "da",
        model: String? = null,
        cloudBaseUrl: String? = null,
        cloudKey: String? = null,
        history: List<Pair<String, String>> = emptyList(),
        registerCall: ((okhttp3.Call) -> Unit)? = null,
        // U1-S3e: the rig records this voice turn (#2628, design doc section 15). Null:
        // unrecorded, exactly as before.
        record: RecordedTurn? = null,
        /** The instructions a typed turn to the rig carries; without them the bare model answers aloud. */
        system: String? = null,
        onTranscript: (String) -> Unit,
        onChunk: (index: Int, text: String, audioB64: String, utteranceId: String?, spoken: String?) -> Unit,
        /** Who answered, just before [onDone]. Not called when the rig names nobody. */
        onPerson: (String) -> Unit = {},
        onDone: (reply: String, model: String?, viaCloud: Boolean) -> Unit,
        onError: (status: Int, detail: String) -> Unit,
    ) {
        val payload = JSONObject().put("audio_base64", audioB64).put("language", language)
        // Voice cloud consent authorizes only this turn, not prior local chat.
        // Block context egress at the client as well as at the worker.
        if (cloudBaseUrl == null && cloudKey == null && history.isNotEmpty()) {
            val previous = org.json.JSONArray()
            history.takeLast(12).forEach { (role, content) ->
                if ((role == "user" || role == "assistant") && content.isNotBlank()) {
                    previous.put(JSONObject().put("role", role).put("content", content.take(4000)))
                }
            }
            payload.put("history", previous)
        }
        if (model != null) payload.put("model", model)
        // Like the history: a cloud answer gets the spoken words alone.
        if (cloudBaseUrl == null && cloudKey == null) system?.takeIf { it.isNotBlank() }?.let { payload.put("system", it) }
        if (cloudBaseUrl != null && cloudKey != null) {
            payload.put("llm_base_url", cloudBaseUrl)
            payload.put("llm_api_key", cloudKey)
        }
        val body = payload.toString().toRequestBody(jsonType)
        val builder = Request.Builder().url("$base/api/v1/voice/converse/stream").post(body)
        token?.let { builder.header("Authorization", "Bearer $it") }
        // The headers only name the turn; the body is the same either way.
        record?.let {
            builder.header(ConversationClient.CONVERSATION_HEADER, it.conversationId)
            builder.header(ConversationClient.MESSAGE_HEADER, it.clientMessageId)
        }
        val call = voiceHttp.newCall(builder.build())
        registerCall?.invoke(call)
        try {
        call.execute().use { resp ->
            if (!resp.isSuccessful) {
                val errorBody = boundedErrorText(resp)
                RigRefusal.fromErrorBody(resp.code, errorBody)?.let { refusal -> throw RigRefusedException(refusal) }
                if (record != null) {
                    // As the recorded chat turn: only the authority's own 410 is a deletion; the
                    // rig's checks before the worker are typed and fail closed.
                    if (resp.code == 410 && ConversationClient.isAuthorityGone(resp, errorBody)) throw ConversationGoneException()
                    throw ConversationTurnRefusedException.fromResponse(resp.code, errorBody)
                }
                throw ModelRigException("voice stream failed (${resp.code})")
            }
            val source = resp.body?.source() ?: throw ModelRigException("empty response body")
            // The application-level NDJSON done/error event is final even
            // when a proxy keeps HTTP open. use{} closes the OkHttp response.
            // A chunk is part of the reply (text and audio); the transcript is the user's own words.
            var sawReply = false
            var sawWords = false
            // U1-S3e rev. 3 (P2.4a on #2643): a recorded turn is complete only as the rig's
            // journal sees it (section 15): one transcript, then `done`, then nothing but a clean
            // end of the stream, with words in both. Anything else after `done` means the rig
            // did not record it, and a broken stream after `done` leaves it unknown: either way
            // nothing is saved here (UNCERTAIN) and the next sync brings what the rig has.
            var heard: String? = null
            var recordedDone: StreamEvent.Done? = null
            while (true) {
                val line = source.readUtf8Line() ?: break
                if (recordedDone != null) {
                    if (line.isNotBlank()) throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
                    continue
                }
                when (val ev = StreamContract.parse(line)) {
                    is StreamEvent.Phase -> Unit
                    is StreamEvent.Transcript -> {
                        if (record != null && heard != null) {
                            throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
                        }
                        heard = ev.text
                        onTranscript(ev.text)
                    }
                    is StreamEvent.Chunk -> { sawReply = true; if (ev.text.isNotBlank()) sawWords = true; onChunk(ev.index, ev.text, ev.audioB64, ev.utteranceId, ev.spoken) }
                    is StreamEvent.Done -> {
                        if (record == null) {
                            if (sawWords || ev.reply.isNotBlank()) ev.person?.let(onPerson)
                            onDone(ev.reply, ev.model, ev.viaCloud)
                            return@use
                        }
                        if (heard.isNullOrBlank() || ev.reply.isBlank()) {
                            throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
                        }
                        recordedDone = ev
                    }
                    is StreamEvent.Failure -> {
                        // The rig refused the turn (the egress lock): a decision, not a pipeline
                        // failure. Thrown, so it is never worded from its status code.
                        ev.refusal?.let { refusal -> throw RigRefusedException(refusal, afterContent(sawReply)) }
                        onError(ev.status, ev.message)
                        return@use
                    }
                    else -> {}
                }
            }
            recordedDone?.let { done ->
                done.person?.let(onPerson)
                onDone(done.reply, done.model, done.viaCloud)
                return@use
            }
            // HTTP 200 with EOF but without a terminal event is truncated.
            throw ModelRigException(
                "stemmesvaret blev afbrudt — forbindelsen lukkede før riggen var færdig; prøv igen"
            )
        }
        } catch (e: Exception) {
            // U1-S3e: a recorded voice turn is recorded both-or-none when its stream ends
            // complete on the rig (section 15). One that ends here without `done`, for a reason
            // that is not the rig's typed answer or Stop, may still have been recorded there:
            // its fate is unknown, and nothing is saved here (the next sync brings what the rig
            // has). An error line is the rig's own failure: nothing recorded (onError above).
            if (record != null && !call.isCanceled() && e !is RigRefusedException &&
                e !is ConversationTurnRefusedException && e !is ConversationGoneException &&
                e !is java.util.concurrent.CancellationException
            ) {
                throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
            }
            throw e
        }
    }

    fun voiceConverse(
        audioB64: String,
        language: String = "da",
        model: String? = null,
        cloudBaseUrl: String? = null,
        cloudKey: String? = null,
    ): JSONObject {
        val payload = JSONObject().put("audio_base64", audioB64).put("language", language)
        if (model != null) payload.put("model", model)
        if (cloudBaseUrl != null && cloudKey != null) {
            payload.put("llm_base_url", cloudBaseUrl)
            payload.put("llm_api_key", cloudKey)
        }
        val body = payload.toString().toRequestBody(jsonType)
        val builder = Request.Builder().url("$base/api/v1/voice/converse").post(body)
        token?.let { builder.header("Authorization", "Bearer $it") }
        voiceHttp.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) {
                // The status is looked at before the body, and an error answer is read no
                // further than a refusal can be long (as on the two streams): what a server
                // sends with an error is not read whole into memory.
                val errorBody = boundedErrorText(resp)
                RigRefusal.fromErrorBody(resp.code, errorBody)?.let { refusal -> throw RigRefusedException(refusal) }
                throw ModelRigException("voice failed (${resp.code})")
            }
            return JSONObject(resp.body?.string().orEmpty())
        }
    }

    /**
     * Streaming chat: invokes onDelta per NDJSON token chunk as it arrives.
     * `registerCall` (optional) hands back the underlying OkHttp Call so the UI
     * can cancel an in-flight generation (Stop button). Cancelling makes the
     * blocking read throw, which ends the stream cleanly.
     */
    fun chatStream(
        model: String,
        messages: List<Pair<String, String>>,
        registerCall: ((okhttp3.Call) -> Unit)? = null,
        imageB64: String? = null,
        record: RecordedTurn? = null,
        /** Who answers, just before the first words: a rig that fails before them answered nothing. */
        onPerson: (String) -> Unit = {},
        onDelta: (String) -> Unit,
    ) {
        val arr = JSONArray()
        for ((i, m) in messages.withIndex()) {
            val (role, content) = m
            val msg = JSONObject().put("role", role).put("content", content)
            // Vision: attach base64 image to the current (last) user message
            // only. The backend forwards it to Ollama unchanged. Requires a
            // vision-capable model pulled on the rig (e.g. llama3.2-vision).
            if (imageB64 != null && i == messages.lastIndex && role == "user") {
                msg.put("images", JSONArray().put(imageB64))
            }
            arr.put(msg)
        }
        val body = JSONObject()
            .put("model", model)
            .put("messages", arr)
            .put("stream", true)
            .toString()
            .toRequestBody(jsonType)

        val builder = Request.Builder().url("$base/api/v1/chat").post(body)
        token?.let { builder.header("Authorization", "Bearer $it") }
        // U1-S2: the rig records this turn in the conversation authority. The headers
        // only name the turn; the body is the same either way.
        record?.let {
            builder.header(ConversationClient.CONVERSATION_HEADER, it.conversationId)
            builder.header(ConversationClient.MESSAGE_HEADER, it.clientMessageId)
        }

        val call = http.newCall(builder.build())
        registerCall?.invoke(call)
        var emitted = false
        try {
            call.execute().use { resp ->
                if (!resp.isSuccessful) {
                    // A refusal is a few short fields: one byte past the bound is read so
                    // that a longer body is seen as longer, and is then not read as one.
                    val errorBody = boundedErrorText(resp)
                    RigRefusal.fromErrorBody(resp.code, errorBody)?.let { refusal -> throw RigRefusedException(refusal) }
                    if (record != null) {
                        // U1-S3c (P2.1 on #2629): only the conversation authority's own 410 is a
                        // deletion; any other 410 is an answer the turn cannot trust (typed below).
                        if (resp.code == 410 && ConversationClient.isAuthorityGone(resp, errorBody)) throw ConversationGoneException()
                        // P2.4: every answer to a recorded turn is typed and fails closed: the
                        // authority's decisions by status, any other 5xx as uncertain.
                        throw ConversationTurnRefusedException.fromResponse(resp.code, errorBody)
                    }
                    val status = RigRefusal.chatStatus(resp.code, errorBody)
                    throw ModelRigException("chat failed ($status)")
                }
                val source = resp.body?.source() ?: throw ModelRigException("empty response body")
                // One contract for every stream (StreamContract): the body running
                // out is not completion -- a proxy timeout ends it identically --
                // and an in-stream {"error"} line is a failure, not an empty delta
                // to drop on the floor. Both bit here before 1.58.49.
                var sawDone = false
                var sawContent = false
                var person = AnsweredBy.of(resp.header(AnsweredBy.ID_HEADER), resp.header(AnsweredBy.NAME_HEADER))
                fun words(text: String) {
                    sawContent = true; emitted = true
                    if (text.isNotBlank()) { person?.let(onPerson); person = null }
                    onDelta(text)
                }
                while (!source.exhausted()) {
                    val line = source.readUtf8Line() ?: break
                    when (val ev = StreamContract.parse(line)) {
                        is StreamEvent.Delta -> words(ev.text)
                        is StreamEvent.Done -> {
                            if (ev.trailingDelta.isNotEmpty()) words(ev.trailingDelta)
                            sawDone = true
                        }
                        is StreamEvent.Failure -> {
                            ev.refusal?.let { refusal -> throw RigRefusedException(refusal, afterContent(sawContent)) }
                            throw ModelRigException(ClientErrorText.remote("chat"))
                        }
                        else -> {}
                    }
                }
                StreamContract.terminalFailure(sawDone, sawContent)?.let { throw ModelRigException(it) }
            }
        } catch (e: Exception) {
            // P2.4: a recorded turn that ends before any answer, for a reason that is not the
            // rig's typed decision, has an unknown fate on the rig: a broken connection, an
            // empty or cut 200 stream, an error event, a 5xx. It may still be running there, or
            // already recorded, so it is not the cloud's to answer: the user retries the same
            // message. Stop, the egress refusal (#2576) and the authority's own answers keep
            // their type; an unrecorded turn and any failure after the first byte are unchanged.
            if (record != null && !emitted && !call.isCanceled() &&
                e !is RigRefusedException && e !is ConversationTurnRefusedException &&
                e !is ConversationGoneException && e !is java.util.concurrent.CancellationException
            ) {
                throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
            }
            throw e
        }
    }

    /**
     * RAG chat: retrieval-augmented answer over ingested sources, streamed.
     * The first NDJSON line is `{"sources":[{"source","chunk_index","score"}]}`,
     * reported via onSources before any content deltas. `sourceFilter` narrows
     * retrieval to one ingested source name; null searches all sources.
     */
    fun ragChatStream(
        query: String,
        model: String?,
        sourceFilter: String?,
        /** The instructions a typed turn to the rig carries (U4-P2a); the person chosen there comes first. */
        system: String? = null,
        registerCall: ((okhttp3.Call) -> Unit)? = null,
        // U1-S3d: the rig records this document turn (#2628, design doc section 13). Null:
        // unrecorded, exactly as before.
        record: RecordedTurn? = null,
        onSources: (List<String>) -> Unit,
        onDelta: (String) -> Unit,
        onPhase: (String) -> Unit = {},
        /** As [chatStream]: just before the first words. */
        onPerson: (String) -> Unit = {},
    ) {
        val body = JSONObject()
            .put("query", query)
            .put("top_k", 4)
            .apply {
                if (model != null) put("model", model)
                if (sourceFilter != null) put("source", sourceFilter)
                if (!system.isNullOrBlank()) put("system", system)
            }
            .toString()
            .toRequestBody(jsonType)

        val builder = Request.Builder().url("$base/api/v1/rag/chat").post(body)
        token?.let { builder.header("Authorization", "Bearer $it") }
        // The headers only name the turn; the body is the same either way (as chatStream).
        record?.let {
            builder.header(ConversationClient.CONVERSATION_HEADER, it.conversationId)
            builder.header(ConversationClient.MESSAGE_HEADER, it.clientMessageId)
        }

        val call = http.newCall(builder.build())
        registerCall?.invoke(call)
        var emitted = false
        try {
        call.execute().use { resp ->
            if (!resp.isSuccessful) {
                val errorBody = boundedErrorText(resp)
                RigRefusal.fromErrorBody(resp.code, errorBody)?.let { refusal -> throw RigRefusedException(refusal) }
                if (record != null) {
                    // As chatStream: only the authority's own 410 is a deletion; every other
                    // answer to a recorded turn is typed and fails closed.
                    if (resp.code == 410 && ConversationClient.isAuthorityGone(resp, errorBody)) throw ConversationGoneException()
                    throw ConversationTurnRefusedException.fromResponse(resp.code, errorBody)
                }
                throw ModelRigException("rag chat failed (${resp.code})")
            }
            // U1-S3d (review P2.1): a rig that records the turn says so before it runs it
            // (#2628). A rig without that answers the document turn unrecorded; its answer is
            // not shown, so the phone and the rig cannot part ways over it.
            if (record != null && resp.header(ConversationTurnRefusedException.USER_SEQ_HEADER)?.toLongOrNull()?.let { it > 0 } != true) {
                throw ConversationTurnRefusedException(ConversationTurnRefusedException.NOT_RECORDED)
            }
            val source = resp.body?.source() ?: throw ModelRigException("empty response body")
            // The sources header is now recognised by SHAPE, not by position --
            // it was "the first line", which quietly meant a stream that opened
            // with anything else lost its header handling.
            var sawDone = false
            var sawContent = false
            var person: String? = null
            fun words(text: String) {
                sawContent = true; emitted = true
                if (text.isNotBlank()) { person?.let(onPerson); person = null }
                onDelta(text)
            }
            while (!source.exhausted()) {
                val line = source.readUtf8Line() ?: break
                when (val ev = StreamContract.parse(line)) {
                    is StreamEvent.Sources -> onSources(ev.names)
                    // En fase er IKKE indhold: sawContent bliver staaende, saa
                    // en stroem der kun naaede at annoncere en fase rapporteres
                    // som "aldrig startet", ikke som "afbrudt undervejs".
                    is StreamEvent.Phase -> { ev.person?.let { person = it }; onPhase(ev.name) }
                    is StreamEvent.Delta -> words(ev.text)
                    is StreamEvent.Done -> {
                        if (ev.trailingDelta.isNotEmpty()) words(ev.trailingDelta)
                        sawDone = true
                    }
                    is StreamEvent.Failure -> {
                        // The refusal travels as a line once the stream has begun.
                        ev.refusal?.let { refusal -> throw RigRefusedException(refusal, afterContent(sawContent)) }
                        throw ModelRigException(ClientErrorText.remote("rag chat"))
                    }
                    else -> {}
                }
            }
            StreamContract.terminalFailure(sawDone, sawContent)?.let { throw ModelRigException(it) }
        }
        } catch (e: Exception) {
            // As chatStream (P2.4): a recorded turn that ends before any answer, for a reason
            // that is not the rig's typed decision, has an unknown fate there (it may still run,
            // or be recorded already). The sources and phase lines are not an answer. Stop, the
            // egress refusal and the authority's own answers keep their type.
            if (record != null && !emitted && !call.isCanceled() &&
                e !is RigRefusedException && e !is ConversationTurnRefusedException &&
                e !is ConversationGoneException && e !is java.util.concurrent.CancellationException
            ) {
                throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
            }
            throw e
        }
    }

    /**
     * En RAG-kilde med rigens egne tal: antal udsnit og hvornår den sidst
     * blev indekseret. Begge felter HAR ligget i /rag/sources hele tiden —
     * klienten smed dem bare væk før nu.
     */
    data class RagSource(
        val name: String,
        val chunks: Int,
        val lastIngestedAt: Double?,
        /**
         * Om kilden må hentes fra. Ældre rigge kender ikke feltet — så regnes
         * kilden som TÆNDT, hvilket er præcis den adfærd de faktisk har.
         */
        val enabled: Boolean = true,
    )

    /** Kilder med tal. Rækkefølgen er rigens: nyest indekseret først. */
    fun listRagSourceDetails(): List<RagSource> {
        val rb = Request.Builder().url("$base/api/v1/rag/sources")
        token?.let { rb.header("Authorization", "Bearer $it") }
        http.newCall(rb.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("rag sources failed (${resp.code})")
            val text = resp.body?.string().orEmpty()
            val arr = JSONObject(text).optJSONArray("sources") ?: return emptyList()
            val out = ArrayList<RagSource>(arr.length())
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val name = o.optString("source")
                if (name.isEmpty()) continue
                out.add(
                    RagSource(
                        name = name,
                        chunks = o.optInt("chunks", 0),
                        lastIngestedAt = if (o.isNull("last_ingested_at")) null else o.optDouble("last_ingested_at"),
                        enabled = o.optBoolean("enabled", true),
                    ),
                )
            }
            return out
        }
    }

    /**
     * Tænder eller slukker for hentning fra én kilde.
     *
     * Sletter intet: chunksene bliver, og kontakten kan vippes tilbage.
     * Returnerer RIGGENS tilstand bagefter — klienten antager aldrig at dens
     * egen skrivning lykkedes.
     */
    fun setRagSourceEnabled(source: String, enabled: Boolean): Boolean {
        val payload = JSONObject().put("source", source).put("enabled", enabled)
        val rb = Request.Builder()
            .url("$base/api/v1/rag/source/enabled")
            .post(payload.toString().toRequestBody(jsonType))
        token?.let { rb.header("Authorization", "Bearer $it") }
        http.newCall(rb.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("rag source toggle failed (${resp.code})")
            val text = resp.body?.string().orEmpty()
            return JSONObject(text).optBoolean("enabled", enabled)
        }
    }

    /**
     * Fjerner ALLE udsnit for en kilde og returnerer hvor mange der blev slettet.
     * Riggen svarer 404 hvis kilden ikke har nogen udsnit — det er ikke en
     * stille succes, og kaldet kaster derfor også dér.
     */
    fun deleteRagSource(source: String): Int {
        val encoded = java.net.URLEncoder.encode(source, "UTF-8")
        val rb = Request.Builder().url("$base/api/v1/rag/source?source=$encoded").delete()
        token?.let { rb.header("Authorization", "Bearer $it") }
        http.newCall(rb.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("rag delete failed (${resp.code})")
            val text = resp.body?.string().orEmpty()
            return JSONObject(text).optInt("removed", 0)
        }
    }

    /** Lists ingested RAG source names (for the source-filter picker). */
    fun listRagSources(): List<String> {
        val rb = Request.Builder().url("$base/api/v1/rag/sources")
        token?.let { rb.header("Authorization", "Bearer $it") }
        http.newCall(rb.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("rag sources failed (${resp.code})")
            val text = resp.body?.string().orEmpty()
            val arr = JSONObject(text).optJSONArray("sources") ?: return emptyList()
            val out = mutableListOf<String>()
            for (i in 0 until arr.length()) {
                val name = arr.optJSONObject(i)?.optString("source").orEmpty()
                if (name.isNotEmpty()) out.add(name)
            }
            return out
        }
    }

    /** Lists available model names via the backend's /api/v1/models. */
    /**
     * Actually checks the rig responds, rather than trusting that a URL and
     * token are stored. GET /healthz is unauthenticated, so this works even if
     * the token has gone stale. Short timeout: this is a liveness check, not a
     * request that should hang the UI.
     *
     * Exists because "✓ forbundet" used to mean only "a pairing is saved" --
     * Anders hit this on 2026-07-09: the app showed "forbundet" while every
     * message silently fell back to cloud, because the rig's IP had changed.
     */
    fun ping(): Boolean {
        return try {
            val pingHttp = OkHttpClient.Builder()
                .connectTimeout(3, TimeUnit.SECONDS)
                .readTimeout(3, TimeUnit.SECONDS)
                .build()
            val req = Request.Builder().url("$base/healthz").get().build()
            pingHttp.newCall(req).execute().use { it.isSuccessful }
        } catch (_: Exception) {
            false
        }
    }

    fun listModels(): List<String> {
        val rb = Request.Builder().url("$base/api/v1/models")
        token?.let { rb.header("Authorization", "Bearer $it") }
        http.newCall(rb.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("models failed (${resp.code})")
            val text = resp.body?.string().orEmpty()
            val arr = JSONObject(text).optJSONArray("models") ?: return emptyList()
            val out = mutableListOf<String>()
            for (i in 0 until arr.length()) {
                val name = arr.optJSONObject(i)?.optString("name").orEmpty()
                if (name.isNotEmpty()) out.add(name)
            }
            return out
        }
    }

    data class ModelInfo(val name: String, val sizeBytes: Long)
    data class RunningModel(val name: String, val sizeVramBytes: Long, val expiresAt: String)

    /** Installed models with size, for the model-management screen (vs. listModels()'s plain names for the chat picker). */
    fun listModelsDetailed(): List<ModelInfo> {
        val rb = Request.Builder().url("$base/api/v1/models")
        token?.let { rb.header("Authorization", "Bearer $it") }
        http.newCall(rb.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("models failed (${resp.code})")
            val text = resp.body?.string().orEmpty()
            val arr = JSONObject(text).optJSONArray("models") ?: return emptyList()
            val out = mutableListOf<ModelInfo>()
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val name = o.optString("name")
                if (name.isNotEmpty()) out.add(ModelInfo(name, o.optLong("size", 0L)))
            }
            return out
        }
    }

    /** Models currently loaded in memory (Ollama's /api/ps), with VRAM usage and expiry. */
    fun listRunningModels(): List<RunningModel> {
        val rb = Request.Builder().url("$base/api/v1/models/running")
        token?.let { rb.header("Authorization", "Bearer $it") }
        http.newCall(rb.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("running models failed (${resp.code})")
            val text = resp.body?.string().orEmpty()
            val arr = JSONObject(text).optJSONArray("models") ?: return emptyList()
            val out = mutableListOf<RunningModel>()
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val name = o.optString("name")
                if (name.isNotEmpty()) out.add(RunningModel(name, o.optLong("size_vram", 0L), o.optString("expires_at")))
            }
            return out
        }
    }

    /** Parrede enheder. Riggen udleverer aldrig token-hashes — kun id, navn og tidsstempler. */
    fun listDevices(): List<PairedDevice> {
        val rb = Request.Builder().url("$base/api/v1/devices")
        token?.let { rb.header("Authorization", "Bearer $it") }
        http.newCall(rb.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("devices failed (${resp.code})")
            val text = resp.body?.string().orEmpty()
            val arr = JSONObject(text).optJSONArray("devices") ?: return emptyList()
            val out = ArrayList<PairedDevice>(arr.length())
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val id = o.optString("id")
                if (id.isEmpty()) continue
                out.add(
                    PairedDevice(
                        id = id,
                        name = o.optString("name").ifEmpty { "Uden navn" },
                        createdAt = o.optString("created_at").takeIf { it.isNotEmpty() },
                        lastSeen = o.optString("last_seen").takeIf { it.isNotEmpty() },
                    ),
                )
            }
            return out
        }
    }

    /**
     * Fjerner en enheds adgang. Riggen slår enheden op i sit live-lager ved
     * HVERT kald, så et tilbagekaldt token holder op med at virke med det samme
     * — også midt i en igangværende session.
     */
    fun revokeDevice(deviceId: String) {
        val rb = Request.Builder().url("$base/api/v1/devices/$deviceId").delete()
        token?.let { rb.header("Authorization", "Bearer $it") }
        http.newCall(rb.build()).execute().use { resp ->
            if (!resp.isSuccessful) {
                throw ModelRigException("revoke failed (${resp.code})")
            }
        }
    }

    /**
     * Rig-side system measurement (B3a: GET /api/v1/system/status).
     * Every field is nullable on purpose: the endpoint is fail-soft and
     * reports null for anything it cannot measure (no nvidia-smi, unknown
     * OS), so the screen can say "ukendt" honestly instead of failing.
     */
    data class SystemStatus(
        val gpuName: String?,
        val gpuTempC: Int?,
        val gpuUtilPct: Int?,
        val vramTotalMb: Int?,
        val vramUsedMb: Int?,
        val vramFreeMb: Int?,
        val cpuPct: Double?,
        /** Backend-processens levetid i sekunder; null på rigge uden feltet. */
        val uptimeSeconds: Long?,
    )

    /** Resultatet af en VRAM-frigørelse: hvad riggen FAKTISK slap. */
    data class UnloadResult(val unloaded: List<String>, val freedBytes: Long, val failed: List<String>)

    /**
     * Beder riggen slippe alle indlæste modeller (Ollamas keep_alive=0).
     * Ingen processer genstartes; næste prompt indlæser modellen igen.
     * Kaster ved 404 fra ældre rigge — kalderen viser opgraderingsnoten.
     */
    fun unloadModels(): UnloadResult {
        val rb = Request.Builder()
            .url("$base/api/v1/models/unload")
            .post(ByteArray(0).toRequestBody(jsonType))
        token?.let { rb.header("Authorization", "Bearer $it") }
        http.newCall(rb.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("unload failed (${resp.code})")
            val text = resp.body?.string().orEmpty()
            val root = JSONObject(text)
            val names = ArrayList<String>()
            root.optJSONArray("unloaded")?.let { arr ->
                for (i in 0 until arr.length()) {
                    arr.optJSONObject(i)?.optString("name")?.takeIf { it.isNotEmpty() }?.let(names::add)
                }
            }
            val failed = ArrayList<String>()
            root.optJSONArray("failed")?.let { arr ->
                for (i in 0 until arr.length()) {
                    arr.optString(i).takeIf { it.isNotEmpty() }?.let(failed::add)
                }
            }
            return UnloadResult(names, root.optLong("freed_bytes", 0L), failed)
        }
    }

    /** Throws when the rig predates the endpoint (404) — caller shows the upgrade hint. */
    fun systemStatus(): SystemStatus {
        val rb = Request.Builder().url("$base/api/v1/system/status")
        token?.let { rb.header("Authorization", "Bearer $it") }
        http.newCall(rb.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("system status failed (${resp.code})")
            val text = resp.body?.string().orEmpty()
            val root = JSONObject(text)
            val gpu = root.optJSONObject("gpu")
            val cpu = root.optJSONObject("cpu")
            fun JSONObject?.intOrNull(key: String): Int? =
                if (this == null || !has(key) || isNull(key)) null else optInt(key)
            return SystemStatus(
                gpuName = gpu?.optString("name")?.takeIf { it.isNotEmpty() },
                gpuTempC = gpu.intOrNull("temperature_c"),
                gpuUtilPct = gpu.intOrNull("utilization_pct"),
                vramTotalMb = gpu.intOrNull("vram_total_mb"),
                vramUsedMb = gpu.intOrNull("vram_used_mb"),
                vramFreeMb = gpu.intOrNull("vram_free_mb"),
                cpuPct = if (cpu == null || !cpu.has("utilization_pct") || cpu.isNull("utilization_pct")) {
                    null
                } else {
                    cpu.optDouble("utilization_pct")
                },
                uptimeSeconds = if (!root.has("uptime_seconds") || root.isNull("uptime_seconds")) {
                    null
                } else {
                    root.optLong("uptime_seconds")
                },
            )
        }
    }

    /**
     * Pulls (downloads) a model, streaming Ollama's NDJSON progress lines back
     * via [onProgress] (status text, bytes completed, bytes total — total/
     * completed are 0 until the download phase reports them). Can take minutes
     * for a large model; pass [registerCall] to get the underlying OkHttp Call
     * so the caller can cancel it (same pattern as chatStream/ragChatStream).
     */
    fun pullModel(
        name: String,
        registerCall: ((okhttp3.Call) -> Unit)? = null,
        onProgress: (status: String, completed: Long, total: Long) -> Unit,
    ) {
        val body = JSONObject().put("model", name).toString().toRequestBody(jsonType)
        val builder = Request.Builder().url("$base/api/v1/models/pull").post(body)
        token?.let { builder.header("Authorization", "Bearer $it") }
        val call = http.newCall(builder.build())
        registerCall?.invoke(call)
        // Stream END is not success (audit 1.58.36 #7): a proxy timeout or a
        // dropped connection also ends the stream cleanly, and this function
        // used to return normally then -- the UI said "Færdig" for a model
        // that was never installed. Success now requires BOTH Ollama's final
        // {"status":"success"} line AND the model actually appearing in the
        // installed list afterwards.
        var sawSuccess = false
        call.execute().use { resp ->
            if (!resp.isSuccessful) {
                throw ModelRigException("pull failed (${resp.code})")
            }
            val source = resp.body?.source() ?: throw ModelRigException("empty response body")
            while (!source.exhausted()) {
                val line = source.readUtf8Line() ?: break
                if (line.isBlank()) continue
                runCatching {
                    val o = JSONObject(line)
                    val err = o.optString("error")
                    if (err.isNotEmpty()) throw ModelRigException(ClientErrorText.remote("pull"))
                    val st = o.optString("status")
                    if (st == "success") sawSuccess = true
                    onProgress(st, o.optLong("completed", 0L), o.optLong("total", 0L))
                }.onFailure { if (it is ModelRigException) throw it }
            }
        }
        if (!sawSuccess) {
            throw ModelRigException(
                "download-strømmen sluttede uden Ollamas 'success' — hentningen er IKKE fuldført (afbrudt forbindelse eller timeout). Prøv igen."
            )
        }
        // Verify: trust, but check the shelf. Ollama registers untagged names
        // as "<name>:latest".
        val installed = runCatching { listModels() }.getOrElse {
            throw ModelRigException("pull meldte succes, men verifikationen kunne ikke køre — tjek modeloversigten manuelt")
        }
        if (name !in installed && "$name:latest" !in installed) {
            throw ModelRigException("pull meldte succes, men $name findes ikke i modeloversigten — tjek riggen")
        }
    }

    /** Deletes an installed model. Irreversible on the rig — confirm with the user before calling this. */
    fun deleteModel(name: String) {
        val body = JSONObject().put("model", name).toString().toRequestBody(jsonType)
        val builder = Request.Builder().url("$base/api/v1/models/delete").delete(body)
        token?.let { builder.header("Authorization", "Bearer $it") }
        http.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) {
                throw ModelRigException("delete failed (${resp.code})")
            }
        }
    }

    /**
     * Ingests one text document into the RAG index (worker's POST /rag/ingest,
     * body {"documents":[{"text","source"}]}). Plain JSON — the worker takes
     * text content, not a file upload, so the caller reads the file's text
     * itself first (see AppUi.kt's file-picker flow). txt/md content only;
     * no PDF/DOCX extraction on either side yet.
     */
    fun ingestText(source: String, text: String, chunkSize: Int = 800, overlap: Int = 150): IngestResult {
        val doc = JSONObject().put("text", text).put("source", source)
        val payload = JSONObject()
            .put("documents", JSONArray().put(doc))
            .put("chunk_size", chunkSize)
            .put("overlap", overlap)
            .toString()
            .toRequestBody(jsonType)
        val builder = Request.Builder().url("$base/api/v1/rag/ingest").post(payload)
        token?.let { builder.header("Authorization", "Bearer $it") }
        http.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) {
                throwIfSaveRefused(resp)
                throw ModelRigException("ingest failed (${resp.code})")
            }
            val o = JSONObject(resp.body?.string().orEmpty())
            return IngestResult(o.optInt("documents"), o.optInt("chunks_added"), o.optInt("total"))
        }
    }

data class IngestResult(val documents: Int, val chunksAdded: Int, val total: Int)

    /**
     * Ingests a PDF into the RAG index by uploading its bytes (base64) to the
     * rig, which extracts text with PyMuPDF and runs the same chunk/embed/store
     * pipeline as ingestText. Returns chunks added. The worker returns 501 if
     * PyMuPDF isn't installed, 422 if the PDF has no extractable text (a scan).
     */
    /**
     * One chat turn in which the rig's model may propose a tool (Kaliv Tools).
     *
     * Returns either an answer, or a proposal that has executed NOTHING and is
     * waiting for a human. The confirmation_id is opaque: the app cannot change
     * the arguments between the card and the execution, because it never sends
     * them again. The worker parked them.
     *
     * 403 when the tool layer is off on the rig.
     *
     * Pass cloudBaseUrl/cloudKey to have a CLOUD model do the proposing. Reads
     * still run without asking; writes still stop at the confirmation card.
     * Risk decides, not origin (Anders, 2026-07-10).
     */
    /**
     * Payload'en for en vaerktoejstur, delt af [toolsChat] og
     * [toolsChatStream]. Udtrukket saa de to indgange ikke kan drive fra
     * hinanden -- samme grund som paa riggen, hvor begge endpoints kalder
     * _tools_chat_turn.
     */
    private fun toolsChatPayload(
        message: String,
        model: String?,
        conversationId: String?,
        cloudBaseUrl: String?,
        cloudKey: String?,
        history: List<Pair<String, String>>,
        rag: Boolean,
        ragSource: String?,
        allowRagCloud: Boolean,
        imageB64: String?,
        system: String?,
        conversationImageJobs: List<String>? = null,
    ): JSONObject {
        val payload = JSONObject().put("message", message)
        // Which pictures this conversation holds, oldest first (job ids only). With it the
        // rig's video_generate takes "det billede" to mean this conversation's newest
        // picture; without it, the owner's newest anywhere (#2459, review 6004386187).
        // The ids stay on the rig -- it never forwards them to a model. Null is "not
        // said"; an empty list says the conversation has none. Older rigs ignore the field.
        // Not on a cloud turn: that one carries the current message and nothing about the
        // conversation (#2275), and the rig then falls back as for an older client.
        if (cloudBaseUrl == null && cloudKey == null) {
            conversationImageJobs?.let { payload.put("conversation_image_jobs", JSONArray(it)) }
        }
        // Send the system prompt in its own field, not at the head of history.
        // The rig protects a leading system message when trimming, but an
        // explicit field cannot be crowded out by a long conversation at all.
        system?.takeIf { it.isNotBlank() }?.let { payload.put("system", it) }
        // Without history, turning Tools on made Kaliv amnesiac: "write down
        // what we just discussed" had nothing to write. The rig trims it again
        // on arrival; this is the polite bound, not the enforced one.
        // Cloud gets the current message only (Anders 2026-10-26, #2275). The
        // rig enforces it too; this keeps an honest client from sending what
        // the rig would drop anyway.
        val viaCloud = cloudBaseUrl != null || cloudKey != null
        if (history.isNotEmpty() && !viaCloud) {
            val arr = JSONArray()
            for ((role, content) in history) {
                arr.put(JSONObject().put("role", role).put("content", content))
            }
            payload.put("history", arr)
        }
        // Tools used to silently discard document context. Both can be on.
        if (rag) {
            payload.put("rag", true)
            ragSource?.let { payload.put("rag_source", it) }
            // D4 consent: only sent when the user has explicitly allowed RAG
            // document content to reach a cloud model this session. Default off
            // -> the rig refuses RAG+cloud and keeps document content local.
            if (allowRagCloud) payload.put("allow_rag_cloud", true)
        }
        // An attached image used to vanish the moment Tools was on.
        imageB64?.let { payload.put("image_base64", it) }
        if (model != null) payload.put("model", model)
        if (conversationId != null) payload.put("conversation_id", conversationId)
        // Routing a cloud model THROUGH the rig is the only way it can propose
        // a tool: the app's direct CloudClient never touches the worker, so the
        // gate isn't there to bypass. The key is sent per request and never
        // persisted on the rig -- same contract as voice.
        if (cloudBaseUrl != null && cloudKey != null) {
            payload.put("cloud_base_url", cloudBaseUrl)
            payload.put("cloud_key", cloudKey)
        }
        return payload
    }

    fun toolsChat(
        message: String,
        model: String? = null,
        conversationId: String? = null,
        cloudBaseUrl: String? = null,
        cloudKey: String? = null,
        history: List<Pair<String, String>> = emptyList(),
        rag: Boolean = false,
        ragSource: String? = null,
        allowRagCloud: Boolean = false,
        imageB64: String? = null,
        system: String? = null,
        conversationImageJobs: List<String>? = null,
    ): ToolTurn {
        val payload = toolsChatPayload(message, model, conversationId, cloudBaseUrl,
            cloudKey, history, rag, ragSource, allowRagCloud, imageB64, system, conversationImageJobs)
        val builder = Request.Builder().url("$base/api/v1/tools/chat")
            .post(payload.toString().toRequestBody(jsonType))
        token?.let { builder.header("Authorization", "Bearer $it") }
        // Long timeout: this is an LLM turn, possibly two.
        voiceHttp.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) {
                RigRefusal.fromErrorBody(resp.code, boundedErrorText(resp))?.let { refusal -> throw RigRefusedException(refusal) }
                throw ModelRigException("tools chat failed (${resp.code})")
            }
            return parseToolTurn(JSONObject(resp.body?.string().orEmpty()))
        }
    }

    /**
     * Samme tur som [toolsChat], men riggen fortaeller undervejs hvad den laver.
     *
     * En vaerktoejstur er lang -- modellen taenker, et vaerktoej koerer,
     * modellen taenker igen -- og med det gamle endpoint sker alt det bag en
     * lukket doer: een statisk tekst og ingen tegn paa liv foer svaret lander.
     *
     * [onPhase] kaldes paa netvaerkstraaden; kalderen laegger selv opdateringen
     * over paa UI-traaden.
     *
     * Fail-closed som de tre andre stroem-laesere her: en udtoemt stroem UDEN
     * en resultatlinje er en fejl, ikke en tom succes. Et droppet socket
     * afslutter body'en praecis som en faerdig tur.
     */
    fun toolsChatStream(
        message: String,
        model: String? = null,
        conversationId: String? = null,
        cloudBaseUrl: String? = null,
        cloudKey: String? = null,
        history: List<Pair<String, String>> = emptyList(),
        rag: Boolean = false,
        ragSource: String? = null,
        allowRagCloud: Boolean = false,
        imageB64: String? = null,
        system: String? = null,
        registerCall: ((okhttp3.Call) -> Unit)? = null,
        onPhase: (String) -> Unit = {},
        conversationImageJobs: List<String>? = null,
        // U1-S3f: the rig records this tool turn (#2628, design doc section 14). Null:
        // unrecorded, exactly as before.
        record: RecordedTurn? = null,
    ): ToolTurn {
        val payload = toolsChatPayload(message, model, conversationId, cloudBaseUrl,
            cloudKey, history, rag, ragSource, allowRagCloud, imageB64, system, conversationImageJobs)
        val builder = Request.Builder().url("$base/api/v1/tools/chat/stream")
            .post(payload.toString().toRequestBody(jsonType))
        token?.let { builder.header("Authorization", "Bearer $it") }
        // The headers only name the turn; the body is the same either way (as chatStream).
        record?.let {
            builder.header(ConversationClient.CONVERSATION_HEADER, it.conversationId)
            builder.header(ConversationClient.MESSAGE_HEADER, it.clientMessageId)
        }
        val call = voiceHttp.newCall(builder.build())
        registerCall?.invoke(call)
        // An error line is the worker's own failure: the rig records nothing for it (section
        // 14), so it keeps its own text and is not reported as an unknown fate.
        var failedOnRig = false
        try {
        call.execute().use { resp ->
            if (!resp.isSuccessful) {
                val errorBody = boundedErrorText(resp)
                RigRefusal.fromErrorBody(resp.code, errorBody)?.let { refusal -> throw RigRefusedException(refusal) }
                if (record != null) {
                    // As the recorded chat and document turns: only the authority's own 410 is a
                    // deletion; every other answer to a recorded turn is typed and fails closed.
                    if (resp.code == 410 && ConversationClient.isAuthorityGone(resp, errorBody)) throw ConversationGoneException()
                    throw ConversationTurnRefusedException.fromResponse(resp.code, errorBody)
                }
                throw ModelRigException("tools chat failed (${resp.code})")
            }
            // As the document turn (U1-S3d, P2.1): a rig that records the turn says so before it
            // runs it. A rig without that answers the tool turn unrecorded; its answer is not
            // shown, so the phone and the rig cannot part ways over it.
            if (record != null && resp.header(ConversationTurnRefusedException.USER_SEQ_HEADER)?.toLongOrNull()?.let { it > 0 } != true) {
                throw ConversationTurnRefusedException(ConversationTurnRefusedException.NOT_RECORDED)
            }
            val source = resp.body?.source() ?: throw ModelRigException("tom stream")
            var turn: ToolTurn? = null
            while (!source.exhausted()) {
                val line = source.readUtf8Line() ?: break
                if (line.isBlank()) continue
                val o = runCatching { JSONObject(line) }.getOrNull() ?: continue
                val err = o.optString("error")
                if (err.isNotEmpty()) {
                    // The rig's refusal travels as a line once the stream has begun (#2585).
                    RigRefusal.fromStreamError(o)?.let { refusal -> throw RigRefusedException(refusal) }
                    failedOnRig = true
                    throw ModelRigException(ClientErrorText.remote("tools chat"))
                }
                o.optJSONObject("result")?.let { turn = parseToolTurn(it); return@let }
                val phase = o.optString("phase")
                if (phase.isNotEmpty()) onPhase(phase)
            }
            return turn ?: throw ModelRigException(
                "værktøjsturen blev afbrudt undervejs — forbindelsen lukkede før riggen var færdig; prøv igen",
            )
        }
        } catch (e: Exception) {
            // As the other recorded turns (P2.4): a recorded tool turn that ends without its
            // result, for a reason that is not the rig's typed decision or Stop, has an unknown
            // fate there (it may still run, or be recorded already). Phase lines are no answer.
            if (record != null && !call.isCanceled() && !failedOnRig &&
                e !is RigRefusedException && e !is ConversationTurnRefusedException &&
                e !is ConversationGoneException && e !is java.util.concurrent.CancellationException
            ) {
                throw ConversationTurnRefusedException(ConversationTurnRefusedException.UNCERTAIN)
            }
            throw e
        }
    }

    /**
     * Approve or deny a pending write. The rig executes exactly the arguments
     * it showed on the card, then phrases the answer.
     *
     * 410 if it expired (nothing ran); 409 if it is no longer active on the
     * rig (already used, unknown, policy changed) -- the outcome of an earlier
     * attempt is then unknown. The status rides on the exception so the UI
     * classifies by code, never by message text (ToolConfirmationPolicy).
     */
    fun toolsConfirm(confirmationId: String, approve: Boolean, record: RecordedTurn? = null): ToolTurn {
        val payload = JSONObject()
            .put("confirmation_id", confirmationId)
            .put("decision", if (approve) "approve" else "deny")
        val builder = Request.Builder().url("$base/api/v1/tools/confirm")
            .post(payload.toString().toRequestBody(jsonType))
        token?.let { builder.header("Authorization", "Bearer $it") }
        // U1-S3f: a card from a recorded turn is confirmed with that turn's headers (#2628
        // section 14); the rig refuses it without them, before the worker.
        record?.let {
            builder.header(ConversationClient.CONVERSATION_HEADER, it.conversationId)
            builder.header(ConversationClient.MESSAGE_HEADER, it.clientMessageId)
        }
        voiceHttp.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) {
                if (record != null) {
                    val errorBody = boundedErrorText(resp)
                    if (resp.code == 410 && ConversationClient.isAuthorityGone(resp, errorBody)) throw ConversationGoneException()
                    // The rig's own refusals before the worker (nothing was sent) are typed; the
                    // worker's answers (410 expired, 409 no longer active) keep their status.
                    ConversationTurnRefusedException.ofConfirm(resp.code, errorBody)?.let { throw it }
                }
                throw ModelRigException("confirm failed (${resp.code})", status = resp.code)
            }
            val body = resp.body?.string().orEmpty()
            return parseToolTurn(JSONObject(body))
        }
    }

    /** Whether the rig has the tool layer switched on, and which tools exist. */
    fun toolsEnabled(): Boolean = toolsList().enabled

    /** The registry as the rig reports it: the kill switch, and each tool. */
    fun toolsList(): ToolRegistry {
        val builder = Request.Builder().url("$base/api/v1/tools").get()
        token?.let { builder.header("Authorization", "Bearer $it") }
        http.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("tools list failed (${resp.code})")
            val body = resp.body?.string().orEmpty()
            return parseRegistry(JSONObject(body))
        }
    }

    /**
     * The kill switch, reachable from the phone.
     *
     * Omit [tool] to switch the whole layer off. Until now this only existed as
     * an env var on the rig, so stopping a misbehaving tool meant killing the
     * worker and restarting it -- the wrong way round for an emergency brake.
     *
     * Turning a tool OFF also un-advertises it: the model is no longer told it
     * exists, so it cannot suggest re-enabling it.
     */
    fun setToolsEnabled(enabled: Boolean, tool: String? = null): ToolRegistry {
        val payload = JSONObject().put("enabled", enabled)
        if (tool != null) payload.put("tool", tool)
        val builder = Request.Builder().url("$base/api/v1/tools/enabled")
            .post(payload.toString().toRequestBody(jsonType))
        token?.let { builder.header("Authorization", "Bearer $it") }
        http.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("tools toggle failed (${resp.code})")
            val body = resp.body?.string().orEmpty()
            return parseRegistry(JSONObject(body))
        }
    }

    private fun parseRegistry(o: JSONObject): ToolRegistry {
        val arr = o.optJSONArray("tools")
        val tools = (0 until (arr?.length() ?: 0)).map { i ->
            val t = arr!!.getJSONObject(i)
            ToolInfo(
                name = t.optString("name"),
                risk = t.optString("risk"),
                description = t.optString("description"),
                enabled = t.optBoolean("enabled"),
            )
        }
        return ToolRegistry(
            enabled = o.optBoolean("enabled", false),
            toolsDir = o.optString("tools_dir").takeIf { it.isNotEmpty() },
            tools = tools,
        )
    }

    /**
     * The append-only audit log: every tool proposal, approval, denial and
     * failure the rig has recorded. An audit log nobody can read is only half a
     * safeguard -- you would only find misuse by opening the SQLite file on the
     * rig by hand. Read-only; the app cannot alter or clear it (there is no
     * delete path on the rig either).
     */
    fun toolsAudit(limit: Int = 50): List<AuditEntry> {
        val builder = Request.Builder().url("$base/api/v1/tools/audit?limit=$limit").get()
        token?.let { builder.header("Authorization", "Bearer $it") }
        http.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) throw ModelRigException("audit failed (${resp.code})")
            val body = resp.body?.string().orEmpty()
            val arr = JSONObject(body).optJSONArray("entries") ?: return emptyList()
            return (0 until arr.length()).map { i ->
                val o = arr.getJSONObject(i)
                AuditEntry(
                    ts = o.optString("ts"),
                    tool = o.optString("tool"),
                    risk = o.optString("risk"),
                    outcome = o.optString("outcome"),
                    origin = o.optString("origin", "local"),
                    summary = o.optString("result_summary"),
                )
            }
        }
    }

    private fun parseToolTurn(o: JSONObject): ToolTurn = ToolTurn(
        status = o.optString("status"),
        answer = o.optString("answer", ""),
        tool = o.optString("tool").takeIf { it.isNotEmpty() && it != "null" },
        confirmationId = o.optString("confirmation_id").takeIf { it.isNotEmpty() },
        summary = o.optString("summary").takeIf { it.isNotEmpty() },
        expiresInSeconds = o.optInt("expires_in_seconds", 0),
        sources = o.optJSONArray("sources")?.let { a ->
            (0 until a.length()).map { a.getString(it) }
        } ?: emptyList(),
        context = o.optJSONArray("context")?.let { a ->
            (0 until a.length()).mapNotNull { i ->
                val c = a.optJSONObject(i) ?: return@mapNotNull null
                val src = c.optString("source")
                if (src.isEmpty()) return@mapNotNull null
                UsedChunk(
                    source = src,
                    chunkIndex = if (c.isNull("chunk_index")) null else c.optInt("chunk_index"),
                    score = c.optDouble("score", 0.0),
                    excerpt = c.optString("excerpt"),
                )
            }
        } ?: emptyList(),
        answeredBy = AnsweredBy.ofTools(o.optJSONObject("person"), o.optString("origin")),
        mediaJobs = parseMediaJobs(o.optJSONArray("media_jobs")),
        mediaRefusals = parseMediaRefusals(o.optJSONArray("media_refusals")),
        clientActions = ClientActionContract.parse(o.optJSONArray("client_actions")),
        refusal = RigRefusal.fromTurn(o),
        origin = o.optString("origin").takeIf { it == "local" || it == "cloud" },
        // Any value counts: a code this app does not know is still not the model's answer.
        fixedAnswer = !o.isNull("answer_fallback") || !o.isNull("answer_source"),
    )

    /**
     * The media tool calls this turn that queued nothing (`media_refusals`, additive;
     * absent on older rigs -> empty). Only a known tool with a well-formed code counts;
     * the code is the rig's, shown as given and never interpreted beyond
     * [dk.ternedal.modelrig.ui.chat.MediaRefusalNotice].
     */
    private fun parseMediaRefusals(a: JSONArray?): List<MediaRefusal> {
        if (a == null) return emptyList()
        return (0 until minOf(a.length(), MediaRefusal.MAX)).mapNotNull { i ->
            val item = a.optJSONObject(i) ?: return@mapNotNull null
            val kind = MediaRefusal.kindOf(item.optString("tool")) ?: return@mapNotNull null
            val code = item.optString("code")
            if (!MediaRefusal.isCode(code)) return@mapNotNull null
            MediaRefusal(kind, code)
        }
    }

    /**
     * #2419: the image jobs the turn queued (`media_jobs`, additive on newer rigs;
     * absent on older ones -> empty). Only a well-formed reference counts: a 32-hex
     * job id whose `status_url` is exactly the job route for that id. Anything
     * else is dropped, never guessed at -- the bubble polls what the rig named.
     */
    private fun parseMediaJobs(a: JSONArray?): List<MediaJobRef> {
        if (a == null) return emptyList()
        return (0 until a.length()).mapNotNull { i ->
            val ref = a.optJSONObject(i) ?: return@mapNotNull null
            val id = ref.optString("job_id")
            if (!MediaJobContract.isJobId(id)) return@mapNotNull null
            if (ref.optString("status_url") != MediaJobContract.jobPath(id)) return@mapNotNull null
            // `kind` is additive (video_generate); a rig without it means an image job.
            val kind = MediaJobRef.Kind.parse(ref.optString("kind")) ?: return@mapNotNull null
            MediaJobRef(id, kind)
        }.distinctBy { it.jobId }
    }

    fun ingestPdf(source: String, pdfBytes: ByteArray, chunkSize: Int = 800, overlap: Int = 150): IngestResult {
        val b64 = android.util.Base64.encodeToString(pdfBytes, android.util.Base64.NO_WRAP)
        val payload = JSONObject()
            .put("pdf_base64", b64)
            .put("source", source)
            .put("chunk_size", chunkSize)
            .put("overlap", overlap)
            .toString()
            .toRequestBody(jsonType)
        val builder = Request.Builder().url("$base/api/v1/rag/ingest/pdf").post(payload)
        token?.let { builder.header("Authorization", "Bearer $it") }
        // Long timeout: a large PDF means many embedding calls to Ollama.
        voiceHttp.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) {
                throwIfSaveRefused(resp)
                throw ModelRigException("PDF ingest failed (${resp.code})")
            }
            val o = JSONObject(resp.body?.string().orEmpty())
            // PDF response has no "documents" field; report 1 doc for the UI.
            return IngestResult(1, o.optInt("chunks_added"), o.optInt("total"))
        }
    }

    /** Ingest a photo (a document page, a whiteboard, a receipt) into the RAG
     *  index: a vision model on the worker transcribes it, then the text goes
     *  through the same chunk/embed/store pipeline. Requires KALIV_VISION_MODEL
     *  on the worker -- a 501 comes back as a clear message if it's unset. */
    fun ingestImage(source: String, imageBytes: ByteArray, chunkSize: Int = 800, overlap: Int = 150): IngestResult {
        val b64 = android.util.Base64.encodeToString(imageBytes, android.util.Base64.NO_WRAP)
        val payload = JSONObject()
            .put("image_base64", b64)
            .put("source", source)
            .put("chunk_size", chunkSize)
            .put("overlap", overlap)
            .toString()
            .toRequestBody(jsonType)
        val builder = Request.Builder().url("$base/api/v1/rag/ingest/image").post(payload)
        token?.let { builder.header("Authorization", "Bearer $it") }
        // Long timeout: a vision-model extraction plus embeddings is a slow turn.
        voiceHttp.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) {
                throwIfSaveRefused(resp)
                throw ModelRigException("Foto-ingest fejlede (${resp.code})")
            }
            val o = JSONObject(resp.body?.string().orEmpty())
            return IngestResult(1, o.optInt("chunks_added"), o.optInt("total"))
        }
    }

    /**
     * Ingests a .docx into the RAG index by uploading its bytes (base64) to the
     * rig, which extracts text with python-docx (paragraphs + tables) and runs
     * the same pipeline as ingestText. Mirrors ingestPdf. 501 if python-docx
     * isn't installed, 400 for a legacy .doc, 422 if there's no text.
     */
    fun ingestDocx(source: String, docxBytes: ByteArray, chunkSize: Int = 800, overlap: Int = 150): IngestResult {
        val b64 = android.util.Base64.encodeToString(docxBytes, android.util.Base64.NO_WRAP)
        val payload = JSONObject()
            .put("docx_base64", b64)
            .put("source", source)
            .put("chunk_size", chunkSize)
            .put("overlap", overlap)
            .toString()
            .toRequestBody(jsonType)
        val builder = Request.Builder().url("$base/api/v1/rag/ingest/docx").post(payload)
        token?.let { builder.header("Authorization", "Bearer $it") }
        // Long timeout: a large document means many embedding calls to Ollama.
        voiceHttp.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) {
                throwIfSaveRefused(resp)
                throw ModelRigException("DOCX ingest failed (${resp.code})")
            }
            val o = JSONObject(resp.body?.string().orEmpty())
            return IngestResult(1, o.optInt("chunks_added"), o.optInt("total"))
        }
    }

    /**
     * Ingests a .pptx into the RAG index. The rig extracts shape text, table
     * cells and speaker notes with python-pptx. Mirrors ingestDocx. 501 if
     * python-pptx isn't installed, 400 for a legacy .ppt, 422 for an
     * image-only deck.
     */
    fun ingestPptx(source: String, pptxBytes: ByteArray, chunkSize: Int = 800, overlap: Int = 150): IngestResult {
        val b64 = android.util.Base64.encodeToString(pptxBytes, android.util.Base64.NO_WRAP)
        val payload = JSONObject()
            .put("pptx_base64", b64)
            .put("source", source)
            .put("chunk_size", chunkSize)
            .put("overlap", overlap)
            .toString()
            .toRequestBody(jsonType)
        val builder = Request.Builder().url("$base/api/v1/rag/ingest/pptx").post(payload)
        token?.let { builder.header("Authorization", "Bearer $it") }
        // Long timeout: a large deck means many embedding calls to Ollama.
        voiceHttp.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) {
                throwIfSaveRefused(resp)
                throw ModelRigException("PPTX ingest failed (${resp.code})")
            }
            val o = JSONObject(resp.body?.string().orEmpty())
            return IngestResult(1, o.optInt("chunks_added"), o.optInt("total"))
        }
    }

    /**
     * Ingests a saved web page (.html) into the RAG index. Extraction uses the
     * Python standard library on the rig, so this never returns 501 -- unlike
     * PDF/DOCX/PPTX there is nothing to install. Sends raw bytes rather than a
     * decoded string: the page may be cp1252, and the rig sniffs the encoding.
     */
    fun ingestHtml(source: String, htmlBytes: ByteArray, chunkSize: Int = 800, overlap: Int = 150): IngestResult {
        val b64 = android.util.Base64.encodeToString(htmlBytes, android.util.Base64.NO_WRAP)
        val payload = JSONObject()
            .put("html_base64", b64)
            .put("source", source)
            .put("chunk_size", chunkSize)
            .put("overlap", overlap)
            .toString()
            .toRequestBody(jsonType)
        val builder = Request.Builder().url("$base/api/v1/rag/ingest/html").post(payload)
        token?.let { builder.header("Authorization", "Bearer $it") }
        voiceHttp.newCall(builder.build()).execute().use { resp ->
            if (!resp.isSuccessful) {
                throwIfSaveRefused(resp)
                throw ModelRigException("HTML ingest failed (${resp.code})")
            }
            val o = JSONObject(resp.body?.string().orEmpty())
            return IngestResult(1, o.optInt("chunks_added"), o.optInt("total"))
        }
    }
}

/**
 * One turn of a tool conversation. Top-level: it crosses the net/ui boundary.
 *
 * status is "answered" (a read tool ran, or no tool was used),
 * "confirmation_required" (a write is waiting for a human, nothing executed),
 * "executed" (approved and done) or "denied".
 *
 * Deliberately carries no arguments field. The app must not be able to send
 * back a modified version of what the user approved -- the worker parked the
 * arguments alongside the confirmation_id, and executes those.
 */
/**
 * One row of the tool audit log. outcome is one of: executed, denied, expired,
 * blocked, error. origin is "local" or "cloud" -- who proposed the action.
 */
/** One tool as the rig's registry describes it. risk is "read" or "write". */
data class ToolInfo(
    val name: String,
    val risk: String,
    val description: String,
    val enabled: Boolean,
)

/** The rig's tool registry: the kill switch, where writes may land, the tools. */
data class ToolRegistry(
    val enabled: Boolean,
    val toolsDir: String?,
    val tools: List<ToolInfo>,
)

data class AuditEntry(
    val ts: String,
    val tool: String,
    val risk: String,
    val outcome: String,
    val origin: String,
    val summary: String,
)

data class ToolTurn(
    val status: String,
    val answer: String,
    val tool: String?,
    val confirmationId: String?,
    val summary: String?,
    val expiresInSeconds: Int,
    /** RAG sources that grounded this turn, if document context was used. */
    val sources: List<String> = emptyList(),
    /**
     * De udsnit der FAKTISK lå i konteksten. Tom på ældre rigge, som kun
     * sender navnene — så viser fladen chips som hidtil frem for at gætte.
     */
    val context: List<UsedChunk> = emptyList(),
    /**
     * Hvem der svarede (#752), i fladens ord (AnsweredBy), fra riggens
     * Person Profile-registry. Null når ingen person er valgt -- så taler
     * Kaliv med appens sædvanlige persona, og fladen viser ingenting.
     */
    val answeredBy: String? = null,
    /**
     * #2419: ids of image jobs this turn queued through `image_generate`. The
     * app draws one bubble per id and polls `GET /api/v1/media/jobs/{id}`.
     * Empty on older rigs and on turns without an image.
     */
    val mediaJobs: List<MediaJobRef> = emptyList(),
    /**
     * Media tool calls this turn that the rig refused (nothing was queued), with the
     * rig's code. Rig 20/11: a refused picture reached the user only as the model's
     * paraphrase ("der er tekniske problemer"); this is the reason itself. Empty on
     * older rigs and when nothing was refused.
     */
    val mediaRefusals: List<MediaRefusal> = emptyList(),
    /**
     * #2166 (option A): what the human approved for THIS device to do -- today a countdown
     * timer the phone's own alarm rings. Arrives on the confirm answer; empty on older rigs.
     */
    val clientActions: List<TimerAction> = emptyList(),
    /**
     * #2579/#2585: the rig refused a LATER model call of this answered turn (work was
     * already queued, so the turn stands). A code the app knows, never the rig's text;
     * null on older rigs and on every ordinary turn.
     */
    val refusal: RigRefusal? = null,
    /** Where the turn's model ran: "local" or "cloud" as the rig says; null on older rigs. */
    val origin: String? = null,
    /** The answer is the rig's own fixed text (`answer_fallback` or `answer_source`), not the model's words. */
    val fixedAnswer: Boolean = false,
)

/** One refused media tool call: what was asked for and the rig's code for why not. */
data class MediaRefusal(val kind: MediaJobRef.Kind, val code: String) {
    companion object {
        const val MAX = 8
        private val CODE = Regex("[a-z0-9_]{1,64}")

        fun isCode(raw: String): Boolean = CODE.matches(raw)

        /** The two media tools; anything else is not a media refusal. */
        fun kindOf(tool: String): MediaJobRef.Kind? = when (tool) {
            "image_generate" -> MediaJobRef.Kind.IMAGE
            "video_generate" -> MediaJobRef.Kind.VIDEO
            else -> null
        }
    }
}

/**
 * #2419: one media job the rig queued for a turn. [kind] decides the bubble:
 * a picture or a player. Unknown kinds are dropped at parse time, never guessed.
 */
data class MediaJobRef(val jobId: String, val kind: Kind) {
    enum class Kind(val wire: String) {
        IMAGE("image"), VIDEO("video");

        companion object {
            /** Absent/blank = image (rigs before video_generate); anything else unknown = null. */
            fun parse(raw: String?): Kind? = when (raw?.trim().orEmpty()) {
                "", "image" -> IMAGE
                "video" -> VIDEO
                else -> null
            }
        }
    }
}

/**
 * Ét hentet udsnit: hvor det kom fra, hvor godt det matchede, og hvad der
 * stod. Bevidst UDEN nogen kobling til en bestemt sætning i svaret — den
 * kobling findes ikke i riggen, og et gæt ville se ud som et bevis.
 */
data class UsedChunk(
    val source: String,
    val chunkIndex: Int?,
    val score: Double,
    val excerpt: String,
)


/**
 * Playback reports for the rig's body (Unity renderer roadmap, slice B sync):
 * the mouth on the rig follows the sentence the phone is actually playing.
 * Fire-and-forget; a rig without an active body answers 404 and the client
 * stops reporting for the rest of the session rather than paying two calls
 * per sentence for nothing.
 */
class BodyPlaybackReporter(private val base: String, private val token: String) {
    @Volatile private var enabled = true
    private val http = OkHttpClient.Builder()
        .connectTimeout(2, TimeUnit.SECONDS)
        .readTimeout(3, TimeUnit.SECONDS)
        .build()

    fun report(utteranceId: String?, event: String) {
        if (!enabled || utteranceId.isNullOrBlank()) return
        val req = Request.Builder()
            .url("$base/api/v1/body/speech/${seg(utteranceId)}/$event")
            .post(ByteArray(0).toRequestBody(null))
            .header("Authorization", "Bearer $token")
            .build()
        runCatching {
            http.newCall(req).execute().use { r ->
                if (r.code == 404) enabled = false
            }
        }
    }

    private fun seg(s: String): String = java.net.URLEncoder.encode(s, "UTF-8")
}

/** What a refusal on a stream refused: the message, or the rest of an answer already begun. */
private fun afterContent(sawContent: Boolean): RefusedAct =
    if (sawContent) RefusedAct.MESSAGE_AFTER_CONTENT else RefusedAct.MESSAGE
