using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEngine;
using UnityEngine.Networking;

namespace Kaliv.VR
{
    /// <summary>
    /// ModelRig backend client for Kaliv VR. Speaks the exact public contracts the Android
    /// and Desktop clients use — same endpoints, same payloads, same stream rules — so a
    /// turn means the same thing on every surface.
    ///
    /// Every streaming endpoint goes through one transport (<see cref="NdjsonPost"/>) and
    /// every line's meaning comes from KalivStreamContract / KalivToolStream. The transport
    /// splits bytes into lines; it never decides what a line means.
    /// </summary>
    public sealed class ModelRigVrClient : MonoBehaviour
    {
        [Serializable] public sealed class PairingResponse
        {
            public string token;
            public string device_id;
        }

        // ---- pairing & models ---------------------------------------------------------------

        public IEnumerator ClaimPairing(string baseUrl, string code,
                                        Action<PairingResponse> ok, Action<string> fail)
        {
            string body = KalivJson.Serialize(new Dictionary<string, object>
            {
                ["device_name"] = "kaliv-vr",
                ["code"] = (code ?? "").Trim(),
            });
            yield return JsonRequest("POST", Normalize(baseUrl) + "/api/v1/pair/claim", body, null,
                text =>
                {
                    var o = KalivJson.TryParseObject(text);
                    string token = KalivJson.Str(o, "token");
                    if (string.IsNullOrWhiteSpace(token))
                    {
                        fail?.Invoke("Parringen svarede uden et device-token.");
                        return;
                    }
                    ok?.Invoke(new PairingResponse { token = token, device_id = KalivJson.Str(o, "device_id") });
                },
                (status, msg) => fail?.Invoke(msg));
        }

        public IEnumerator ListModels(string baseUrl, string token, Action<List<string>> ok, Action<string> fail)
        {
            yield return JsonRequest("GET", Normalize(baseUrl) + "/api/v1/models", null, token,
                text =>
                {
                    var o = KalivJson.TryParseObject(text);
                    var rows = KalivJson.Arr(o, "models") ?? KalivJson.Arr(o, "data") ?? new List<object>();
                    var names = new List<string>();
                    foreach (var r in rows)
                    {
                        var row = r as Dictionary<string, object>;
                        string name = KalivJson.Str(row, "name");
                        if (string.IsNullOrWhiteSpace(name)) name = KalivJson.Str(row, "model");
                        if (!string.IsNullOrWhiteSpace(name) && !names.Contains(name)) names.Add(name);
                    }
                    ok?.Invoke(names);
                },
                (status, msg) => fail?.Invoke(msg));
        }

        // ---- chat ---------------------------------------------------------------------------

        /// <summary>
        /// Streaming plain chat: POST /api/v1/chat with stream=true. Deltas arrive word by word.
        /// </summary>
        public IEnumerator ChatStream(string baseUrl, string token, string model,
                                      List<(string role, string content)> history,
                                      Action<string> onDelta, Action<string> onPhase,
                                      Action onDone, Action onStopped, Action<string> fail,
                                      Action<Action> registerCancel = null)
        {
            var messages = new List<object>();
            foreach (var (role, content) in history)
                messages.Add(new Dictionary<string, object> { ["role"] = role, ["content"] = content });
            string body = KalivJson.Serialize(new Dictionary<string, object>
            {
                ["model"] = model,
                ["messages"] = messages,
                ["stream"] = true,
            });

            yield return ContractStream(Normalize(baseUrl) + "/api/v1/chat", token, body, "chat",
                null, onDelta, onPhase, onDone, onStopped, fail, registerCancel);
        }

        /// <summary>
        /// Document-grounded chat: POST /api/v1/rag/chat. The sources header arrives before
        /// any content and is recognised by shape. Like Android, the request carries only the
        /// query — the rig's RAG path is single-turn by design.
        /// </summary>
        public IEnumerator RagChatStream(string baseUrl, string token, string query, string model,
                                         string sourceFilter,
                                         Action<IReadOnlyList<string>> onSources,
                                         Action<string> onDelta, Action<string> onPhase,
                                         Action onDone, Action onStopped, Action<string> fail,
                                         Action<Action> registerCancel = null)
        {
            var payload = new Dictionary<string, object> { ["query"] = query, ["top_k"] = 4L };
            if (!string.IsNullOrWhiteSpace(model)) payload["model"] = model;
            if (!string.IsNullOrWhiteSpace(sourceFilter)) payload["source"] = sourceFilter;

            yield return ContractStream(Normalize(baseUrl) + "/api/v1/rag/chat", token,
                KalivJson.Serialize(payload), "rag chat",
                onSources, onDelta, onPhase, onDone, onStopped, fail, registerCancel);
        }

        /// <summary>
        /// One shared reader for /chat and /rag/chat: the contract's events, the terminal
        /// rule, and the stop-versus-failure distinction, in one place.
        /// </summary>
        private IEnumerator ContractStream(string url, string token, string body, string label,
                                           Action<IReadOnlyList<string>> onSources,
                                           Action<string> onDelta, Action<string> onPhase,
                                           Action onDone, Action onStopped, Action<string> fail,
                                           Action<Action> registerCancel)
        {
            bool sawTerminal = false, sawContent = false;
            string inBandFailure = null;

            void OnLine(string line)
            {
                if (inBandFailure != null) return;
                var ev = KalivStreamContract.Parse(line);
                switch (ev.Kind)
                {
                    case KalivStreamEventKind.Sources: onSources?.Invoke(ev.Names); break;
                    case KalivStreamEventKind.Phase: onPhase?.Invoke(ev.Info); break;
                    case KalivStreamEventKind.Delta:
                        sawContent = true;
                        onDelta?.Invoke(ev.Text);
                        break;
                    case KalivStreamEventKind.Done:
                        if (ev.Text.Length > 0) { sawContent = true; onDelta?.Invoke(ev.Text); }
                        sawTerminal = true;
                        break;
                    case KalivStreamEventKind.Failure:
                        inBandFailure = ev.Info;
                        sawTerminal = true;
                        break;
                }
            }

            yield return NdjsonPost(url, token, body, OnLine,
                onStopped: onStopped,
                onHttpFail: (status, msg) => fail?.Invoke(msg),
                onComplete: () =>
                {
                    if (inBandFailure != null) { fail?.Invoke(label + ": " + inBandFailure); return; }
                    string terminal = KalivStreamContract.TerminalFailure(sawTerminal, sawContent);
                    if (terminal != null) { fail?.Invoke(terminal); return; }
                    onDone?.Invoke();
                },
                registerCancel: registerCancel);
        }

