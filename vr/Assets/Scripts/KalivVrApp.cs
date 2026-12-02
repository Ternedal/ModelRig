using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using UnityEngine;
using Kaliv.VR.Rendering;

namespace Kaliv.VR
{
    /// <summary>
    /// Product-level state for the VR client. Backend semantics stay here; reusable XR/media
    /// mechanics stay in SkyPlayer-Engine; what is on screen is the panel's business.
    ///
    /// Every way a turn can start — typed, spoken, retried — goes through one router
    /// (KalivTurnPlan) and ends through one exit (FinishTurn), so the composer, the stop
    /// button, the history and the body can never be left half-finished.
    /// </summary>
    public sealed partial class KalivVrApp : MonoBehaviour
    {
        private const string BaseUrlKey = "kaliv.vr.rig_url";
        private const string TokenKey = "kaliv.vr.rig_token";
        private const string ModelKey = "kaliv.vr.model";
        private const string RagKey = "kaliv.vr.mode.rag";
        private const string ToolsKey = "kaliv.vr.mode.tools";
        private const string RagSourceKey = "kaliv.vr.mode.rag_source";
        private const string DeviceIdKey = "kaliv.vr.device_id";
        private const string MediaSourceKey = "kaliv.vr.media.source";
        private const string ConversationFile = "kaliv-vr-conversation.json";

        private ModelRigVrClient _client;
        private KalivVrPanel _panel;
        private KalivVrRenderEngine _renderEngine;
        private KalivVoice _voice;
        private readonly KalivConversation _conversation = new KalivConversation();

        // The one in-flight turn.
        private bool _busy;
        private Action _cancel;
        private KalivMessage _live;              // the assistant message being written
        private KalivToolTurn _pendingConfirmation;
        private bool _bodySpeechReporting = true;
        private KalivCapabilities _caps = KalivCapabilities.Unknown;

        // Media
        private string _mediaCursor;
        private readonly List<KalivMediaItem> _mediaItems = new List<KalivMediaItem>();
        private int _mediaFormatIndex;
        private Action _cancelDownload;
        private bool _mediaOpen;

        public string BaseUrl { get; private set; }
        public string Token { get; private set; }
        public string Model { get; private set; }
        /// <summary>This headset's id on the rig, from pairing. Null for pairings made before it was kept.</summary>
        public string DeviceId { get; private set; }
        public bool RagMode { get; private set; }
        public bool ToolsMode { get; private set; }
        /// <summary>Narrow VIDEN to one source; null searches all. Android's ragSourceFilter.</summary>
        public string RagSource { get; private set; }

        public bool Paired => !string.IsNullOrWhiteSpace(BaseUrl) && !string.IsNullOrWhiteSpace(Token);

        /// <summary>Answers from an earlier pairing are dropped (see KalivPairingGeneration).</summary>
        private readonly KalivPairingGeneration _pairing = new KalivPairingGeneration();

        private string ConversationPath => Path.Combine(Application.persistentDataPath, ConversationFile);

        // =====================================================================================
        // Startup & pairing
        // =====================================================================================

        private Camera _camera;

        public void Initialize(Camera camera)
        {
            _camera = camera;
            _client = gameObject.AddComponent<ModelRigVrClient>();
            // No made-up default: an example address in the field reads as the real one.
            BaseUrl = PlayerPrefs.GetString(BaseUrlKey, "");
            Token = PlayerPrefs.GetString(TokenKey, "");
            Model = PlayerPrefs.GetString(ModelKey, "");
            DeviceId = PlayerPrefs.GetString(DeviceIdKey, "");
            if (string.IsNullOrWhiteSpace(DeviceId)) DeviceId = null;
            RagMode = PlayerPrefs.GetInt(RagKey, 0) == 1;
            ToolsMode = PlayerPrefs.GetInt(ToolsKey, 0) == 1;
            RagSource = PlayerPrefs.GetString(RagSourceKey, "");
            if (string.IsNullOrWhiteSpace(RagSource)) RagSource = null;

            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(0f, 0f, 0f, 0f);

            _renderEngine = gameObject.AddComponent<KalivVrRenderEngine>();
            _renderEngine.Initialize(camera);

            _panel = KalivVrPanel.Create(camera, this, _renderEngine.UiRoot);
            // Splash on top, like SkyPlayer's: shown only once the art is bundled.
            // The panel waits behind it: first headset look had the panel and the splash
            // fighting for the same space.
            _panel.SetSuppressed(true);
            KalivSplash.Show(camera, transform, () => { if (_panel != null) _panel.SetSuppressed(false); });
            _renderEngine.AttachUi(_panel.gameObject);
            _renderEngine.StatusChanged += (status, error) => _panel.SetBodyStatus(status, error);
            _renderEngine.MediaEnded += OnMediaEnded;

            // The panel is a "screen" the avatar can be asked to look at, and a named object.
            _renderEngine.SetScreenTarget(_panel.PanelTransform);
            _renderEngine.RegisterObjectTarget("panel", _panel.PanelTransform);

            _voice = gameObject.AddComponent<KalivVoice>();
            _voice.Initialize(_renderEngine.BodyRoot);
            _voice.SpeechEvent += ReportBodySpeech;

            InitializeStash();
            _renderEngine.MediaStartZoom = PlayerPrefs.GetFloat(ZoomKey, 0f);

            _panel.SetConnectionDefaults(BaseUrl, "");
            _panel.SetModes(RagMode, ToolsMode, RagSource);
            _panel.BindConversation(_conversation);
            _panel.SetPaired(Paired);
            _panel.SetBodyStatus("Renderer klar", false);

            // History survives a restart. A file that will not parse is ignored, never fatal.
            _conversation.Load(ConversationPath);
            UpdateRetry();

            if (Paired)
            {
                _renderEngine.Connect(BaseUrl, Token);
                RefreshModels();
            }
            else
            {
                // Not paired yet: look for the rig straight away, so the address is usually
                // filled in before the user reaches for the keyboard.
                FindRig();
                // Used Stash last time and no rig: start in the library, not on a pairing form.
                if (_stashSource && !string.IsNullOrWhiteSpace(_stash.BaseUrl)) OpenStash();
            }
        }

        private bool _scanning;