        // ---- tools --------------------------------------------------------------------------

        /// <summary>
        /// A turn in which the model may propose a tool: POST /api/v1/tools/chat/stream.
        /// The stream carries phases and ONE `result` line. The result is either an answer or
        /// a proposal that has executed nothing and waits for a human.
        ///
        /// History goes in its own field and the current message separately — Android found
        /// that without history, turning Tools on made Kaliv amnesiac ("write down what we
        /// just discussed" had nothing to write).
        /// </summary>
        public IEnumerator ToolsChatStream(string baseUrl, string token, string message, string model,
                                           string conversationId,
                                           List<(string role, string content)> history, bool rag,
                                           string ragSource,
                                           Action<string> onPhase, Action<KalivToolTurn> onResult,
                                           Action onStopped, Action<string> fail,
                                           Action<Action> registerCancel = null)
        {
            var payload = new Dictionary<string, object> { ["message"] = message };
            if (history != null && history.Count > 0)
            {
                var arr = new List<object>();
                foreach (var (role, content) in history)
                    arr.Add(new Dictionary<string, object> { ["role"] = role, ["content"] = content });
                payload["history"] = arr;
            }
            if (rag)
            {
                // Tools used to silently discard document context on Android. Both can be on.
                payload["rag"] = true;
                if (!string.IsNullOrWhiteSpace(ragSource)) payload["rag_source"] = ragSource;
            }
            if (!string.IsNullOrWhiteSpace(model)) payload["model"] = model;
            if (!string.IsNullOrWhiteSpace(conversationId)) payload["conversation_id"] = conversationId;

            KalivToolTurn turn = null;
            string failure = null;

            void OnLine(string line)
            {
                if (turn != null || failure != null) return;
                switch (KalivToolStream.Parse(line, out string info, out KalivToolTurn result))
                {
                    case KalivToolStream.LineKind.Phase: onPhase?.Invoke(info); break;
                    case KalivToolStream.LineKind.Result: turn = result; break;
                    case KalivToolStream.LineKind.Failure: failure = info; break;
                }
            }

            yield return NdjsonPost(Normalize(baseUrl) + "/api/v1/tools/chat/stream", token,
                KalivJson.Serialize(payload), OnLine,
                onStopped: onStopped,
                onHttpFail: (status, msg) => fail?.Invoke(status == 403
                    ? "Værktøjslaget er slået fra på riggen."
                    : msg),
                onComplete: () =>
                {
                    if (failure != null) { fail?.Invoke("værktøj: " + failure); return; }
                    if (turn == null) { fail?.Invoke(KalivToolStream.Truncated); return; }
                    onResult?.Invoke(turn);
                },
                registerCancel: registerCancel);
        }

        /// <summary>
        /// Approve or deny a parked proposal. The rig executes exactly the arguments it showed
        /// on the card. 409 = already used, 410 = expired; both are refusals, and a timeout is
        /// never an acceptance.
        /// </summary>
        public IEnumerator ToolsConfirm(string baseUrl, string token, string confirmationId, bool approve,
                                        Action<KalivToolTurn> ok, Action<KalivConfirmOutcome, string> fail)
        {
            string body = KalivJson.Serialize(new Dictionary<string, object>
            {
                ["confirmation_id"] = confirmationId,
                ["decision"] = approve ? "approve" : "deny",
            });
            // An approved write can run the model again afterwards; give it room. No automatic
            // retry anywhere: the outcome of a lost answer is unknown (ChatGPT P2.8).
            yield return JsonRequest("POST", Normalize(baseUrl) + "/api/v1/tools/confirm", body, token,
                text =>
                {
                    // A 2xx only counts if it is a real answer to this decision; {} or a reply
                    // that contradicts it is an unknown outcome (ChatGPT P2.8, 6145692819).
                    var o = KalivJson.TryParseObject(text);
                    var turn = o == null ? null : KalivToolTurn.Parse(o);
                    if (!KalivConfirmResult.IsValidReply(turn, approve))
                    {
                        long s = KalivConfirmResult.UnreadableReply;
                        fail?.Invoke(KalivConfirmResult.Classify(s), KalivConfirmResult.Message(s, approve, null));
                        return;
                    }
                    ok?.Invoke(turn);
                },
                (status, msg) => fail?.Invoke(KalivConfirmResult.Classify(status),
                                              KalivConfirmResult.Message(status, approve, msg)),
                timeoutSeconds: 300);
        }

        // ---- rig settings: document sources and the tool registry ------------------------

        public IEnumerator RagSources(string baseUrl, string token, Action<List<KalivRagSource>> ok, Action<string> fail)
        {
            yield return JsonRequest("GET", Normalize(baseUrl) + "/api/v1/rag/sources", null, token,
                text => ok?.Invoke(KalivRigInfo.ParseRagSources(text)),
                (status, msg) => fail?.Invoke(msg));
        }

        /// <summary>
        /// Switch retrieval from one source on or off. Deletes nothing. Returns the RIG's state
        /// afterwards — the client never assumes its own write succeeded.
        /// </summary>
        public IEnumerator SetRagSourceEnabled(string baseUrl, string token, string source, bool enabled,
                                               Action<bool> ok, Action<string> fail)
        {
            string body = KalivJson.Serialize(new Dictionary<string, object> { ["source"] = source, ["enabled"] = enabled });
            yield return JsonRequest("POST", Normalize(baseUrl) + "/api/v1/rag/source/enabled", body, token,
                text =>
                {
                    // Read-after-write: only the rig's own answer counts. A 2xx without a valid
                    // boolean for THIS source is not a confirmation (ChatGPT P2 on #2403); the
                    // caller then reloads the authoritative list instead of showing a guess.
                    if (TryParseEnabledAck(text, source, out bool state)) ok?.Invoke(state);
                    else fail?.Invoke("Riggen bekræftede ikke ændringen. Listen hentes igen.");
                },
                (status, msg) => fail?.Invoke(msg));
        }

        /// <summary>
        /// Parse the rig's reply to POST /rag/source/enabled ({"source","enabled"}). True only
        /// when "source" is a string exactly equal to the requested source (missing, null, empty
        /// or another name is no confirmation) and "enabled" is a JSON boolean. The returned
        /// state is the rig's, even if it is the opposite of what was requested.
        /// </summary>
        public static bool TryParseEnabledAck(string text, string source, out bool enabled)
        {
            enabled = false;
            var o = KalivJson.TryParseObject(text);
            if (o == null || !o.TryGetValue("enabled", out var v) || !(v is bool b)) return false;
            if (string.IsNullOrEmpty(source)
                || !o.TryGetValue("source", out var named) || !(named is string n) || n != source) return false;
            enabled = b;
            return true;
        }

        public IEnumerator ToolsList(string baseUrl, string token, Action<KalivToolRegistry> ok, Action<string> fail)
        {
            yield return JsonRequest("GET", Normalize(baseUrl) + "/api/v1/tools", null, token,
                text => ok?.Invoke(KalivRigInfo.ParseToolRegistry(text)),
                (status, msg) => fail?.Invoke(msg));
        }

        /// <summary>
        /// The kill switch, reachable from the headset. Omit <paramref name="tool"/> to switch
        /// the whole layer. Turning a tool off also un-advertises it, so the model cannot ask
        /// for it back. Returns the registry as the rig now reports it.
        /// </summary>
        public IEnumerator SetToolsEnabled(string baseUrl, string token, bool enabled, string tool,
                                           Action<KalivToolRegistry> ok, Action<string> fail)
        {
            var payload = new Dictionary<string, object> { ["enabled"] = enabled };
            if (!string.IsNullOrEmpty(tool)) payload["tool"] = tool;
            yield return JsonRequest("POST", Normalize(baseUrl) + "/api/v1/tools/enabled",
                KalivJson.Serialize(payload), token,
                text => ok?.Invoke(KalivRigInfo.ParseToolRegistry(text)),
                (status, msg) => fail?.Invoke(msg));
        }

        /// <summary>
        /// Remove every excerpt of a source. Irreversible on the rig — the caller confirms first.
        /// A 404 means the source had nothing to delete; that is reported, not swallowed.
        /// </summary>
        public IEnumerator DeleteRagSource(string baseUrl, string token, string source,
                                           Action<int> ok, Action<string> fail)
        {
            yield return JsonRequest("DELETE",
                Normalize(baseUrl) + "/api/v1/rag/source?source=" + UnityWebRequest.EscapeURL(source), null, token,
                text => ok?.Invoke(KalivJson.Int(KalivJson.TryParseObject(text), "removed")),
                (status, msg) => fail?.Invoke(msg));
        }

        /// <summary>Add a typed note to the document index — the same /rag/ingest the phone uses for text.</summary>
        public IEnumerator IngestText(string baseUrl, string token, string source, string text,
                                      Action<int> ok, Action<string> fail)
        {
            string body = KalivJson.Serialize(new Dictionary<string, object>
            {
                ["documents"] = new List<object>
                {
                    new Dictionary<string, object> { ["text"] = text, ["source"] = source },
                },
                ["chunk_size"] = 800L,
                ["overlap"] = 150L,
            });
            yield return JsonRequest("POST", Normalize(baseUrl) + "/api/v1/rag/ingest", body, token,
                t => ok?.Invoke(KalivJson.Int(KalivJson.TryParseObject(t), "chunks_added")),
                (status, msg) => fail?.Invoke(msg),
                timeoutSeconds: 300);
        }

        // ---- persons (#752) -------------------------------------------------------------------

        public IEnumerator Persons(string baseUrl, string token, Action<KalivPersons> ok, Action<int, string> fail)
        {
            yield return JsonRequest("GET", Normalize(baseUrl) + "/api/v1/persons", null, token,
                text => ok?.Invoke(KalivRigInfo.ParsePersons(text)), fail);
        }

        /// <summary>
        /// Choose who Kaliv is. The rig switches body, voice and personality together; the VR
        /// body watcher sees the new revision and reloads the avatar by itself.
        /// </summary>
        public IEnumerator SelectPerson(string baseUrl, string token, string personId,
                                        Action<KalivPerson> ok, Action<string> fail)
        {
            string body = KalivJson.Serialize(new Dictionary<string, object> { ["person_id"] = personId });
            yield return JsonRequest("POST", Normalize(baseUrl) + "/api/v1/persons/select", body, token,
                text => ok?.Invoke(KalivRigInfo.ParsePerson(KalivJson.TryParseObject(text))),
                (status, msg) => fail?.Invoke(msg));
        }