        /// <summary>
        /// Scan the local network for the ModelRig backend and fill in its address. One rig:
        /// filled in. Several: the first is filled in and the status says how many — pressing
        /// FIND RIG again cycles to the next. None: say so, and keep whatever was typed.
        /// </summary>
        public void FindRig()
        {
            if (_scanning) return;
            if (_foundRigs.Count > 1 && Time.realtimeSinceStartup - _lastScanAt < 60f)
            {
                // A recent scan found several: step to the next instead of scanning again.
                _foundIndex = (_foundIndex + 1) % _foundRigs.Count;
                ShowFound();
                return;
            }

            _scanning = true;
            _foundRigs.Clear();
            _foundIndex = 0;
            _panel.SetFindRigState(true, 0f);
            _panel.SetStatus("Leder efter riggen på netværket …", false);

            int extraPort = 0;
            if (Uri.TryCreate(_panel.RigAddressField, UriKind.Absolute, out var typed)) extraPort = typed.Port;

            StartCoroutine(KalivRigDiscovery.Scan(extraPort,
                p => _panel.SetFindRigState(true, p),
                rig =>
                {
                    _foundRigs.Add(rig);
                    if (_foundRigs.Count == 1) ShowFound();   // fill in the first at once
                },
                count =>
                {
                    _scanning = false;
                    _lastScanAt = Time.realtimeSinceStartup;
                    _panel.SetFindRigState(false, 0f);
                    if (count == 0)
                        _panel.SetStatus("Ingen rig fundet på netværket. Kører den, og er headsettet på samme Wi-Fi?", true);
                    else
                        ShowFound();
                },
                () => Paired));
        }

        private readonly List<KalivFoundRig> _foundRigs = new List<KalivFoundRig>();
        private int _foundIndex;
        private float _lastScanAt = -1000f;

        private void ShowFound()
        {
            if (_foundRigs.Count == 0) return;
            var rig = _foundRigs[_foundIndex];
            _panel.SetRigAddress(rig.Url);
            string version = rig.Version == null ? "" : $" (v{rig.Version})";
            string more = _foundRigs.Count > 1
                ? $" — {_foundIndex + 1} af {_foundRigs.Count}, tryk FIND RIG for den næste"
                : "";
            _panel.SetStatus($"Rig fundet: {rig.Url}{version}{more}. Indtast parringskoden.", false);
        }

        public void Pair(string baseUrl, string code)
        {
            if (string.IsNullOrWhiteSpace(baseUrl) || string.IsNullOrWhiteSpace(code))
            {
                _panel.SetStatus("Indtast rig-adresse og parringskode.", true);
                return;
            }

            _panel.SetBusy(true);
            _panel.SetStatus("Forbinder til din rig …", false);

            StartCoroutine(_client.ClaimPairing(baseUrl, code,
                response =>
                {
                    _pairing.Advance();   // anything still in flight belongs to the old pairing
                    _gen.PairingChanged();
                    ReleaseRigThumbs();
                    BaseUrl = baseUrl.Trim().TrimEnd('/');
                    Token = response.token.Trim();
                    DeviceId = string.IsNullOrWhiteSpace(response.device_id) ? null : response.device_id.Trim();
                    PlayerPrefs.SetString(BaseUrlKey, BaseUrl);
                    PlayerPrefs.SetString(TokenKey, Token);
                    PlayerPrefs.SetString(DeviceIdKey, DeviceId ?? "");
                    PlayerPrefs.Save();

                    _panel.SetBusy(false);
                    _panel.SetPaired(true);
                    _panel.SetStatus("Forbundet til din rig.", false);
                    _renderEngine.Connect(BaseUrl, Token);
                    RefreshModels();
                },
                error =>
                {
                    _panel.SetBusy(false);
                    _panel.SetStatus(Friendly(error), true);
                }));
        }

        /// <summary>Ask the rig what it can do, so buttons do not promise what it cannot.</summary>
        private void RefreshCapabilities()
        {
            if (!Paired) return;
            int pairing = _pairing.Current;
            StartCoroutine(_client.Capabilities(BaseUrl, Token, caps => { if (_pairing.IsCurrent(pairing)) _caps = caps; }));
        }

        public void RefreshModels()
        {
            if (!Paired) return;
            RefreshCapabilities();
            _panel.SetStatus("Henter modeller …", false);
            int pairing = _pairing.Current;
            StartCoroutine(_client.ListModels(BaseUrl, Token,
                models =>
                {
                    if (!_pairing.IsCurrent(pairing)) return;   // another pairing now: not its models
                    if (models.Count > 0 && (string.IsNullOrWhiteSpace(Model) || !models.Contains(Model)))
                    {
                        Model = models[0];
                        PlayerPrefs.SetString(ModelKey, Model);
                        PlayerPrefs.Save();
                    }
                    _panel.SetModels(models, Model);
                    _panel.SetStatus(models.Count == 0
                        ? "Riggen svarede, men rapporterede ingen modeller."
                        : $"Rig · {Model}", false);
                },
                error =>
                {
                    if (!_pairing.IsCurrent(pairing)) return;
                    // "(0)" is UnityWebRequest's "no HTTP answer at all": the address is dead,
                    // not the pairing. The usual reason is that the router gave the rig a new IP.
                    if (error != null && error.Contains("(0)")) { Relocate(); return; }
                    _panel.SetStatus(Friendly(error), true);
                }));
        }

        private bool _relocating;

        /// <summary>
        /// The rig cannot be reached at the saved address. Scan the network and REPORT what was
        /// found, but never send this headset's bearer token to a candidate: discovery only sees
        /// the unauthenticated /healthz answer, which any service on the subnet can imitate, so
        /// an accepted token would prove nothing and hand the credential to an impostor
        /// (Codex P1 on #2403). Moving automatically needs a pairing-bound rig identity; until
        /// that ADR is decided, the user re-pairs, which re-establishes trust explicitly.
        /// </summary>
        private void Relocate()
        {
            if (_relocating || !Paired) return;
            _relocating = true;
            string oldUrl = BaseUrl;
            _panel.SetStatus("Riggen svarer ikke på sin gamle adresse — leder efter den …", false);

            var candidates = new List<KalivFoundRig>();
            int extraPort = Uri.TryCreate(oldUrl, UriKind.Absolute, out var u) ? u.Port : 0;
            int pairing = _pairing.Current;
            StartCoroutine(KalivRigDiscovery.Scan(extraPort, null, rig => candidates.Add(rig),
                _ =>
                {
                    // Forgotten or re-paired meanwhile: the old address search is moot.
                    if (!_pairing.IsCurrent(pairing)) { _relocating = false; return; }
                    StartCoroutine(TryCandidates(candidates, oldUrl));
                },
                () => !_pairing.IsCurrent(pairing)));
        }