        // ---- models & system ------------------------------------------------------------------

        public IEnumerator ModelsDetailed(string baseUrl, string token, Action<List<KalivModel>> ok, Action<string> fail)
        {
            yield return JsonRequest("GET", Normalize(baseUrl) + "/api/v1/models", null, token,
                text => ok?.Invoke(KalivRigInfo.ParseModels(text)), (s, m) => fail?.Invoke(m));
        }

        public IEnumerator RunningModels(string baseUrl, string token, Action<List<KalivModel>> ok, Action<string> fail)
        {
            yield return JsonRequest("GET", Normalize(baseUrl) + "/api/v1/models/running", null, token,
                text => ok?.Invoke(KalivRigInfo.ParseModels(text)), (s, m) => fail?.Invoke(m));
        }

        public IEnumerator SystemStatus(string baseUrl, string token, Action<KalivSystemStatus> ok, Action<int, string> fail)
        {
            yield return JsonRequest("GET", Normalize(baseUrl) + "/api/v1/system/status", null, token,
                text => ok?.Invoke(KalivRigInfo.ParseSystemStatus(text)), fail, timeoutSeconds: 15);
        }

        /// <summary>Ask the rig to let go of every loaded model (keep_alive=0). Nothing restarts.</summary>
        public IEnumerator UnloadModels(string baseUrl, string token, Action<KalivUnloadResult> ok, Action<int, string> fail)
        {
            yield return JsonRequest("POST", Normalize(baseUrl) + "/api/v1/models/unload", "{}", token,
                text => ok?.Invoke(KalivRigInfo.ParseUnload(text)), fail, timeoutSeconds: 60);
        }

        /// <summary>Irreversible on the rig — the caller confirms first.</summary>
        public IEnumerator DeleteModel(string baseUrl, string token, string name, Action ok, Action<string> fail)
        {
            string body = KalivJson.Serialize(new Dictionary<string, object> { ["model"] = name });
            yield return JsonRequest("DELETE", Normalize(baseUrl) + "/api/v1/models/delete", body, token,
                _ => ok?.Invoke(), (s, m) => fail?.Invoke(m));
        }

        /// <summary>
        /// Download a model, with Ollama's progress relayed per line. Success needs BOTH the
        /// final {"status":"success"} AND the model appearing in the installed list — a stream
        /// that simply ends is a dropped connection, not a finished download.
        /// </summary>
        public IEnumerator PullModel(string baseUrl, string token, string name,
                                     Action<KalivPullProgress> onProgress, Action ok, Action onStopped,
                                     Action<string> fail, Action<Action> registerCancel = null)
        {
            bool sawSuccess = false;
            string error = null;
            void OnLine(string line)
            {
                if (error != null) return;
                if (!KalivRigInfo.TryParsePull(line, out var p)) return;
                if (p.Error != null) { error = p.Error; return; }
                if (p.IsSuccess) sawSuccess = true;
                onProgress?.Invoke(p);
            }

            bool streamOk = false;
            yield return NdjsonPost(Normalize(baseUrl) + "/api/v1/models/pull", token,
                KalivJson.Serialize(new Dictionary<string, object> { ["model"] = name }), OnLine,
                onStopped: onStopped,
                onHttpFail: (s, m) => fail?.Invoke(m),
                onComplete: () => streamOk = true,
                registerCancel: registerCancel);
            if (!streamOk) yield break;

            if (error != null) { fail?.Invoke("hentning fejlede: " + error); yield break; }
            if (!sawSuccess)
            {
                fail?.Invoke("download-strømmen sluttede uden Ollamas 'success' — hentningen er IKKE fuldført. Prøv igen.");
                yield break;
            }

            // Trust, but check the shelf.
            List<string> installed = null;
            string verifyError = null;
            yield return ListModels(baseUrl, token, l => installed = l, e => verifyError = e);
            if (installed == null) { fail?.Invoke("hentningen meldte succes, men kunne ikke verificeres: " + verifyError); yield break; }
            if (!KalivRigInfo.IsInstalled(installed, name))
            {
                fail?.Invoke($"hentningen meldte succes, men {name} findes ikke i modeloversigten — tjek riggen");
                yield break;
            }
            ok?.Invoke();
        }

        // ---- devices ------------------------------------------------------------------------

        public IEnumerator Devices(string baseUrl, string token, Action<List<KalivDevice>> ok, Action<string> fail)
        {
            yield return JsonRequest("GET", Normalize(baseUrl) + "/api/v1/devices", null, token,
                text => ok?.Invoke(KalivRigInfo.ParseDevices(text)), (s, m) => fail?.Invoke(m));
        }

        /// <summary>
        /// Revoke a device. The rig looks devices up live on EVERY call, so the token stops
        /// working immediately — including this headset's own, if that is the one revoked.
        /// </summary>
        public IEnumerator RevokeDevice(string baseUrl, string token, string deviceId, Action ok, Action<string> fail)
        {
            yield return JsonRequest("DELETE",
                Normalize(baseUrl) + "/api/v1/devices/" + Seg(deviceId), null, token,
                _ => ok?.Invoke(), (s, m) => fail?.Invoke(m));
        }

        // ---- audit & schedules --------------------------------------------------------------

        public IEnumerator ToolsAudit(string baseUrl, string token, Action<List<KalivAuditEntry>> ok, Action<string> fail)
        {
            yield return JsonRequest("GET", Normalize(baseUrl) + "/api/v1/tools/audit?limit=50", null, token,
                text => ok?.Invoke(KalivRigInfo.ParseAudit(text)), (s, m) => fail?.Invoke(m));
        }

        public IEnumerator ScheduleStatus(string baseUrl, string token, Action<KalivScheduleStatus> ok, Action<int, string> fail)
        {
            yield return JsonRequest("GET", Normalize(baseUrl) + "/api/v1/schedules/status", null, token,
                text => ok?.Invoke(KalivRigInfo.ParseScheduleStatus(text)), fail);
        }

        public IEnumerator Schedules(string baseUrl, string token, Action<List<KalivSchedule>> ok, Action<int, string> fail)
        {
            yield return JsonRequest("GET", Normalize(baseUrl) + "/api/v1/schedules", null, token,
                text => ok?.Invoke(KalivRigInfo.ParseSchedules(text)), fail);
        }

        /// <summary>Pause or resume a schedule. Returns the rig's record afterwards.</summary>
        public IEnumerator SetScheduleEnabled(string baseUrl, string token, string scheduleId, bool enabled,
                                              Action<KalivSchedule> ok, Action<string> fail)
        {
            string body = KalivJson.Serialize(new Dictionary<string, object> { ["enabled"] = enabled });
            yield return JsonRequest("POST",
                Normalize(baseUrl) + "/api/v1/schedules/" + Seg(scheduleId) + "/enabled", body, token,
                text => ok?.Invoke(KalivRigInfo.ParseSchedule(KalivJson.Obj(KalivJson.TryParseObject(text), "schedule"))),
                (s, m) => fail?.Invoke(m));
        }

        // ---- voice --------------------------------------------------------------------------

        /// <summary>
        /// The worker's capabilities via GET /api/v1/health/full — the backend has no
        /// /capabilities route of its own (Android found that out through a 404). Fail-soft: a
        /// failed probe yields Unknown, which means "everything available", never "nothing".
        /// </summary>
        public IEnumerator Capabilities(string baseUrl, string token, Action<KalivCapabilities> done)
        {
            yield return JsonRequest("GET", Normalize(baseUrl) + "/api/v1/health/full", null, token,
                text => done?.Invoke(KalivCapabilities.FromHealthFull(text)),
                (status, msg) => done?.Invoke(KalivCapabilities.Unknown),
                timeoutSeconds: 10);
        }

        /// <summary>Whether ASR/TTS are installed on the rig, so the UI can say so before recording.</summary>
        public IEnumerator VoiceStatus(string baseUrl, string token,
                                       Action<Dictionary<string, object>> ok, Action<string> fail)
        {
            yield return JsonRequest("GET", Normalize(baseUrl) + "/api/v1/voice/status", null, token,
                text => ok?.Invoke(KalivJson.TryParseObject(text) ?? new Dictionary<string, object>()),
                (status, msg) => fail?.Invoke(msg));
        }

        /// <summary>
        /// A spoken turn: POST /api/v1/voice/converse/stream with a 16 kHz mono WAV. The rig
        /// runs ASR → LLM → TTS and streams the transcript, then one chunk per spoken
        /// sentence with its audio, so Kaliv starts talking while the rest still generates.
        ///
        /// History: last 12 turns, each capped at 4000 characters — Android's bound, sent only
        /// because VR has no cloud path (voice cloud consent covers the turn, not the context).
        /// </summary>
        public IEnumerator VoiceConverseStream(string baseUrl, string token, byte[] wav, string model,
                                               List<(string role, string content)> history,
                                               Action<string> onTranscript,
                                               Action<KalivStreamEvent> onChunk,
                                               Action<string> onPhase,
                                               Action<string, string> onDone,
                                               Action onStopped, Action<string> fail,
                                               Action<Action> registerCancel = null)
        {
            var payload = new Dictionary<string, object>
            {
                ["audio_base64"] = Convert.ToBase64String(wav),
                ["language"] = "da",
            };
            if (history != null && history.Count > 0)
            {
                var arr = new List<object>();
                int start = Math.Max(0, history.Count - 12);
                for (int i = start; i < history.Count; i++)
                {
                    var (role, content) = history[i];
                    if ((role != "user" && role != "assistant") || string.IsNullOrWhiteSpace(content)) continue;
                    arr.Add(new Dictionary<string, object>
                    {
                        ["role"] = role,
                        ["content"] = content.Length > 4000 ? content.Substring(0, 4000) : content,
                    });
                }
                payload["history"] = arr;
            }
            if (!string.IsNullOrWhiteSpace(model)) payload["model"] = model;

            bool finished = false;
            string failure = null;
            string reply = "", replyModel = null;

            void OnLine(string line)
            {
                if (finished || failure != null) return;
                var ev = KalivStreamContract.Parse(line);
                switch (ev.Kind)
                {
                    case KalivStreamEventKind.Transcript: onTranscript?.Invoke(ev.Text); break;
                    case KalivStreamEventKind.Chunk: onChunk?.Invoke(ev); break;
                    case KalivStreamEventKind.Phase: onPhase?.Invoke(ev.Info); break;
                    case KalivStreamEventKind.Done:
                        finished = true;
                        reply = ev.Reply;
                        replyModel = ev.Model;
                        break;
                    case KalivStreamEventKind.Failure:
                        failure = ev.Status == 501 || ev.Status == 503
                            ? "Stemme er ikke installeret eller klar på riggen (" + ev.Info + ")."
                            : ev.Info;
                        break;
                }
            }

            yield return NdjsonPost(Normalize(baseUrl) + "/api/v1/voice/converse/stream", token,
                KalivJson.Serialize(payload), OnLine,
                onStopped: onStopped,
                onHttpFail: (status, msg) => fail?.Invoke(msg),
                onComplete: () =>
                {
                    if (failure != null) { fail?.Invoke("stemme: " + failure); return; }
                    // HTTP 200 with EOF but no terminal event is truncated — Android's rule.
                    if (!finished)
                    {
                        fail?.Invoke("stemmesvaret blev afbrudt — forbindelsen lukkede før riggen var færdig; prøv igen");
                        return;
                    }
                    onDone?.Invoke(reply, replyModel);
                },
                registerCancel: registerCancel,
                bodyIsLarge: true);
        }