        private IEnumerator TryCandidates(List<KalivFoundRig> candidates, string oldUrl)
        {
            // Deliberately no request carrying Token here: see Relocate().
            string moved = null;
            foreach (var rig in candidates)
            {
                if (string.Equals(rig.Url, oldUrl, StringComparison.OrdinalIgnoreCase)) continue;
                moved = rig.Url;
                break;
            }
            _relocating = false;
            _panel.SetStatus(moved == null
                ? "Riggen kan ikke nås, og den blev ikke fundet på netværket. Kører den?"
                : $"Der svarer en rig på {moved}. Glem riggen og par igen for at bruge den.", true);
            yield break;
        }

        public void SelectModel(string model)
        {
            if (string.IsNullOrWhiteSpace(model)) return;
            Model = model.Trim();
            PlayerPrefs.SetString(ModelKey, Model);
            PlayerPrefs.Save();
            _panel.SetStatus($"Rig · {Model}", false);
        }

        // =====================================================================================
        // Modes
        // =====================================================================================

        public void ToggleRag()
        {
            RagMode = !RagMode;
            PlayerPrefs.SetInt(RagKey, RagMode ? 1 : 0);
            PlayerPrefs.Save();
            _panel.SetModes(RagMode, ToolsMode, RagSource);
        }

        public void ToggleTools()
        {
            ToolsMode = !ToolsMode;
            PlayerPrefs.SetInt(ToolsKey, ToolsMode ? 1 : 0);
            PlayerPrefs.Save();
            _panel.SetModes(RagMode, ToolsMode, RagSource);
        }

        // =====================================================================================
        // Text turns
        // =====================================================================================

        public void Send(string prompt)
        {
            prompt = (prompt ?? "").Trim();
            if (!CanStartTurn()) return;
            if (prompt.Length == 0) return;

            _conversation.Add(new KalivMessage("user", prompt));
            SaveConversation();
            RunTurn(prompt);
        }

        /// <summary>
        /// Resend the last user message. The failed answer is removed first, so the retry
        /// answers the same question instead of stacking a second copy of it.
        /// </summary>
        public void Retry()
        {
            if (!CanStartTurn()) return;
            if (!_conversation.TryGetRetry(out string prompt)) return;
            _conversation.PrepareRetry();
            RunTurn(prompt);
        }

        public void NewConversation()
        {
            if (_busy) StopGeneration();
            _voice.CancelRecording();
            _voice.StopSpeaking();
            // A parked proposal belongs to the old conversation. Closing the card without an
            // answer is a refusal by default: the rig expires it and nothing runs.
            _pendingConfirmation = null;
            _panel.HideConfirmation();
            _live = null;
            _conversation.Clear();
            SaveConversation();
            UpdateRetry();
            _panel.SetStatus($"Ny samtale · {Model}", false);
        }

        private bool CanStartTurn()
        {
            if (!Paired) { _panel.SetStatus("Kaliv VR er ikke parret med en rig endnu.", true); return false; }
            if (string.IsNullOrWhiteSpace(Model)) { _panel.SetStatus("Vælg en model først.", true); return false; }
            if (_busy || _pendingConfirmation != null) return false;   // one turn at a time
            if (_voice != null && _voice.HasCapture) return false;     // a capture is open or awaiting SEND: that IS the turn
            return true;
        }

        /// <summary>Route and run one typed turn for the user message already in the conversation.</summary>
        private void RunTurn(string prompt)
        {
            var plan = KalivTurnPlan.For(ToolsMode, RagMode);
            // The tools endpoint takes the current message separately. Capture history now, while
            // the user message is still the last entry, so excludeLast drops IT and not the
            // assistant placeholder BeginTurn adds (Codex P2 on #2403: duplicate prompt).
            var toolsHistory = plan.Route == KalivTurnRoute.Tools ? _conversation.History(excludeLast: true) : null;
            BeginTurn(KalivTurnStatus.ForPlan(plan));

            switch (plan.Route)
            {
                case KalivTurnRoute.Tools:
                    // The current message goes separately; history is everything before it.
                    StartCoroutine(_client.ToolsChatStream(BaseUrl, Token, prompt, Model,
                        _conversation.ConversationId, toolsHistory, plan.ToolsWithRag,
                        RagSource, OnPhase, OnToolResult, OnStopped, OnFailed, RegisterCancel));
                    break;

                case KalivTurnRoute.Rag:
                    StartCoroutine(_client.RagChatStream(BaseUrl, Token, prompt, Model, RagSource,
                        names => { _live.Sources.Clear(); _live.Sources.AddRange(names); _panel.MarkTranscriptDirty(); },
                        OnDelta, OnPhase, OnDone, OnStopped, OnFailed, RegisterCancel));
                    break;

                default:
                    StartCoroutine(_client.ChatStream(BaseUrl, Token, Model, _conversation.History(),
                        OnDelta, OnPhase, OnDone, OnStopped, OnFailed, RegisterCancel));
                    break;
            }
        }

        private void BeginTurn(string status)
        {
            _busy = true;
            _live = _conversation.Add(new KalivMessage("assistant", ""));
            _panel.SetLiveSuffix(" …");   // Arial has …; it has no block glyph
            _panel.SetComposerBusy(true);
            _panel.SetStopAvailable(true);
            _panel.SetRetryAvailable(false);
            _panel.SetStatus(status, false);
        }

        private void RegisterCancel(Action cancel) => _cancel = cancel;

        private void OnDelta(string delta)
        {
            if (_live == null) return;
            _live.Text += delta;
            _panel.MarkTranscriptDirty();
        }

        private void OnPhase(string phase)
        {
            string text = KalivTurnStatus.ForPhase(phase);
            if (text != null) _panel.SetStatus(text, false);
        }

        private void OnDone() => FinishTurn(TurnEnd.Completed, null);
        private void OnStopped() => FinishTurn(TurnEnd.Stopped, null);
        private void OnFailed(string error)
        {
            FinishTurn(TurnEnd.Failed, error);
            // No HTTP answer at all mid-conversation: the rig may have moved. PRØV IGEN then
            // goes to the new address.
            if (error != null && error.Contains("(0)")) Relocate();
        }

        public void StopGeneration()
        {
            if (!_busy) return;
            _voice.StopSpeaking();
            _cancel?.Invoke();
        }

        private enum TurnEnd { Completed, Stopped, Failed }

        /// <summary>
        /// One exit for every way a turn can end.
        ///
        /// * Completed: the answer stays and becomes history.
        /// * Stopped: what arrived stays — the user read those words, and a follow-up that
        ///   silently dropped them would make the model look amnesiac about its own sentence.
        /// * Failed: an error bubble, shown but never sent as history (Android's Msg.error),
        ///   and PRØV IGEN appears.
        /// </summary>
        private void FinishTurn(TurnEnd end, string error)
        {
            if (!_busy) return;
            _busy = false;
            _cancel = null;
            _panel.SetLiveSuffix(null);
            _panel.SetStopAvailable(false);
            _panel.SetComposerBusy(false);

            var live = _live;
            _live = null;

            if (live != null)
            {
                live.Text = (live.Text ?? "").Trim();
                switch (end)
                {
                    case TurnEnd.Failed:
                        if (live.Text.Length == 0) { live.Text = Friendly(error); live.Error = true; }
                        else
                        {
                            // Partial content then failure: keep what arrived visibly, but as an
                            // error — a truncated answer must not be persisted as a finished one.
                            live.Text += "\n— " + Friendly(error);
                            live.Error = true;
                        }
                        break;
                    case TurnEnd.Stopped:
                        live.Stopped = true;
                        if (live.Text.Length == 0) { live.Text = "(stoppet før svaret begyndte)"; live.Error = true; }
                        break;
                    case TurnEnd.Completed:
                        if (live.Text.Length == 0) { live.Text = "(tomt svar fra modellen)"; live.Error = true; }
                        break;
                }
                _conversation.NotifyChanged();
            }

            _panel.SetStatus(end == TurnEnd.Failed ? Friendly(error)
                : end == TurnEnd.Stopped ? $"Stoppet · {Model}" : $"Rig · {Model}",
                end == TurnEnd.Failed);
            SaveConversation();
            UpdateRetry();
        }

        private void UpdateRetry() =>
            _panel.SetRetryAvailable(!_busy && _pendingConfirmation == null && _conversation.TryGetRetry(out _));

        private void SaveConversation()
        {
            try { _conversation.Save(ConversationPath); }
            catch (Exception e) { Debug.LogWarning("[KalivVR] kunne ikke gemme samtalen: " + e.Message); }
        }

        // =====================================================================================
        // Tools & confirmation
        // =====================================================================================

        private void OnToolResult(KalivToolTurn turn)
        {
            if (_live == null) return;
            _live.Tool = turn.ExecutedWrite ?? turn.Tool;
            if (turn.PersonName != null) _live.Person = turn.PersonName;
            _live.Sources.Clear();
            _live.Sources.AddRange(turn.Sources);

            if (turn.NeedsConfirmation)
            {
                // Nothing has run. Park the turn behind the card; the composer stays locked so
                // a new message cannot race the decision.
                _pendingConfirmation = turn;
                _live.Text = "Jeg vil gerne udføre en handling og venter på din bekræftelse.";
                _panel.MarkTranscriptDirty();
                _busy = false;
                _cancel = null;
                _panel.SetLiveSuffix(null);
                _panel.SetStopAvailable(false);
                _panel.SetStatus("Venter på din bekræftelse …", false);
                _panel.ShowConfirmation(turn);
                return;
            }

            _live.Text = turn.Answer ?? "";
            FinishTurn(TurnEnd.Completed, null);
        }

        /// <summary>
        /// Approve or deny the parked proposal. The rig may answer with ANOTHER proposal — an
        /// approved write can lead the model to propose the next one — which gets its own card.
        /// </summary>
        public void AnswerConfirmation(bool approve)
        {
            var turn = _pendingConfirmation;
            if (turn == null) return;
            // The single approval rule (KalivConfirmGate): open, not busy, not expired, every
            // page shown and fitted. The button already follows it; this holds for any caller
            // (ChatGPT P2, reviews 6146830432 and 6147107543).
            if (approve ? !_panel.ConfirmationApprovable : !_panel.ConfirmationDeniable) return;
            _panel.SetConfirmationBusy(true);
            _panel.SetStatus(approve ? "Udfører …" : "Afviser …", false);

            StartCoroutine(_client.ToolsConfirm(BaseUrl, Token, turn.ConfirmationId, approve,
                result =>
                {
                    _pendingConfirmation = null;
                    _panel.HideConfirmation();
                    _busy = true;   // re-enter the turn so FinishTurn stays the single exit
                    if (result.NeedsConfirmation)
                    {
                        OnToolResult(result);   // a chained proposal gets its own card
                        return;
                    }
                    if (_live != null)
                    {
                        _live.Tool = result.ExecutedWrite ?? result.Tool ?? turn.Tool;
                        _live.Text = string.IsNullOrWhiteSpace(result.Answer)
                            ? (result.Status == KalivToolTurn.StatusDenied ? "Handlingen blev afvist." : "Udført.")
                            : result.Answer;
                    }
                    FinishTurn(TurnEnd.Completed, null);
                },
                (outcome, error) =>
                {
                    // Close the card either way and never retry by ourselves. 409/410 and the
                    // request refusals mean nothing ran; a lost answer, a timeout or a 5xx means
                    // the action MAY have run, and the message says so (ChatGPT P2.8). The card
                    // is not re-offered: approving again could only meet a used confirmation.
                    _pendingConfirmation = null;
                    _panel.HideConfirmation();
                    _busy = true;
                    FinishTurn(TurnEnd.Failed, error);
                }));
        }

        // =====================================================================================
        // Voice
        // =====================================================================================

        /// <summary>Tap to talk; tap again to send. Talking over Kaliv stops her (barge-in).</summary>
        public void ToggleVoice()
        {
            // HasCapture, not IsRecording: at the 60 s cap the mic stops by itself, but the clip
            // is still waiting to be sent. The next tap must send it, not start over (Codex P2).
            if (_voice.NextTap == KalivVoiceTap.SendCapture)
            {
                byte[] wav = _voice.StopRecording(out string reason);
                if (wav == null) { _panel.SetStatus(reason, true); return; }
                SendVoice(wav);
                return;
            }

            if (!CanStartTurn()) return;

            // Say it BEFORE the user talks, not after: a fresh worker ships without ASR/TTS.
            string blocked = _caps.VoiceBlockedReason();
            if (blocked != null) { _panel.SetStatus(blocked, true); RefreshCapabilities(); return; }

            string err = _voice.StartRecording();
            if (err != null) { _panel.SetStatus(err, true); return; }
            _panel.SetStatus(KalivTurnStatus.Listening, false);
        }