        /// <summary>
        /// Tell the rig's body which sentence is actually playing, so the mouth follows the
        /// audio the user hears rather than the moment the rig finished synthesizing it.
        /// POST /api/v1/body/speech/{utterance}/started|ended — Android's BodyPlaybackReporter.
        ///
        /// Fire-and-forget. A rig without an active body answers 404; the caller then stops
        /// reporting for the session instead of paying two calls per sentence for nothing.
        /// </summary>
        public IEnumerator ReportBodySpeech(string baseUrl, string token, string utteranceId, string ev,
                                            Action<bool> onResult)
        {
            if (string.IsNullOrWhiteSpace(utteranceId)) yield break;
            string url = Normalize(baseUrl) + "/api/v1/body/speech/" + Seg(utteranceId) + "/" + ev;
            using var req = new UnityWebRequest(url, "POST");
            req.redirectLimit = 0;   // never follow a redirect with the bearer token or body (ChatGPT, #2403)
            req.uploadHandler = new UploadHandlerRaw(new byte[0]);
            req.downloadHandler = new KalivCappedDownloadHandler(16 * 1024);   // the body is not read
            if (!string.IsNullOrWhiteSpace(token)) req.SetRequestHeader("Authorization", "Bearer " + token.Trim());
            req.timeout = 3;
            yield return req.SendWebRequest();
            onResult?.Invoke(req.responseCode != 404);
        }

        // ---- media gallery ------------------------------------------------------------------

        public IEnumerator MediaPage(string baseUrl, string token, string cursor,
                                     Action<KalivMediaPage> ok, Action<int, string> fail)
        {
            string url = Normalize(baseUrl) + "/api/v1/media?limit=" + KalivMediaGallery.DefaultLimit;
            if (cursor != null)
            {
                if (!KalivMediaGallery.IsValidCursor(cursor)) { fail?.Invoke(0, "Ugyldig cursor"); yield break; }
                url += "&cursor=" + UnityWebRequest.EscapeURL(cursor);
            }
            yield return JsonRequest("GET", url, null, token,
                text =>
                {
                    KalivMediaPage page;
                    try { page = KalivMediaGallery.ParsePage(text); }
                    catch (FormatException e) { fail?.Invoke(0, e.Message); return; }
                    ok?.Invoke(page);
                },
                (status, msg) => fail?.Invoke(status, msg));
        }

        /// <summary>Thumbnail as a texture. Auth goes in the header, never in the URL.</summary>
        public IEnumerator MediaThumbnail(string baseUrl, string token, KalivMediaItem item,
                                          Action<Texture2D> ok, Action<string> fail)
        {
            // Exactly one of ok/fail always runs: the caller's download slot depends on it.
            if (item?.ThumbnailPath == null) { fail?.Invoke("ingen thumbnail"); yield break; }
            // Bytes + ImageConversion rather than UnityWebRequestTexture: that one lives in a
            // module this project does not include, and adding it would mean changing the
            // pinned package set for one thumbnail.
            using var req = new UnityWebRequest(Normalize(baseUrl) + item.ThumbnailPath, "GET");
            req.redirectLimit = 0;   // never follow a redirect with the bearer token or body (ChatGPT, #2403)
            // Bounded like Android's thumbnail reader, and WHILE receiving: a "thumbnail" is not
            // allowed to be huge, and a huge body is cut off instead of buffered whole.
            var capped = new KalivCappedDownloadHandler(4 * 1024 * 1024);
            req.downloadHandler = capped;
            if (!string.IsNullOrWhiteSpace(token)) req.SetRequestHeader("Authorization", "Bearer " + token.Trim());
            req.timeout = 30;
            yield return req.SendWebRequest();
            if (capped.Exceeded) { fail?.Invoke("ugyldig thumbnail"); yield break; }
            if (req.result != UnityWebRequest.Result.Success) { fail?.Invoke(req.error); yield break; }
            byte[] bytes = capped.Bytes;
            // Decoded size from the header BEFORE decoding: a small file must not decode to a
            // gigabyte bitmap (Claude C8).
            if (bytes == null || bytes.Length == 0
                || !KalivStash.TryImageSize(bytes, out int tw, out int th) || !KalivStash.RigThumbnailSizeAllowed(tw, th))
            {
                fail?.Invoke("ugyldig thumbnail");
                yield break;
            }
            var tex = new Texture2D(2, 2, TextureFormat.RGBA32, false);
            if (!tex.LoadImage(bytes, true)) { Destroy(tex); fail?.Invoke("thumbnail kunne ikke afkodes"); yield break; }
            ok?.Invoke(tex);
        }

        /// <summary>
        /// Fetch a video to local cache so the engine can play it.
        ///
        /// SkyPlayer-Engine opens media with MediaItem.fromUri — it has no way to attach the
        /// Bearer header the rig requires. Putting the token in the URL is not an option (it
        /// lands in logs and proxies). So the client downloads with the header and hands the
        /// engine a file:// path. The file is reused when the size matches, so reopening the
        /// same item is instant.
        /// </summary>
        public IEnumerator MediaDownload(string baseUrl, string token, KalivMediaItem item,
                                         Action<float> onProgress, Action<string> ok, Action<string> fail,
                                         Action<Action> registerCancel = null)
        {
            // Cache per rig AND authorization context (ChatGPT P2.6): the same media id on another
            // rig, or after a re-pair, never reuses these files. The raw token is not in the path.
            string dir, path;
            try
            {
                dir = Path.Combine(Application.temporaryCachePath, KalivMediaCache.RootName,
                                   KalivMediaCache.Scope(baseUrl, token));
                Directory.CreateDirectory(dir);
                KalivMediaCache.SweepStalePartials(dir);
                path = Path.Combine(dir, KalivMediaCache.FileName(item.Id, item.MimeType));
                if (KalivMediaCache.IsValid(path, item.SizeBytes))
                {
                    ok?.Invoke(path);
                    yield break;
                }
            }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException)
            {
                fail?.Invoke("Mediecachen kan ikke bruges: " + e.Message);
                yield break;
            }