        private void SendVoice(byte[] wav)
        {
            // A typed turn may have started while the mic was open; never run two at once.
            if (_busy || _pendingConfirmation != null)
            {
                _panel.SetStatus("Optagelsen blev ikke sendt — Kaliv er midt i et andet svar.", true);
                return;
            }

            // The current turn is the audio; history is everything before this placeholder.
            var heard = _conversation.Add(new KalivMessage("user", "…") { Spoken = true });
            BeginTurn(KalivTurnStatus.Hearing);
            _live.Spoken = true;
            _voice.BeginReply();

            StartCoroutine(_client.VoiceConverseStream(BaseUrl, Token, wav, Model, HistoryBefore(heard),
                transcript =>
                {
                    heard.Text = string.IsNullOrWhiteSpace(transcript) ? "(uhørligt)" : transcript;
                    _panel.SetStatus(KalivTurnStatus.Thinking, false);
                    _conversation.NotifyChanged();
                },
                chunk =>
                {
                    if (_live == null) return;
                    _live.Text = string.IsNullOrEmpty(_live.Text) ? chunk.Text : _live.Text + " " + chunk.Text;
                    _panel.MarkTranscriptDirty();
                    if (!_voice.EnqueueChunk(chunk.Index, chunk.AudioB64, chunk.UtteranceId, out string audioErr) &&
                        audioErr != null)
                        Debug.LogWarning("[KalivVR] lyd for sætning " + chunk.Index + " kunne ikke afspilles: " + audioErr);
                },
                OnPhase,
                (reply, model) =>
                {
                    // The full reply is authoritative over the joined sentences.
                    if (_live != null && !string.IsNullOrWhiteSpace(reply)) _live.Text = reply;
                    FinishTurn(TurnEnd.Completed, null);
                },
                () => { _voice.StopSpeaking(); FinishTurn(TurnEnd.Stopped, null); },
                error =>
                {
                    if (heard.Text == "…") { heard.Text = "(stemmebesked)"; }
                    // The rig's voice stack may have changed since we last asked.
                    RefreshCapabilities();
                    FinishTurn(TurnEnd.Failed, error);
                },
                RegisterCancel));
        }

        /// <summary>History up to (not including) the given message, bounded like every other path.</summary>
        private List<(string role, string content)> HistoryBefore(KalivMessage stop)
        {
            var convo = new List<(string role, string content)>();
            foreach (var m in _conversation.Messages)
            {
                if (ReferenceEquals(m, stop)) break;
                if (m.Error || string.IsNullOrWhiteSpace(m.Text)) continue;
                if (m.Role != "user" && m.Role != "assistant") continue;
                convo.Add((m.Role, m.Text));
            }
            return KalivConversation.Trim(convo, KalivConversation.MaxHistoryMessages, KalivConversation.MaxHistoryChars);
        }

        private void ReportBodySpeech(string utteranceId, string ev)
        {
            if (!_bodySpeechReporting || !Paired) return;
            StartCoroutine(_client.ReportBodySpeech(BaseUrl, Token, utteranceId, ev,
                ok => { if (!ok) _bodySpeechReporting = false; }));
        }

        // =====================================================================================
        // Media
        // =====================================================================================

        /// <summary>MEDIER opens on the source used last: the rig's gallery or the Stash library.</summary>
        public void OpenMediaBrowser()
        {
            _panel.ShowMediaBrowser(true);
            if (_stashSource) MediaShowStash();
            else MediaShowRig();
        }

        /// <summary>STASH on the pairing screen: straight to the Stash library, no rig needed.</summary>
        public void OpenStash()
        {
            _panel.ShowMediaBrowser(true);
            MediaShowStash();
        }

        public void MediaShowRig()
        {
            LeaveStash();   // late Stash replies and thumbnails must not reach the rig list
            ReleaseRigThumbs();
            PlayerPrefs.SetInt(MediaSourceKey, 0);
            _panel.SetMediaSource(false);
            _mediaItems.Clear();
            _mediaCursor = null;
            _panel.SetMediaItems(_mediaItems, false);
            if (!Paired) { _panel.SetMediaStatus("Riggen er ikke parret — STASH virker uden den.", true); return; }
            _panel.SetMediaStatus("Henter medier fra riggen …", false);
            LoadMediaPage(null);
        }

        public void MediaNextPage()
        {
            if (_stashSource) { StashPageStep(+1); return; }
            if (_mediaCursor != null) LoadMediaPage(_mediaCursor);
        }

        public void MediaPrevPage()
        {
            if (_stashSource) StashPageStep(-1);
        }

        /// <summary>The list scrolled near its end: fetch the next batch (Stash only; the rig pages).</summary>
        public void MediaNeedMore()
        {
            if (_stashSource) StashLoadMore();
        }

        /// <summary>Timeline click or scrub.</summary>
        public void MediaSeekFraction(float fraction01)
        {
            if (!_mediaOpen || _showingImage) return;
            _renderEngine.SeekMedia(Mathf.Clamp01(fraction01));
        }

        // The rig gallery's own generation, symmetric to the Stash one (ChatGPT review
        // 6137615797 on #2403): MediaShowStash bumps it, so a late rig reply cannot overwrite
        // the Stash list or status, and a newer rig page supersedes an older one.
        private bool RigMediaCurrent(int epoch) => _gen.RigCurrent(epoch);

        private void LoadMediaPage(string cursor)
        {
            int epoch = _gen.BeginRigPage();
            StartCoroutine(_client.MediaPage(BaseUrl, Token, cursor,
                page =>
                {
                    if (!RigMediaCurrent(epoch)) return;   // left the rig, or a newer page won
                    ReleaseRigThumbs();   // the previous page's thumbnails are destroyed, not leaked
                    _mediaItems.Clear();
                    _mediaItems.AddRange(page.Items);
                    _mediaCursor = page.NextCursor;
                    _panel.SetMediaItems(_mediaItems, _mediaCursor != null);
                    string skipped = page.Skipped > 0 ? $" ({page.Skipped} ugyldige sprunget over)" : "";
                    _panel.SetMediaStatus(page.Items.Count == 0
                        ? "Riggen har ingen medier endnu." + skipped
                        : $"{page.Items.Count} medier{skipped}. Vælg et for at afspille.", false);
                    RigThumbs(page.Items, epoch);   // throttled, owned and budgeted (Claude C8/C9)
                },
                (status, error) =>
                {
                    if (!RigMediaCurrent(epoch)) return;
                    _panel.SetMediaStatus(status == 404
                        ? "Riggen har ikke mediebiblioteket endnu. Kontrakten (kaliv-media-gallery/v1) er aftalt, " +
                          "men backend serverer den ikke — Kaliv VR er klar, når riggen er."
                        : Friendly(error), true);
                }));
        }

        public void PlayMedia(KalivMediaItem item)
        {
            if (item == null) return;
            if (item.Kind == KalivMediaKind.Image) { ShowImage(item); return; }
            string hint = item.FormatHint;
            if (hint == null)
            {
                _panel.SetMediaStatus($"Formatet ({item.Projection} / {item.Stereo}) kan afspilningsmotoren ikke vise.", true);
                return;
            }

            _cancelDownload?.Invoke();
            int ticket = _gen.BeginPlayback();   // a newer selection or leaving supersedes this one
            StartCoroutine(_client.MediaDownload(BaseUrl, Token, item,
                p => { if (_gen.PlaybackCurrent(ticket)) _panel.SetMediaStatus($"Henter video … {Mathf.RoundToInt(p * 100)} %", false); },
                path =>
                {
                    if (!_gen.PlaybackCurrent(ticket)) return;   // TILBAGE, LUK, source switch or a new pick
                    _cancelDownload = null;
                    _panel.ShowMediaBrowser(false);   // programmatic hide: playback replaces the browser
                    _mediaFormatIndex = Array.IndexOf(SkyPlayerFormats, hint);
                    _renderEngine.OpenMedia("file://" + path, hint);
                    _renderEngine.SetMediaScreenAsGazeTarget(true);
                    _mediaOpen = true;
                    _panel.ShowTransport(true);
                    ApplyKey();
                    UpdateTransport();
                },
                error => { if (!_gen.PlaybackCurrent(ticket)) return; _cancelDownload = null; _panel.SetMediaStatus(error, true); },
                cancel => _cancelDownload = cancel));
        }

        /// <summary>SkyPlayer-Engine's own format cycle (VrProjection.Cycle), for the FORMAT button.</summary>
        private static readonly string[] SkyPlayerFormats =
            { "FLAT", "SBS_3D", "VR180_MONO", "VR180_SBS", "VR360_MONO", "VR360_SBS", "OU_TB" };

        public void MediaTogglePlay() { _renderEngine.ToggleMediaPlayback(); UpdateTransport(); }
        public void MediaSeek(double seconds) { _renderEngine.SeekMediaRelative(seconds); UpdateTransport(); }
        public void MediaRecenter() => _renderEngine.RecenterMedia();

        public void MediaCycleFormat()
        {
            _mediaFormatIndex = (_mediaFormatIndex + 1 + SkyPlayerFormats.Length) % SkyPlayerFormats.Length;
            _renderEngine.SetMediaFormat(SkyPlayerFormats[_mediaFormatIndex]);
            ApplyKey();   // the key only acts on 180/360, so a format change re-decides it
            UpdateTransport();
        }

        /// <summary>
        /// LUK on the transport strip: back to the list you picked from, on the same page —
        /// as in SkyPlayer — not all the way out to the first screen.
        /// </summary>
        public void CloseMediaToBrowser()
        {
            CloseMedia();
            _panel.ShowMediaBrowser(true);
            _panel.SetMediaStatus("Vælg en ny video — eller LUK for at gå tilbage.", false);
        }

        /// <summary>
        /// TILBAGE in the media browser (user navigation): a download still in flight must not
        /// open playback afterwards (ChatGPT P2.3). Distinct from the programmatic hide that a
        /// SUCCESSFUL playback does, which goes straight to the panel.
        /// </summary>
        public void MediaBrowserBack()
        {
            _gen.CancelPlayback();
            _cancelDownload?.Invoke();
            _cancelDownload = null;
            _panel.ShowMediaBrowser(false);
        }

        public void CloseMedia()
        {
            _resumeTarget = 0;
            _gen.CancelPlayback();
            _cancelDownload?.Invoke();
            _cancelDownload = null;
            StashReportProgress(finished: false);   // remember where a Stash scene was left
            _stashPlaying = null;
            RememberZoom();
            _renderEngine.StopMedia();
            _renderEngine.SetMediaScreenAsGazeTarget(false);
            _images?.Hide();
            if (_showingImage) _renderEngine.SetScreenTarget(_panel.PanelTransform);   // "screen" is the panel again
            _showingImage = false;
            _mediaOpen = false;
            _panel.ShowTransport(false);
        }

        private const string ZoomKey = "kaliv.vr.media.zoom";

        /// <summary>
        /// The zoom you leave a 180°/360° video at is where the next one starts (Anders: the
        /// default felt too zoomed in). Only immersive video counts — a flat screen's distance
        /// is a different thing.
        /// </summary>
        private void RememberZoom()
        {
            if (!_mediaOpen || _showingImage || !_renderEngine.MediaIsImmersive) return;
            float z = Mathf.Clamp01(_renderEngine.MediaZoom01);
            _renderEngine.MediaStartZoom = z;
            PlayerPrefs.SetFloat(ZoomKey, z);
            PlayerPrefs.Save();
        }

        /// <summary>
        /// AFSLUT: stop playback (which sends the Stash resume point), give that request a
        /// moment to leave the headset, then quit back to Quest Home.
        /// </summary>
        public void QuitApp()
        {
            StartCoroutine(QuitRoutine());
        }

        private IEnumerator QuitRoutine()
        {
            if (_mediaOpen) CloseMedia();
            PlayerPrefs.Save();
            yield return new WaitForSecondsRealtime(0.6f);
            Application.Quit();
        }

        private KalivImageViewer _images;
        private bool _showingImage;