            // One partial per REQUEST (ChatGPT P2.7, review 6144653805): overlapping downloads of
            // the same item never share or delete each other's partial file.
            string partial = KalivMediaCache.PartialPathFor(path);
            // Registered as active until this request ends, whatever the exit, so the sweep
            // never removes a live download's file (ChatGPT 6145692819).
            try
            {
                using var req = new UnityWebRequest(Normalize(baseUrl) + item.MediaPath, "GET");
                req.redirectLimit = 0;   // never follow a redirect with the bearer token or body (ChatGPT, #2403)
                // Creating the file handler opens the partial on disk: a full or read-only disk must
                // report through fail, not throw out of the coroutine.
                string setupError = KalivMediaCache.GuardSetup(
                    () => req.downloadHandler = new DownloadHandlerFile(partial) { removeFileOnAbort = true },
                    partial);
                if (setupError != null) { fail?.Invoke(setupError); yield break; }
                if (!string.IsNullOrWhiteSpace(token)) req.SetRequestHeader("Authorization", "Bearer " + token.Trim());
                req.timeout = 0;
                bool aborted = false;
                var live = req;
                registerCancel?.Invoke(() => { aborted = true; try { live.Abort(); } catch (Exception) { } });

                var op = req.SendWebRequest();
                while (!op.isDone)
                {
                    onProgress?.Invoke(req.downloadProgress < 0 ? 0f : req.downloadProgress);
                    yield return null;
                }

                if (aborted) { KalivMediaCache.DeleteQuietly(partial); fail?.Invoke("Hentningen blev stoppet."); yield break; }
                if (req.result != UnityWebRequest.Result.Success)
                {
                    KalivMediaCache.DeleteQuietly(partial);
                    fail?.Invoke($"Hentning fejlede ({req.responseCode}): {req.error}");
                    yield break;
                }
                // Promote only a complete file; a valid copy a concurrent request already promoted is
                // kept, never deleted (ChatGPT P2.7). Every filesystem step reports through fail.
                string error = KalivMediaCache.Promote(partial, path, item.SizeBytes);
                if (error != null) { fail?.Invoke(error); yield break; }
                ok?.Invoke(path);
            }
            finally
            {
                KalivMediaCache.Release(partial);
            }
        }