        /// <summary>
        /// A still image: fetched like a video (Bearer header, local cache), then shown on a
        /// floating plane. Stereo photos show one eye's half so they read as one picture.
        /// </summary>
        private void ShowImage(KalivMediaItem item)
        {
            // Too large to ever be shown: do not download it either.
            if (item.SizeBytes > KalivStash.ViewerMaxFileBytes)
            {
                _panel.SetMediaStatus($"Billedfilen er for stor til headsettet ({item.SizeBytes / (1024 * 1024)} MiB).", true);
                return;
            }
            _cancelDownload?.Invoke();
            int ticket = _gen.BeginPlayback();
            StartCoroutine(_client.MediaDownload(BaseUrl, Token, item,
                p => { if (_gen.PlaybackCurrent(ticket)) _panel.SetMediaStatus($"Henter billede … {Mathf.RoundToInt(p * 100)} %", false); },
                path =>
                {
                    if (!_gen.PlaybackCurrent(ticket)) return;
                    _cancelDownload = null;
                    // Size on disk, then the header's real dimensions, then the limits — all
                    // before anything is decoded; the rig's own width/height are not trusted.
                    string refused = KalivStash.TryReadViewerImage(path, item.MimeType, out byte[] bytes,
                                                                  out int iw, out int ih);
                    if (refused != null) { _panel.SetMediaStatus(refused, true); return; }

                    var tex = new Texture2D(2, 2, TextureFormat.RGBA32, false);
                    if (!tex.LoadImage(bytes, true))
                    {
                        Destroy(tex);
                        // WebP is in the contract, but Unity's decoder only reads PNG and JPEG.
                        _panel.SetMediaStatus(item.MimeType == "image/webp"
                            ? "WebP-billeder kan Unity ikke afkode på headsettet — kun PNG og JPEG."
                            : "Billedet kunne ikke afkodes.", true);
                        return;
                    }

                    if (_images == null)
                    {
                        _images = KalivImageViewer.Create(_renderEngine.MediaRoot);
                        // Into the media layer, so the composition's camera setup draws it.
                        _renderEngine.AttachMedia(_images.gameObject);
                    }
                    _renderEngine.StopMedia();
                    _images.Show(tex, item.Stereo, _camera);
                    _renderEngine.SetScreenTarget(_images.transform);   // Kaliv can look at it
                    _showingImage = true;
                    _mediaOpen = true;
                    _panel.ShowMediaBrowser(false);
                    _panel.ShowTransport(true);
                    _panel.SetTransportInfo($"BILLEDE\n{iw}×{ih}", false);
                },
                error => { if (!_gen.PlaybackCurrent(ticket)) return; _cancelDownload = null; _panel.SetMediaStatus(error, true); },
                cancel => _cancelDownload = cancel));
        }

        private void OnMediaEnded()
        {
            StashReportProgress(finished: true);
            UpdateTransport();
        }

        private void UpdateTransport()
        {
            if (!_mediaOpen || _showingImage) return;
            string fmt = _renderEngine.MediaFormatLabel;
            string time = "";   // the timeline row shows it now
            if (!_scrubbing) _panel.SetTimeline(_renderEngine.MediaTime, _renderEngine.MediaLength);
            // The panel (and its status line) is hidden during playback, so the strip says what plays.
            string title = _stashPlaying?.Title ?? "";
            if (title.Length > 26) title = title.Substring(0, 25) + "…";
            string head = title.Length > 0 ? title + "\n" : "";
            _panel.SetTransportInfo($"{head}{fmt}  {time}", _renderEngine.MediaPlaying);
        }

        private float _transportTick;

        /// <summary>
        /// Headset taken off, system sleep or the app sent to the background. An open mic
        /// capture is cancelled, never kept: whatever the microphone picks up while nobody is
        /// wearing the headset must not be sent to the rig on the next tap. Kaliv stops
        /// speaking, and a playing Stash scene's resume point is saved now, not up to 15 s late.
        /// </summary>
        private void OnApplicationPause(bool paused)
        {
            if (!paused) return;
            if (_voice != null && _voice.DiscardForPause())
                _panel?.SetStatus("Optagelsen blev kasseret, da headsettet gik i pause.", false);
            _voice?.StopSpeaking();
            StashReportProgress(finished: false);
        }

        private void Update()
        {
            // The talk button shows level and elapsed time while recording.
            if (_voice != null)
                _panel?.SetVoiceState(_voice.HasCapture, _voice.Level, _voice.RecordedSeconds,
                    !_busy && _pendingConfirmation == null && Paired);

            if (_mediaOpen)
            {
                if (!_showingImage) MediaSticks();
                if ((_transportTick -= Time.unscaledDeltaTime) <= 0f)
                {
                    _transportTick = 0.25f;
                    UpdateTransport();
                }
                StashProgressTick();
            }
        }


        /// <summary>
        /// Joysticks while a video is open — the same mapping as SkyPlayer, so the two apps on
        /// the same engine feel the same: right ↑/↓ zoom, right ←/→ skip 10 s, left stick pans.
        /// The skip is a flick, latched until the stick returns to centre, so holding it does
        /// not machine-gun through the video.
        /// </summary>
        private void MediaSticks()
        {
            Vector2 right = Stick(UnityEngine.XR.XRNode.RightHand);
            Vector2 left = Stick(UnityEngine.XR.XRNode.LeftHand);
            float dt = Time.unscaledDeltaTime;

            // Exactly SkyPlayer's mapping (Anders, 15 Nov). RIGHT stick: up/down zoom,
            // sideways scrub — gliding, 45 s of video per second at full deflection.
            if (Mathf.Abs(right.y) > 0.15f && Mathf.Abs(right.y) >= Mathf.Abs(right.x))
                _renderEngine.AdjustMediaZoom(right.y * dt);

            if (Mathf.Abs(right.x) > 0.2f && Mathf.Abs(right.x) > Mathf.Abs(right.y))
            {
                if (!_scrubbing) { _scrubbing = true; _scrubSec = _renderEngine.MediaTime; _scrubThrottle = 1f; }
                _scrubSec += right.x * ScrubRate * dt;
                double dur = _renderEngine.MediaLength;
                _scrubSec = dur > 0 ? Math.Max(0, Math.Min(dur - 1, _scrubSec)) : Math.Max(0, _scrubSec);
                _panel.SetTimeline(_scrubSec, dur);   // the timeline follows the scrub at once
                if ((_scrubThrottle += dt) >= 0.12f) { _scrubThrottle = 0f; ScrubTo(_scrubSec); }
            }
            else if (_scrubbing)
            {
                _scrubbing = false;
                ScrubTo(_scrubSec);   // final, exact
            }

            // LEFT stick: POV, at SkyPlayer's speeds (11°/s sideways, 10°/s up/down).
            float yaw = Mathf.Abs(left.x) > 0.2f ? left.x * 11f * dt : 0f;
            float pitch = Mathf.Abs(left.y) > 0.2f ? -left.y * 10f * dt : 0f;
            if (yaw != 0f || pitch != 0f) _renderEngine.PanMedia(yaw, pitch);

            GripDrag();

            // B/Y: the video's POV back to where you look now (head pitch and roll too, so it
            // works lying down) — and the controls with it. Same buttons as SkyPlayer.
            bool recenter = Button(UnityEngine.XR.XRNode.RightHand, UnityEngine.XR.CommonUsages.secondaryButton) ||
                            Button(UnityEngine.XR.XRNode.LeftHand, UnityEngine.XR.CommonUsages.secondaryButton);
            if (recenter && !_prevMediaRecenter) _renderEngine.RecenterMedia();
            _prevMediaRecenter = recenter;
        }

        private const float ScrubRate = 45f;   // SkyPlayer's: seconds of video per second at full deflection
        private bool _scrubbing;
        private double _scrubSec;
        private float _scrubThrottle;

        private void ScrubTo(double seconds)
        {
            double delta = seconds - _renderEngine.MediaTime;
            if (Math.Abs(delta) > 0.25) _renderEngine.SeekMediaRelative(delta);
        }

        private bool _prevMediaRecenter;
        private bool _dragging;
        private Quaternion _lastCtrlRot;

        /// <summary>
        /// Grab the picture: hold a grip and turn the controller, and the video's POV follows —
        /// SkyPlayer's drag, measured in the head's frame so it feels the same sitting or lying.
        /// </summary>
        private void GripDrag()
        {
            bool grip = false;
            Quaternion rot = Quaternion.identity;
            foreach (var node in new[] { UnityEngine.XR.XRNode.RightHand, UnityEngine.XR.XRNode.LeftHand })
            {
                var dev = UnityEngine.XR.InputDevices.GetDeviceAtXRNode(node);
                if (dev.isValid &&
                    dev.TryGetFeatureValue(UnityEngine.XR.CommonUsages.gripButton, out bool g) && g &&
                    dev.TryGetFeatureValue(UnityEngine.XR.CommonUsages.deviceRotation, out Quaternion r))
                { grip = true; rot = r; break; }
            }
            if (!grip || _camera == null) { _dragging = false; return; }
            if (!_dragging) { _dragging = true; _lastCtrlRot = rot; return; }

            // deviceRotation is tracking-space; the camera's localRotation is in the same space.
            Quaternion inv = Quaternion.Inverse(_camera.transform.localRotation);
            Vector3 e0 = (inv * _lastCtrlRot).eulerAngles;
            Vector3 e1 = (inv * rot).eulerAngles;
            float dy = Mathf.DeltaAngle(e0.y, e1.y);
            float dp = Mathf.DeltaAngle(e0.x, e1.x);
            float yaw = Mathf.Abs(dy) > 0.08f ? dy * 0.45f : 0f;
            float pitch = Mathf.Abs(dp) > 0.08f ? dp * 0.45f : 0f;
            if (yaw != 0f || pitch != 0f) _renderEngine.PanMedia(yaw, pitch);
            _lastCtrlRot = rot;
        }

        private static bool Button(UnityEngine.XR.XRNode node, UnityEngine.XR.InputFeatureUsage<bool> usage)
        {
            var d = UnityEngine.XR.InputDevices.GetDeviceAtXRNode(node);
            return d.isValid && d.TryGetFeatureValue(usage, out bool v) && v;
        }

        private static Vector2 Stick(UnityEngine.XR.XRNode node)
        {
            var d = UnityEngine.XR.InputDevices.GetDeviceAtXRNode(node);
            return d.isValid && d.TryGetFeatureValue(UnityEngine.XR.CommonUsages.primary2DAxis, out Vector2 v)
                ? v : Vector2.zero;
        }

        private static string Clock(double seconds)
        {
            var t = TimeSpan.FromSeconds(Math.Max(0, seconds));
            return t.TotalHours >= 1 ? t.ToString(@"h\:mm\:ss") : t.ToString(@"m\:ss");
        }

        // =====================================================================================
        // Body & rig
        // =====================================================================================

        public void RefreshBody() => _renderEngine?.RefreshBody();

        /// <summary>CENTRER: Kaliv and the panel both come back in front of you.</summary>
        public void RecenterBody()
        {
            _renderEngine?.RecenterPresence();
            _panel?.PlaceInFront();
        }

        public void ForgetRig()
        {
            StopGeneration();
            _voice.CancelRecording();
            _voice.StopSpeaking();
            _cancelPull?.Invoke();
            _cancelPull = null;
            CloseMedia();
            ModelRigVrClient.PurgeMediaCache();   // a forgotten pairing leaves no cached media behind
            ReleaseRigThumbs();
            _pendingConfirmation = null;
            _panel.HideConfirmation();
            _pairing.Advance();   // late answers from this pairing must not touch the next one
            ++_rigEpoch;
            _gen.PairingChanged();   // and neither may its gallery pages, thumbnails or downloads
            _mediaItems.Clear();
            _mediaCursor = null;
            if (!_gen.StashActive) _panel.SetMediaItems(_mediaItems, false);

            BaseUrl = "";
            Token = "";
            Model = "";
            _conversation.Clear();
            SaveConversation();
            PlayerPrefs.DeleteKey(BaseUrlKey);
            PlayerPrefs.DeleteKey(TokenKey);
            PlayerPrefs.DeleteKey(ModelKey);
            PlayerPrefs.DeleteKey(DeviceIdKey);
            DeviceId = null;
            PlayerPrefs.Save();

            _renderEngine?.Disconnect();
            _panel.SetPaired(false);
            _panel.SetStatus("Rig glemt. Par Kaliv VR igen.", false);
        }

        private static string Friendly(string error)
        {
            if (string.IsNullOrWhiteSpace(error)) return "Ukendt forbindelsesfejl.";
            if (error.Contains("(401)")) return "Adgangen er udløbet eller tilbagekaldt. Par enheden igen.";
            if (error.Contains("(429)")) return "For mange forsøg. Vent lidt og prøv igen.";
            if (error.Contains("(502)") || error.Contains("(503)"))
                return "Riggen svarer, men en underliggende tjeneste er ikke klar.";
            if (error.Contains("(0)")) return "Riggen kunne ikke nås. Er headsettet på samme netværk?";
            return error;
        }
    }
}