        /// <summary>
        /// Forget every cached rig medium (all rigs, all authorization contexts). Called when the
        /// rig is forgotten, so a revoked or replaced pairing leaves nothing playable behind.
        /// </summary>
        public static void PurgeMediaCache()
        {
            string root = Path.Combine(Application.temporaryCachePath, KalivMediaCache.RootName);
            try { if (Directory.Exists(root)) Directory.Delete(root, true); }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException) { }
        }

        // ---- transport ----------------------------------------------------------------------

        /// <summary>
        /// POST a JSON body and feed the NDJSON response to <paramref name="onLine"/> as it
        /// arrives. Exactly one of onStopped / onHttpFail / onComplete runs.
        ///
        /// No timeout: UnityWebRequest.timeout measures the whole transfer, not silence, so any
        /// value cuts off a long local generation that is working fine.
        /// </summary>
        private IEnumerator NdjsonPost(string url, string token, string jsonBody,
                                       Action<string> onLine, Action onStopped,
                                       Action<long, string> onHttpFail, Action onComplete,
                                       Action<Action> registerCancel, bool bodyIsLarge = false)
        {
            using var req = new UnityWebRequest(url, "POST");
            req.redirectLimit = 0;   // never follow a redirect with the bearer token or body (ChatGPT, #2403)
            var handler = new NdjsonDownloadHandler(onLine);
            req.downloadHandler = handler;
            req.uploadHandler = new UploadHandlerRaw(Encoding.UTF8.GetBytes(jsonBody));
            req.SetRequestHeader("Content-Type", "application/json");
            if (!string.IsNullOrWhiteSpace(token))
                req.SetRequestHeader("Authorization", "Bearer " + token.Trim());
            req.timeout = 0;

            var liveReq = req;
            registerCancel?.Invoke(() =>
            {
                // Stop can land in the same frame the stream finishes, after `using` has
                // disposed the request. Aborting a disposed request throws, and pressing Stop
                // on an answer that just completed is not an error.
                try
                {
                    handler.MarkAborted();
                    liveReq.Abort();
                }
                catch (Exception) { }
            });

            yield return req.SendWebRequest();

            // The user pressing Stop aborts the request; that is an outcome, not a failure.
            if (handler.Aborted)
            {
                onStopped?.Invoke();
                yield break;
            }

            // Receiving was stopped because a line outgrew MaxLineChars: an error, never a
            // silently truncated answer.
            if (handler.LineTooLong)
            {
                onHttpFail?.Invoke(req.responseCode,
                    $"POST {ShortPath(url)} fejlede ({req.responseCode}): svaret indeholdt en for lang linje");
                yield break;
            }

            if (req.result != UnityWebRequest.Result.Success)
            {
                // The error body was parsed as stream lines and probably ignored; the handler
                // keeps a bounded raw copy precisely so the reason is not lost here.
                string raw = handler.RawHead;
                string reason = ErrorReason(raw);
                string detail = string.IsNullOrWhiteSpace(reason) ? req.error : reason;
                onHttpFail?.Invoke(req.responseCode, $"POST {ShortPath(url)} fejlede ({req.responseCode}): {detail}");
                yield break;
            }

            handler.FlushTail();
            onComplete?.Invoke();
        }

        /// <summary>
        /// Splits the incoming byte stream into NDJSON lines on Unity's main thread.
        /// A chunk can split a line anywhere, including mid-UTF8, so bytes are decoded with a
        /// stateful decoder and the partial tail is carried to the next chunk.
        /// </summary>
        private sealed class NdjsonDownloadHandler : DownloadHandlerScript
        {
            private const int RawHeadLimit = 2048;
            private readonly KalivNdjsonLines _lines;
            private readonly StringBuilder _rawHead = new StringBuilder();
            private readonly Decoder _decoder = Encoding.UTF8.GetDecoder();
            private char[] _chars = new char[4096];

            public bool Aborted { get; private set; }

            /// <summary>True when a line exceeded KalivNdjsonLines.MaxLineChars and receiving was stopped.</summary>
            public bool LineTooLong => _lines.Overflowed;

            /// <summary>The first 2 KB of the body, for error reporting when it was not NDJSON.</summary>
            public string RawHead => _rawHead.ToString();

            public NdjsonDownloadHandler(Action<string> onLine) : base(new byte[16 * 1024])
            {
                _lines = new KalivNdjsonLines(onLine);
            }

            public void MarkAborted() => Aborted = true;

            protected override bool ReceiveData(byte[] data, int dataLength)
            {
                if (data == null || dataLength <= 0) return true;

                int needed = _decoder.GetCharCount(data, 0, dataLength, false);
                if (needed > _chars.Length) _chars = new char[needed];
                int produced = _decoder.GetChars(data, 0, dataLength, _chars, 0, false);
                if (_rawHead.Length < RawHeadLimit)
                    _rawHead.Append(_chars, 0, Math.Min(produced, RawHeadLimit - _rawHead.Length));
                // false stops receiving: the request ends as an error, never silently truncated.
                return _lines.Append(_chars, produced);
            }

            /// <summary>A last line without a trailing newline is still a line.</summary>
            public void FlushTail() => _lines.FlushTail();
        }

        private static IEnumerator JsonRequest(string method, string url, string json, string bearer,
                                               Action<string> ok, Action<int, string> fail,
                                               int timeoutSeconds = 120, int maxBytes = KalivJsonReply.DefaultMaxBytes)
        {
            using var req = new UnityWebRequest(url, method);
            req.redirectLimit = 0;   // never follow a redirect with the bearer token or body (ChatGPT, #2403)
            // Capped while receiving, success and error bodies alike (ChatGPT P2.2): a huge or
            // endless reply is cut off and reported as an error, never handed to ok.
            var capped = new KalivCappedDownloadHandler(maxBytes);
            req.downloadHandler = capped;
            if (json != null)
            {
                req.uploadHandler = new UploadHandlerRaw(Encoding.UTF8.GetBytes(json));
                req.SetRequestHeader("Content-Type", "application/json");
            }
            if (!string.IsNullOrWhiteSpace(bearer))
                req.SetRequestHeader("Authorization", "Bearer " + bearer.Trim());

            req.timeout = timeoutSeconds;
            yield return req.SendWebRequest();

            bool success = req.result == UnityWebRequest.Result.Success;
            if (KalivJsonReply.Decide(success, capped.Exceeded, capped.Bytes, req.error, out string text, out string error))
            {
                ok?.Invoke(text);
                yield break;
            }
            string reason = capped.Exceeded ? null : ErrorReason(text);
            string detail = string.IsNullOrWhiteSpace(reason) ? error : reason;
            fail?.Invoke((int)req.responseCode, $"{method} {ShortPath(url)} fejlede ({req.responseCode}): {detail}");
        }

        /// <summary>
        /// The reason inside an error body: FastAPI's {"detail": …}, the backend's {"error": …},
        /// or the raw text if neither. Shown to the user, so never longer than a line or two.
        /// </summary>
        private static string ErrorReason(string body)
        {
            if (string.IsNullOrWhiteSpace(body)) return null;
            string firstLine = body.Split('\n')[0];
            var o = KalivJson.TryParseObject(firstLine) ?? KalivJson.TryParseObject(body);
            string reason = KalivJson.Str(o, "detail");
            if (reason.Length == 0) reason = KalivJson.Str(o, "error");
            if (reason.Length == 0) reason = body.Trim();
            return reason.Length > 240 ? reason.Substring(0, 240) + " …" : reason;
        }

        /// <summary>The path only — the rig's address stays out of the status line.</summary>
        private static string ShortPath(string url)
        {
            int scheme = url.IndexOf("://", StringComparison.Ordinal);
            int slash = scheme < 0 ? -1 : url.IndexOf('/', scheme + 3);
            string path = slash < 0 ? url : url.Substring(slash);
            int q = path.IndexOf('?');
            return q < 0 ? path : path.Substring(0, q);
        }

        /// <summary>
        /// Encode ONE path segment. A malformed id must not change which endpoint is hit —
        /// "a/../b" or a space-as-'+' would. UnityWebRequest.EscapeURL is form encoding and
        /// turns spaces into '+', which is wrong inside a path; EscapeDataString is not.
        /// </summary>
        public static string Seg(string value) => Uri.EscapeDataString(value ?? "");

        private static string Normalize(string baseUrl)
        {
            string value = (baseUrl ?? "").Trim();
            while (value.EndsWith("/")) value = value.Substring(0, value.Length - 1);
            return value;
        }
    }
}
