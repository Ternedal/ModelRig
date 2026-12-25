using System;
using System.Collections.Generic;
using System.Text;
using UnityEngine;
using UnityEngine.UI;

namespace Kaliv.VR
{
    /// <summary>
    /// Code-driven world-space UI in the shared Kaliv dark/gold design language.
    ///
    /// The panel shows state; it does not own it. The conversation lives in
    /// KalivConversation, turn logic in KalivVrApp. That split is why the transcript is
    /// re-rendered from the conversation rather than appended to: retry, history restore and
    /// error bubbles all change what is on screen, and a panel that kept its own copy of the
    /// text would drift from what is actually sent to the rig.
    /// </summary>
    public sealed class KalivVrPanel : MonoBehaviour
    {
        // Kaliv VR design package v2.1 (vr/Design/docs/design-tokens.json): deep night blue,
        // electric-blue glow, gold ankh. Elevated/Border are steps between the token surfaces.
        private static readonly Color CanvasBg = Hex("#061326");     // background
        private static readonly Color Surface = Hex("#0A2038");      // surface
        private static readonly Color Elevated = Hex("#0F2C4C");
        private static readonly Color Border = Hex("#1B4A72");
        private static readonly Color TextMain = Hex("#F4F8FF");     // text
        private static readonly Color Muted = Hex("#A8C5D8");        // muted
        private static readonly Color Accent = Hex("#F4B544");       // gold
        private static readonly Color Glow = Hex("#20B9FF");         // electric blue
        private static readonly Color Highlight = Hex("#65E5FF");    // cyan highlight
        private static readonly Color Danger = Hex("#D9665A");
        private static readonly Color Ok = Hex("#65E5FF");
        private static readonly Color OnAccent = Hex("#1A1204");

        private const string AccentHex = "#F4B544";
        private const string MutedHex = "#A8C5D8";
        private const string DangerHex = "#D9665A";
        private const string OkHex = "#65E5FF";

        /// <summary>Characters of transcript kept in the Text component. Older text scrolls off the top.</summary>
        private const int TranscriptWindow = 3200;

        private KalivVrApp _app;
        private Canvas _canvas;
        private GameObject _pairGroup;
        private GameObject _chatGroup;

        private InputField _url;
        private InputField _code;
        private InputField _prompt;
        private Text _status;
        private Text _transcript;
        private Text _modelLabel;
        private Text _bodyStatus;
        private Button _pairButton;
        private Button _sendButton;
        private Button _stopButton;
        private Button _retryButton;
        private Button _talkButton;
        private Text _talkLabel;
        private Image _talkImage;
        private Text _ragLabel;
        private Image _ragImage;
        private Text _toolsLabel;
        private Image _toolsImage;

        private KalivConversation _conversation;
        private bool _transcriptDirty;
        private string _liveSuffix;          // e.g. "▌" while streaming

        private readonly List<string> _models = new();
        private int _modelIndex;

        // Confirmation card
        private GameObject _confirmGroup;
        private Text _confirmPageLabel;
        private Button _confirmPrev, _confirmNext;
        private readonly KalivConfirmGate _confirmGate = new KalivConfirmGate();
        private KalivConfirmPages _confirmPages => _confirmGate.Pages;
        private string _confirmHeader;
        private const float ConfirmBodyHeight = 190f;
        private Text _confirmTitle;
        private Text _confirmBody;
        private Text _confirmExpiry;
        private Button _approveButton;
        private Button _denyButton;
        private float _confirmDeadline;

        // Media browser + transport
        private GameObject _mediaGroup;
        private Text _mediaStatus;
        private readonly List<MediaRow> _mediaRows = new();
        private Text _mediaPosition;
        private Text _mediaEmpty;
        private const int MediaRowCount = 4;
        private const float ThumbW = 156f, ThumbH = 88f;                 // 16:9
        // Label fills from just right of the thumbnail to the row's right edge (-540..540).
        private const float LabelWithThumbX = (-540f + 8f + ThumbW + 20f + 530f) * 0.5f;
        private const float LabelWithThumbW = 530f - (-540f + 8f + ThumbW + 20f);
        private Button _mediaMore;
        private GameObject _transportGroup;
        private Text _transportInfo;
        private Text _transportPlay;

        // Keyboard
        private GameObject _keyboardGroup;
        private Text _kbTitle;
        private Text _kbPreview;
        private readonly List<Button[]> _kbRows = new();
        private Text _kbShiftLabel;
        private Text _kbLayerLabel;
        private Text _kbOkLabel;
        private KalivKeyboardModel _kb;
        private InputField _kbTarget;
        private bool _keyboardOpen;

        private sealed class MediaRow
        {
            public GameObject Root;
            public Text Label;
            public RawImage Thumb;
            public MediaRowData Data;
        }

        /// <summary>One line in the media browser: a rig item, a Stash scene, or a studio/tag to pick.</summary>
        public sealed class MediaRowData
        {
            /// <summary>Thumbnails are matched to rows by this key; null = no thumbnail.</summary>
            public string Key;
            public string Label;
            public Action OnClick;
        }

        // Media source tabs and the Stash controls
        private Image _srcRigImage, _srcStashImage;
        private GameObject _stashControls;
        private Text _stashOrderLabel, _stashStudioLabel, _stashTagLabel, _stashQueryLabel;
        private Button _mediaPrev;

        // AR key strip under the transport
        private GameObject _keyGroup;
        private Text _rumLabel, _keyModeLabel, _keyValueLabel, _holeLabel, _pipetLabel;
        private Image _rumImage;

        public Transform PanelTransform => _canvas != null ? _canvas.transform : transform;

        public static KalivVrPanel Create(Camera camera, KalivVrApp app, Transform persistentParent)
        {
            var go = new GameObject("KalivVrPanel");
            if (persistentParent != null) go.transform.SetParent(persistentParent, false);
            else DontDestroyOnLoad(go);

            var panel = go.AddComponent<KalivVrPanel>();
            panel._app = app;
            panel.Build(camera);
            return panel;
        }

        // =====================================================================================
        // Layout
        // =====================================================================================

        private void Build(Camera camera)
        {
            var canvasGo = new GameObject("KalivVR.Canvas", typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
            canvasGo.transform.SetParent(transform, false);
            _canvas = canvasGo.GetComponent<Canvas>();
            _canvas.renderMode = RenderMode.WorldSpace;
            _canvas.worldCamera = camera;
            // Text is rasterised at fontSize × this. At 1 (the default) a world-space panel's
            // text is drawn from a tiny glyph atlas and reads soft in the headset; 3 is crisp.
            canvasGo.GetComponent<CanvasScaler>().dynamicPixelsPerUnit = 3f;
            var rt = (RectTransform)_canvas.transform;
            rt.sizeDelta = new Vector2(1200, 760);
            rt.localScale = Vector3.one * 0.00155f;
            // NOT placed here. At this point the headset has usually not delivered a head pose
            // yet, so the camera sits at the floor-level origin and a panel placed "in front"
            // of it lands low and tilted up — exactly what the first headset test showed. The
            // panel waits for tracking in LateUpdate (WaitForTrackingThenPlace).
            _camera = camera;
            _placeAfter = Time.realtimeSinceStartup + PlaceFallbackSeconds;

            var bg = AddImage(_canvas.transform, "Background", new Vector2(1200, 760), Vector2.zero, CanvasBg);
            bg.sprite = Rounded(22);
            bg.transform.SetAsFirstSibling();
            DecorateBackground(bg);

            // Header: the gold ankh, then KALIV / VR — design v2.1's brand mark.
            var ankhTex = Resources.Load<Texture2D>("Branding/ankh");
            if (ankhTex != null)
            {
                var ankhGo = new GameObject("Ankh", typeof(RawImage));
                ankhGo.transform.SetParent(bg.transform, false);
                var ankh = ankhGo.GetComponent<RawImage>();
                ankh.texture = ankhTex;
                ankh.raycastTarget = false;
                ankh.rectTransform.sizeDelta = new Vector2(78, 78);
                ankh.rectTransform.anchoredPosition = new Vector2(-545, 315);
                _brand.Add(ankhGo);
            }

            var brand = AddText(_canvas.transform, "KALIV", 18, Accent, TextAnchor.MiddleLeft,
                new Vector2(1020, 42), new Vector2(60, 337), FontStyle.Bold);
            var vr = AddText(_canvas.transform, "VR", 38, TextMain, TextAnchor.MiddleLeft,
                new Vector2(1020, 52), new Vector2(60, 292));
            _status = AddText(_canvas.transform, "Ikke forbundet", 17, Muted, TextAnchor.MiddleRight,
                new Vector2(640, 42), new Vector2(250, 337));
            // The panel's frame: hidden while a video plays, so nothing stands between you and it.
            _chrome.Add(bg.gameObject);
            _chrome.Add(brand.gameObject);
            _chrome.Add(vr.gameObject);
            _chrome.Add(_status.gameObject);
            // The header steps aside for the media browser, whose own top row (title, RIG/STASH)
            // sits exactly where KALIV/VR and the status line are — the first headset look
            // showed them drawn over each other.
            _brand.Add(brand.gameObject);
            _brand.Add(vr.gameObject);
            _brand.Add(_status.gameObject);

            BuildPairGroup();
            BuildChatGroup();
            BuildConfirmCard();
            BuildMediaBrowser();
            BuildTransport();
            BuildRigOverlay();
            BuildKeyboard();

            // Every text field in the panel opens the in-headset keyboard instead of waiting for
            // a system keyboard that Quest will not show for this app.
            KalivVrPointer.InputFieldHandler = OpenKeyboard;

            SetPaired(false);
        }

        private void OnDestroy()
        {
            if (KalivVrPointer.InputFieldHandler == (Func<InputField, bool>)OpenKeyboard)
                KalivVrPointer.InputFieldHandler = null;
        }

        private void BuildKeyboard()
        {
            _keyboardGroup = Group("Keyboard", _canvas.transform);
            AddImage(_keyboardGroup.transform, "Backdrop", new Vector2(1200, 760), Vector2.zero, CanvasBg);
            _kbTitle = AddText(_keyboardGroup.transform, "", 16, Accent, TextAnchor.MiddleLeft,
                new Vector2(1080, 36), new Vector2(0, 322), FontStyle.Bold);
            var previewBg = AddImage(_keyboardGroup.transform, "Preview", new Vector2(1092, 74), new Vector2(0, 262), Elevated);
            var outline = previewBg.gameObject.AddComponent<Outline>();
            outline.effectColor = Border;
            outline.effectDistance = new Vector2(1.5f, -1.5f);
            previewBg.gameObject.AddComponent<RectMask2D>();
            _kbPreview = AddText(previewBg.transform, "", 22, TextMain, TextAnchor.MiddleRight,
                new Vector2(1060, 64), Vector2.zero);
            _kbPreview.horizontalOverflow = HorizontalWrapMode.Overflow;

            const float keyW = 92f, keyH = 78f, gap = 8f;
            int perRow = KalivKeyboardModel.MaxKeysPerRow;
            for (int r = 0; r < KalivKeyboardModel.Rows; r++)
            {
                var row = new Button[perRow];
                float y = 160f - r * (keyH + gap);
                for (int c = 0; c < perRow; c++)
                {
                    int rr = r, cc = c;
                    row[c] = AddButton(_keyboardGroup.transform, "", new Vector2(keyW, keyH), new Vector2(0, y),
                        Surface, () => PressKey(rr, cc));
                    row[c].GetComponentInChildren<Text>().fontSize = 24;
                }
                _kbRows.Add(row);
            }

            float by = 160f - KalivKeyboardModel.Rows * (keyH + gap);
            var shift = AddButton(_keyboardGroup.transform, KalivKeyboardModel.Shift, new Vector2(130, keyH), new Vector2(-480, by),
                Elevated, () => PressNamed(KalivKeyboardModel.Shift));
            _kbShiftLabel = shift.GetComponentInChildren<Text>();
            var layer = AddButton(_keyboardGroup.transform, KalivKeyboardModel.ToSymbols, new Vector2(140, keyH), new Vector2(-340, by),
                Elevated, () => PressNamed(_kb != null && _kb.Current == KalivKeyboardModel.Layer.Symbols
                    ? KalivKeyboardModel.ToLetters : KalivKeyboardModel.ToSymbols));
            _kbLayerLabel = layer.GetComponentInChildren<Text>();
            AddButton(_keyboardGroup.transform, KalivKeyboardModel.Space, new Vector2(400, keyH), new Vector2(-55, by),
                Surface, () => PressNamed(KalivKeyboardModel.Space));
            AddButton(_keyboardGroup.transform, KalivKeyboardModel.Delete, new Vector2(150, keyH), new Vector2(230, by),
                Elevated, () => PressNamed(KalivKeyboardModel.Delete));
            AddButton(_keyboardGroup.transform, KalivKeyboardModel.Clear, new Vector2(130, keyH), new Vector2(380, by),
                Elevated, () => PressNamed(KalivKeyboardModel.Clear));
            AddButton(_keyboardGroup.transform, "LUK", new Vector2(110, keyH), new Vector2(505, by),
                Danger, () => CloseKeyboard(false));

            var ok = AddButton(_keyboardGroup.transform, "OK", new Vector2(360, 64), new Vector2(0, by - 90),
                Accent, () => CloseKeyboard(true));
            _kbOkLabel = ok.GetComponentInChildren<Text>();

            _keyboardGroup.SetActive(false);
        }

        /// <summary>Called by the pointer when a text field is clicked. Returns true when handled.</summary>
        private bool OpenKeyboard(InputField field)
        {
            if (field == null || _keyboardGroup == null) return false;
            if (!field.transform.IsChildOf(_canvas.transform)) return false;   // not ours

            _kbTarget = field;
            _kbCallback = null;
            bool prompt = field == _prompt;
            int max = field == _code ? 32 : field == _url ? 200 : 2000;
            _kb = new KalivKeyboardModel(field.text, max, capitalizeFirst: prompt);
            string name = field.gameObject.name;
            _kbTitle.text = name.ToUpperInvariant();
            _kbOkLabel.text = prompt ? "SEND" : "OK";
            _keyboardOpen = true;
            RefreshGroups();
            _keyboardGroup.transform.SetAsLastSibling();
            RefreshKeyboard();
            return true;
        }

        private void PressKey(int row, int col)
        {
            if (_kb == null) return;
            string keys = _kb.RowKeys(row);
            if (col < 0 || col >= keys.Length) return;
            _kb.Press(keys[col].ToString());
            RefreshKeyboard();
        }

        private void PressNamed(string key)
        {
            if (_kb == null) return;
            _kb.Press(key);
            RefreshKeyboard();
        }

        private void RefreshKeyboard()
        {
            if (_kb == null) return;
            for (int r = 0; r < _kbRows.Count; r++)
            {
                string keys = _kb.RowKeys(r);
                var row = _kbRows[r];
                float keyW = 92f, gap = 8f;
                float width = keys.Length * (keyW + gap) - gap;
                for (int c = 0; c < row.Length; c++)
                {
                    bool used = c < keys.Length;
                    row[c].gameObject.SetActive(used);
                    if (!used) continue;
                    row[c].GetComponentInChildren<Text>().text = keys[c].ToString();
                    var rt = (RectTransform)row[c].transform;
                    rt.anchoredPosition = new Vector2(-width / 2f + keyW / 2f + c * (keyW + gap), rt.anchoredPosition.y);
                }
            }
            _kbShiftLabel.text = _kb.Current == KalivKeyboardModel.Layer.Upper ? "SHIFT ●" : KalivKeyboardModel.Shift;
            _kbLayerLabel.text = _kb.Current == KalivKeyboardModel.Layer.Symbols
                ? KalivKeyboardModel.ToLetters : KalivKeyboardModel.ToSymbols;
            // The caret makes "is there a trailing space?" answerable at a glance.
            _kbPreview.text = _kb.Text + "|";
        }

        private Action<string> _kbCallback;

        /// <summary>
        /// Ask for free text — a model name to download, a note to add to the documents.
        /// Same keyboard as the fields; the result goes to <paramref name="onOk"/> instead.
        /// </summary>
        public void RequestText(string title, string initial, int maxLength, string okLabel, Action<string> onOk)
        {
            if (_keyboardGroup == null) return;
            _kbTarget = null;
            _kbCallback = onOk;
            _kb = new KalivKeyboardModel(initial, maxLength);
            _kbTitle.text = title;
            _kbOkLabel.text = okLabel;
            _keyboardOpen = true;
            RefreshGroups();
            _keyboardGroup.transform.SetAsLastSibling();
            RefreshKeyboard();
        }

        private void CloseKeyboard(bool commit)
        {
            var target = _kbTarget;
            var callback = _kbCallback;
            string text = _kb?.Text ?? "";
            _kbTarget = null;
            _kbCallback = null;
            _kb = null;
            _keyboardOpen = false;
            RefreshGroups();

            if (commit && callback != null) { callback(text); return; }
            if (!commit || target == null) return;
            if (target == _prompt)
            {
                target.text = "";
                _app.Send(text);
                return;
            }
            target.text = text;
        }

        public bool KeyboardOpen => _keyboardOpen;

        // ---- RIG overlay: document sources & tool registry ------------------------------

        /// <summary>One row in the RIG overlay: a main action and an optional on/off switch.</summary>
        public sealed class RigRow
        {
            public string Label;
            public string Toggle;          // null = no switch
            public bool ToggleOn;
            public bool Selected;
            public Action OnMain;
            public Action OnToggle;
        }

        private GameObject _rigGroup;
        private bool _rigOpen;
        private Text _rigStatus;
        public static readonly string[] RigTabs =
            { "KILDER", "VÆRKTØJER", "PERSONER", "MODELLER", "STATUS", "ENHEDER", "PLANER", "LOG" };
        private readonly List<Image> _rigTabImages = new();
        private readonly List<(Button main, Text mainText, Button toggle, Text toggleText)> _rigRowUi = new();
        private Button _rigMore;
        private List<RigRow> _rigRows = new();
        private int _rigPage;
        private const int RigRowsPerPage = 7;

        private void BuildRigOverlay()
        {
            _rigGroup = Group("RigOverlay", _canvas.transform);
            AddImage(_rigGroup.transform, "Backdrop", new Vector2(1200, 760), Vector2.zero, CanvasBg);
            // One tab per rig surface Android has a screen for, in the order you reach for them.
            const float tabW = 134f, tabGap = 6f;
            float tabsWidth = RigTabs.Length * (tabW + tabGap) - tabGap;
            for (int i = 0; i < RigTabs.Length; i++)
            {
                int tab = i;
                var b = AddButton(_rigGroup.transform, RigTabs[i], new Vector2(tabW, 48),
                    new Vector2(-tabsWidth / 2f + tabW / 2f + i * (tabW + tabGap), 330),
                    Elevated, () => _app.RigShowTab(tab));
                b.GetComponentInChildren<Text>().fontSize = 13;
                _rigTabImages.Add(b.GetComponent<Image>());
            }

            _rigStatus = AddText(_rigGroup.transform, "", 15, Muted, TextAnchor.MiddleLeft,
                new Vector2(1080, 44), new Vector2(0, 278));
            _rigStatus.horizontalOverflow = HorizontalWrapMode.Wrap;

            for (int i = 0; i < RigRowsPerPage; i++)
            {
                int index = i;
                float y = 215 - i * 68;
                var main = AddButton(_rigGroup.transform, "", new Vector2(860, 58), new Vector2(-110, y),
                    Surface, () => OnRigMain(index));
                var mt = main.GetComponentInChildren<Text>();
                mt.alignment = TextAnchor.MiddleLeft;
                mt.fontStyle = FontStyle.Normal;
                mt.rectTransform.sizeDelta = new Vector2(820, 54);
                var toggle = AddButton(_rigGroup.transform, "", new Vector2(200, 58), new Vector2(430, y),
                    Elevated, () => OnRigToggle(index));
                _rigRowUi.Add((main, mt, toggle, toggle.GetComponentInChildren<Text>()));
                main.gameObject.SetActive(false);
                toggle.gameObject.SetActive(false);
            }

            _rigMore = AddButton(_rigGroup.transform, "FLERE", new Vector2(200, 52), new Vector2(-150, -300),
                Elevated, () => { _rigPage++; RenderRigRows(); });
            AddButton(_rigGroup.transform, "LUK", new Vector2(200, 52), new Vector2(150, -300),
                Elevated, () => ShowRig(false));
            _rigGroup.SetActive(false);
        }

        public void ShowRig(bool show)
        {
            _rigOpen = show;
            RefreshGroups();
            if (show) _rigGroup.transform.SetAsLastSibling();
        }

        public void SetRigTab(int tab)
        {
            for (int i = 0; i < _rigTabImages.Count; i++)
                _rigTabImages[i].color = i == tab ? Accent : Elevated;
        }

        public void SetRigStatus(string text, bool error)
        {
            if (_rigStatus == null) return;
            _rigStatus.text = text ?? "";
            _rigStatus.color = error ? Danger : Muted;
        }

        public void SetRigRows(List<RigRow> rows, bool keepPage = false)
        {
            _rigRows = rows ?? new List<RigRow>();
            if (!keepPage) _rigPage = 0;
            RenderRigRows();
        }

        private void RenderRigRows()
        {
            int pages = Math.Max(1, (_rigRows.Count + RigRowsPerPage - 1) / RigRowsPerPage);
            if (_rigPage >= pages) _rigPage = 0;
            int start = _rigPage * RigRowsPerPage;
            for (int i = 0; i < _rigRowUi.Count; i++)
            {
                var ui = _rigRowUi[i];
                int idx = start + i;
                var row = idx < _rigRows.Count ? _rigRows[idx] : null;
                ui.main.gameObject.SetActive(row != null);
                ui.toggle.gameObject.SetActive(row != null && row.Toggle != null);
                if (row == null) continue;
                ui.mainText.text = (row.Selected ? "● " : "   ") + row.Label;
                ((Image)ui.main.targetGraphic).color = row.Selected ? Elevated : Surface;
                if (row.Toggle != null)
                {
                    ui.toggleText.text = row.Toggle;
                    ((Image)ui.toggle.targetGraphic).color = row.ToggleOn ? Ok : Danger;
                }
            }
            if (_rigMore != null) _rigMore.gameObject.SetActive(pages > 1);
        }

        private void OnRigMain(int index)
        {
            int idx = _rigPage * RigRowsPerPage + index;
            if (idx < _rigRows.Count) _rigRows[idx].OnMain?.Invoke();
        }

        private void OnRigToggle(int index)
        {
            int idx = _rigPage * RigRowsPerPage + index;
            if (idx < _rigRows.Count) _rigRows[idx].OnToggle?.Invoke();
        }

        private void BuildPairGroup()
        {
            _pairGroup = Group("PairGroup", _canvas.transform);
            _url = AddInput(_pairGroup.transform, "Rig-adresse", "http://riggens-adresse:8080",
                new Vector2(600, 62), new Vector2(-180, 120));
            // The rig's address changes with the router's whim; FIND RIG asks the local network.
            _findButton = AddButton(_pairGroup.transform, "FIND RIG",
                new Vector2(300, 62), new Vector2(315, 120), Elevated, () => _app.FindRig());
            _findLabel = _findButton.GetComponentInChildren<Text>();
            _code = AddInput(_pairGroup.transform, "Parringskode", "XXXX-XXXX",
                new Vector2(420, 62), new Vector2(-270, 35));
            _pairButton = AddButton(_pairGroup.transform, "FORBIND",
                new Vector2(300, 62), new Vector2(315, 35), Accent, () => _app.Pair(_url.text, _code.text));
            var hint = AddText(_pairGroup.transform,
                "Riggen skal kunne nås fra Quest (LAN/Tailscale). Stash er en anden server og virker uden rig.",
                15, Muted, TextAnchor.MiddleLeft, new Vector2(600, 54), new Vector2(-180, -60));
            hint.horizontalOverflow = HorizontalWrapMode.Wrap;
            // Stash lives on its own server: reachable before (and without) pairing a rig.
            AddIcon(AddButton(_pairGroup.transform, "STASH",
                new Vector2(300, 62), new Vector2(315, -60), Elevated, () => _app.OpenStash()), "library");
            AddIcon(AddButton(_pairGroup.transform, "AFSLUT", new Vector2(150, 40), new Vector2(475, 250),
                Danger, () => _app.QuitApp()), "close");
        }

        private void BuildChatGroup()
        {
            _chatGroup = Group("ChatGroup", _canvas.transform);

            // Header row: model + body status
            _modelLabel = AddText(_chatGroup.transform, "MODEL", 14, Accent, TextAnchor.MiddleLeft,
                new Vector2(520, 36), new Vector2(-280, 250), FontStyle.Bold);
            _bodyStatus = AddText(_chatGroup.transform, "KROP · initialiserer", 13, Muted, TextAnchor.MiddleRight,
                new Vector2(380, 36), new Vector2(210, 250));
            AddIcon(AddButton(_chatGroup.transform, "AFSLUT", new Vector2(150, 40), new Vector2(475, 250),
                Danger, () => _app.QuitApp()), "close");

            // Mode row: the two switches that decide the turn's route, then model + media.
            // Same two toggles as Android's composer, so the same turn routes the same way.
            var rag = AddButton(_chatGroup.transform, "VIDEN · FRA", new Vector2(220, 44), new Vector2(-430, 205),
                Elevated, () => _app.ToggleRag());
            _ragLabel = rag.GetComponentInChildren<Text>();
            _ragImage = rag.GetComponent<Image>();
            var tools = AddButton(_chatGroup.transform, "VÆRKTØJER · FRA", new Vector2(220, 44), new Vector2(-200, 205),
                Elevated, () => _app.ToggleTools());
            // Which documents VIDEN searches, and which tools exist and are allowed — the
            // rig's own switches, so the headset can pull the brake without a phone.
            AddIcon(AddButton(_chatGroup.transform, "RIG", new Vector2(110, 44), new Vector2(-25, 205),
                Elevated, () => _app.OpenRig()), "settings");
            _toolsLabel = tools.GetComponentInChildren<Text>();
            _toolsImage = tools.GetComponent<Image>();
            AddButton(_chatGroup.transform, "SKIFT MODEL", new Vector2(190, 44), new Vector2(255, 205), Elevated, CycleModel);
            AddIcon(AddButton(_chatGroup.transform, "MEDIER", new Vector2(150, 44), new Vector2(440, 205), Elevated, () => _app.OpenMediaBrowser()), "gallery");

            // Transcript. Bottom-anchored inside a mask: the NEWEST line is always visible and
            // older text scrolls off the top. The first VR slice was top-anchored with
            // Truncate, which silently cut off exactly the part you had just asked for.
            var transcriptBg = AddImage(_chatGroup.transform, "TranscriptPanel",
                new Vector2(1080, 360), new Vector2(0, 0), Surface);
            var border = transcriptBg.gameObject.AddComponent<Outline>();
            border.effectColor = Border;
            border.effectDistance = new Vector2(1.5f, -1.5f);
            transcriptBg.gameObject.AddComponent<RectMask2D>();

            _transcript = AddText(transcriptBg.transform, "", 18, TextMain, TextAnchor.LowerLeft,
                new Vector2(1030, 340), new Vector2(0, 0));
            _transcript.supportRichText = true;
            _transcript.horizontalOverflow = HorizontalWrapMode.Wrap;
            _transcript.verticalOverflow = VerticalWrapMode.Overflow;
            var trt = _transcript.rectTransform;
            trt.pivot = new Vector2(0.5f, 0f);
            trt.anchoredPosition = new Vector2(0, -170 + 10);

            // Composer
            _prompt = AddInput(_chatGroup.transform, "Besked til Kaliv", "Skriv en besked …",
                new Vector2(690, 64), new Vector2(-185, -225));
            var talk = AddButton(_chatGroup.transform, "TAL", new Vector2(160, 64), new Vector2(255, -225),
                Elevated, () => _app.ToggleVoice());
            _talkButton = talk;
            _talkLabel = talk.GetComponentInChildren<Text>();
            _talkImage = talk.GetComponent<Image>();
            _sendButton = AddButton(_chatGroup.transform, "SEND", new Vector2(170, 64), new Vector2(440, -225),
                Accent, () =>
                {
                    string value = _prompt.text;
                    _prompt.text = "";
                    _app.Send(value);
                });

            // Bottom row
            _stopButton = AddButton(_chatGroup.transform, "STOP", new Vector2(150, 44), new Vector2(-455, -305),
                Danger, () => _app.StopGeneration());
            _retryButton = AddButton(_chatGroup.transform, "PRØV IGEN", new Vector2(170, 44), new Vector2(-290, -305),
                Elevated, () => _app.Retry());
            AddButton(_chatGroup.transform, "NY SAMTALE", new Vector2(180, 44), new Vector2(-110, -305),
                Elevated, () => _app.NewConversation());
            AddButton(_chatGroup.transform, "KROP IGEN", new Vector2(160, 44), new Vector2(70, -305),
                Elevated, () => _app.RefreshBody());
            AddButton(_chatGroup.transform, "CENTRER", new Vector2(150, 44), new Vector2(235, -305),
                Elevated, () => _app.RecenterBody());
            AddButton(_chatGroup.transform, "GLEM RIG", new Vector2(160, 44), new Vector2(405, -305),
                Elevated, () => _app.ForgetRig());

            SetStopAvailable(false);
            SetRetryAvailable(false);
        }

        /// <summary>
        /// The confirmation card. It shows what the RIG says the action is — tool, its own
        /// risk and impact, the summary it parked — and nothing the client composed. The
        /// client never sends the arguments back, so what you approve is exactly what runs.
        /// </summary>
        private void BuildConfirmCard()
        {
            _confirmGroup = Group("ConfirmCard", _canvas.transform);
            var card = AddImage(_confirmGroup.transform, "Card", new Vector2(820, 380), new Vector2(0, 10), Elevated);
            var outline = card.gameObject.AddComponent<Outline>();
            outline.effectColor = Accent;
            outline.effectDistance = new Vector2(2f, -2f);

            _confirmTitle = AddText(_confirmGroup.transform, "KALIV VIL UDFØRE EN HANDLING", 17, Accent,
                TextAnchor.MiddleLeft, new Vector2(740, 40), new Vector2(0, 160), FontStyle.Bold);
            _confirmBody = AddText(_confirmGroup.transform, "", 18, TextMain, TextAnchor.UpperLeft,
                new Vector2(740, 190), new Vector2(0, 40));
            _confirmBody.horizontalOverflow = HorizontalWrapMode.Wrap;
            _confirmBody.supportRichText = true;
            _confirmExpiry = AddText(_confirmGroup.transform, "", 14, Muted, TextAnchor.MiddleLeft,
                new Vector2(330, 30), new Vector2(-205, -78));
            // Pages: a long summary is never cut off; GODKEND unlocks on the last page.
            _confirmPageLabel = AddText(_confirmGroup.transform, "", 14, Muted, TextAnchor.MiddleCenter,
                new Vector2(150, 30), new Vector2(45, -78));
            _confirmPrev = AddButton(_confirmGroup.transform, "FORRIGE", new Vector2(100, 34), new Vector2(180, -78),
                Elevated, () => ConfirmPage(-1));
            _confirmNext = AddButton(_confirmGroup.transform, "NÆSTE", new Vector2(100, 34), new Vector2(295, -78),
                Elevated, () => ConfirmPage(+1));
            _approveButton = AddButton(_confirmGroup.transform, "GODKEND", new Vector2(250, 60), new Vector2(-150, -130),
                Accent, () => _app.AnswerConfirmation(true));
            _denyButton = AddButton(_confirmGroup.transform, "AFVIS", new Vector2(250, 60), new Vector2(150, -130),
                Danger, () => _app.AnswerConfirmation(false));
            _confirmGroup.SetActive(false);
        }

        private void BuildMediaBrowser()
        {
            _mediaGroup = Group("MediaBrowser", _canvas.transform);
            // Transparent: the panel's own design-v2.1 backdrop shows through.
            AddImage(_mediaGroup.transform, "Backdrop", new Vector2(1200, 760), Vector2.zero, new Color(0f, 0f, 0f, 0f));
            AddText(_mediaGroup.transform, "KALIV VR  ·  MEDIER", 18, Accent, TextAnchor.MiddleLeft,
                new Vector2(480, 40), new Vector2(-280, 330), FontStyle.Bold);
            var mAnkhTex = Resources.Load<Texture2D>("Branding/ankh");
            if (mAnkhTex != null)
            {
                var ma = new GameObject("Ankh", typeof(RawImage));
                ma.transform.SetParent(_mediaGroup.transform, false);
                var mar = ma.GetComponent<RawImage>();
                mar.texture = mAnkhTex;
                mar.raycastTarget = false;
                mar.rectTransform.sizeDelta = new Vector2(46, 46);
                mar.rectTransform.anchoredPosition = new Vector2(-560, 330);
            }

            // Two sources on two different machines: the RIG's own generated media, and the
            // STASH server's library through the SkyPlayer companion.
            // A grid, not eyeballed positions (third headset look: uneven gaps, buttons touching).
            // The list is 1080 wide (-540..540); the control row is six equal 170 px buttons
            // with 12 px gaps that span exactly that width, and the source tabs end at its edge.
            var srcRig = AddButton(_mediaGroup.transform, "RIG", new Vector2(140, 46), new Vector2(320, 330),
                Elevated, () => _app.MediaShowRig());
            _srcRigImage = srcRig.GetComponent<Image>();
            AddIcon(srcRig, "gallery");
            var srcStash = AddButton(_mediaGroup.transform, "STASH", new Vector2(140, 46), new Vector2(470, 330),
                Elevated, () => _app.MediaShowStash());
            _srcStashImage = srcStash.GetComponent<Image>();
            AddIcon(srcStash, "library");

            // SkyPlayer's library controls, in SkyPlayer's words.
            _stashControls = Group("StashControls", _mediaGroup.transform);
            var ctl = new Vector2(170, 46);
            float Col(int i) => -455f + i * 182f;
            AddButton(_stashControls.transform, "FIND STASH", ctl, new Vector2(Col(0), 275),
                Elevated, () => _app.StashFind());
            var q = AddButton(_stashControls.transform, "SØG", ctl, new Vector2(Col(1), 275),
                Elevated, () => _app.StashSearch());
            _stashQueryLabel = q.GetComponentInChildren<Text>();
            var st = AddButton(_stashControls.transform, "STUDIE", ctl, new Vector2(Col(2), 275),
                Elevated, () => _app.StashPickFacet(true));
            _stashStudioLabel = st.GetComponentInChildren<Text>();
            var tg = AddButton(_stashControls.transform, "KATEGORI", ctl, new Vector2(Col(3), 275),
                Elevated, () => _app.StashPickFacet(false));
            _stashTagLabel = tg.GetComponentInChildren<Text>();
            var ord = AddButton(_stashControls.transform, "SENESTE", ctl, new Vector2(Col(4), 275),
                Elevated, () => _app.StashCycleOrder());
            _stashOrderLabel = ord.GetComponentInChildren<Text>();
            AddButton(_stashControls.transform, "ROULETTE", ctl, new Vector2(Col(5), 275),
                Accent, () => _app.StashRoulette());
            foreach (var t in _stashControls.GetComponentsInChildren<Text>()) t.fontSize = 13;
            _stashControls.SetActive(false);

            _mediaStatus = AddText(_mediaGroup.transform, "", 15, Muted, TextAnchor.MiddleLeft,
                new Vector2(1080, 36), new Vector2(0, 228));
            _mediaStatus.horizontalOverflow = HorizontalWrapMode.Wrap;
            // An empty list says so in the middle, instead of leaving a blank panel.
            _mediaEmpty = AddText(_mediaGroup.transform, "", 20, Muted, TextAnchor.MiddleCenter,
                new Vector2(900, 120), new Vector2(0, -20));
            _mediaEmpty.horizontalOverflow = HorizontalWrapMode.Wrap;

            // Four tall rows with 16:9 thumbnails (Anders: bigger thumbnails), instead of six
            // thin rows with stamp-sized ones. Same 1080 px width and vertical band as before.
            for (int i = 0; i < MediaRowCount; i++)
            {
                int index = i;
                float y = 150 - i * 116;
                var root = AddButton(_mediaGroup.transform, "", new Vector2(1080, 104), new Vector2(0, y),
                    Surface, () => OnMediaRow(index));
                var thumbGo = new GameObject("Thumb", typeof(RawImage));
                thumbGo.transform.SetParent(root.transform, false);
                var thumb = thumbGo.GetComponent<RawImage>();
                thumb.rectTransform.sizeDelta = new Vector2(ThumbW, ThumbH);
                thumb.rectTransform.anchoredPosition = new Vector2(-540 + 8 + ThumbW * 0.5f, 0);
                thumb.color = Border;
                thumb.raycastTarget = false;
                var label = root.GetComponentInChildren<Text>();
                label.alignment = TextAnchor.MiddleLeft;
                label.fontStyle = FontStyle.Normal;
                label.fontSize = 18;
                label.horizontalOverflow = HorizontalWrapMode.Wrap;
                label.rectTransform.sizeDelta = new Vector2(LabelWithThumbW, 100);
                label.rectTransform.anchoredPosition = new Vector2(LabelWithThumbX, 0);
                _mediaRows.Add(new MediaRow { Root = root.gameObject, Label = label, Thumb = thumb });
                root.gameObject.SetActive(false);
            }

            _mediaPosition = AddText(_mediaGroup.transform, "", 14, Muted, TextAnchor.MiddleLeft,
                new Vector2(200, 52), new Vector2(-490, -300));
            _mediaPrev = AddButton(_mediaGroup.transform, "OP", new Vector2(200, 52), new Vector2(-250, -300),
                Elevated, () => { if (!ScrollListPage(-1)) _app.MediaPrevPage(); });
            _mediaMore = AddButton(_mediaGroup.transform, "NED", new Vector2(200, 52), new Vector2(0, -300),
                Elevated, () => { if (!ScrollListPage(1)) _app.MediaNextPage(); });
            AddIcon(AddButton(_mediaGroup.transform, "AFSLUT", new Vector2(150, 52), new Vector2(455, -300),
                Danger, () => _app.QuitApp()), "close");
            AddIcon(AddButton(_mediaGroup.transform, "TILBAGE", new Vector2(200, 52), new Vector2(250, -300),
                Elevated, () => _app.MediaBrowserBack()), "back");
            _mediaGroup.SetActive(false);
        }

        /// <summary>A floating strip under the panel while a video is open.</summary>
        private void BuildTransport()
        {
            _transportGroup = Group("Transport", _canvas.transform);
            // One card for the whole transport (the first headset look had two strips).
            var strip = AddImage(_transportGroup.transform, "Strip", new Vector2(1200, 156), new Vector2(0, -408), CanvasBg);
            var stripRim = strip.gameObject.AddComponent<Outline>();
            stripRim.effectColor = new Color(Glow.r, Glow.g, Glow.b, 0.45f);
            stripRim.effectDistance = new Vector2(1.5f, -1.5f);

            // Timeline, as in SkyPlayer: point anywhere on it to see the time there, click to
            // jump, hold the trigger and sweep to scrub. Track and fill are plain siblings
            // positioned explicitly — the first version nested an anchored fill inside the
            // button and drew it below the track in the headset.
            _timelineTime = AddText(_transportGroup.transform, "", 15, TextMain, TextAnchor.MiddleLeft,
                new Vector2(170, 40), new Vector2(-505, -366));
            var track = AddImage(_transportGroup.transform, "Track", new Vector2(TimelineWidth, 12),
                new Vector2(TimelineX, -366), Border);
            Round(track, 6);
            _timelineFill = AddImage(_transportGroup.transform, "Fill", new Vector2(0, 12),
                new Vector2(TimelineX - TimelineWidth * 0.5f, -366), Accent);
            Round(_timelineFill, 6);
            _timelineFill.rectTransform.pivot = new Vector2(0f, 0.5f);
            _timelineFill.raycastTarget = false;
            track.raycastTarget = false;
            // The hit area: an invisible button, taller than the track so it is easy to point at.
            _timelineButton = AddButton(_transportGroup.transform, "", new Vector2(TimelineWidth, 44),
                new Vector2(TimelineX, -366), new Color(0f, 0f, 0f, 0f), () => SeekAtPointer());
            foreach (var o in _timelineButton.GetComponents<Outline>()) Destroy(o);
            _timelineRect = (RectTransform)_timelineButton.transform;
            _timelineHover = AddText(_transportGroup.transform, "", 14, Accent, TextAnchor.MiddleCenter,
                new Vector2(120, 26), new Vector2(TimelineX, -342));
            _transportInfo = AddText(_transportGroup.transform, "", 14, Muted, TextAnchor.MiddleLeft,
                new Vector2(220, 60), new Vector2(-470, -440));
            AddButton(_transportGroup.transform, "−10s", new Vector2(100, 52), new Vector2(-300, -440), Elevated, () => _app.MediaSeek(-10));
            var play = AddButton(_transportGroup.transform, "PAUSE", new Vector2(120, 52), new Vector2(-185, -440), Accent, () => _app.MediaTogglePlay());
            _transportPlay = play.GetComponentInChildren<Text>();
            AddButton(_transportGroup.transform, "+10s", new Vector2(100, 52), new Vector2(-70, -440), Elevated, () => _app.MediaSeek(10));
            AddButton(_transportGroup.transform, "FORMAT", new Vector2(120, 52), new Vector2(50, -440), Elevated, () => _app.MediaCycleFormat());
            AddButton(_transportGroup.transform, "CENTRER", new Vector2(120, 52), new Vector2(180, -440), Elevated, () => _app.MediaRecenter());
            // RUM: SkyPlayer's AR background key — the people in the video, in your room.
            var rum = AddButton(_transportGroup.transform, "RUM", new Vector2(120, 52), new Vector2(310, -440), Elevated, () => _app.KeyToggle());
            _rumLabel = rum.GetComponentInChildren<Text>();
            _rumImage = rum.GetComponent<Image>();
            AddIcon(AddButton(_transportGroup.transform, "LUK", new Vector2(110, 52), new Vector2(440, -440), Danger, () => _app.CloseMediaToBrowser()), "close");

            // The key row, only while RUM is on — as in SkyPlayer.
            _keyGroup = Group("KeyRow", _transportGroup.transform);
            AddImage(_keyGroup.transform, "Strip", new Vector2(1200, 76), new Vector2(0, -525), CanvasBg);
            AddButton(_keyGroup.transform, "KEY −", new Vector2(120, 50), new Vector2(-330, -525), Elevated, () => _app.KeyAdjust(-1));
            _keyValueLabel = AddText(_keyGroup.transform, "", 15, TextMain, TextAnchor.MiddleCenter,
                new Vector2(110, 50), new Vector2(-210, -525));
            AddButton(_keyGroup.transform, "KEY +", new Vector2(120, 50), new Vector2(-90, -525), Elevated, () => _app.KeyAdjust(1));
            var mode = AddButton(_keyGroup.transform, "AUTO BG", new Vector2(170, 50), new Vector2(65, -525), Elevated, () => _app.KeyCycleMode());
            _keyModeLabel = mode.GetComponentInChildren<Text>();
            var hole = AddButton(_keyGroup.transform, "HUL-FIX", new Vector2(140, 50), new Vector2(230, -525), Elevated, () => _app.KeyCycleDetail());
            _holeLabel = hole.GetComponentInChildren<Text>();
            var pip = AddButton(_keyGroup.transform, "PIPET", new Vector2(130, 50), new Vector2(375, -525), Elevated, () => _app.KeyPipette());
            _pipetLabel = pip.GetComponentInChildren<Text>();
            _keyGroup.SetActive(false);
            _transportGroup.SetActive(false);
        }

        /// <summary>RUM state and the key row's labels.</summary>
        public void SetKeyState(bool on, string modeLabel, float threshold, string detailLabel, bool pipetActive, bool immersive)
        {
            if (_rumLabel != null) _rumLabel.text = on ? "RUM ●" : "RUM";
            if (_rumImage != null) _rumImage.color = on ? Ok : Elevated;
            if (_keyGroup != null) _keyGroup.SetActive(on);
            if (_keyModeLabel != null) _keyModeLabel.text = modeLabel;
            if (_keyValueLabel != null) _keyValueLabel.text = immersive ? threshold.ToString("0.00") : "kun 180/360";
            if (_holeLabel != null) _holeLabel.text = detailLabel;
            if (_pipetLabel != null) _pipetLabel.text = pipetActive ? "PIPET ●" : "PIPET";
        }

        // =====================================================================================
        // State in
        // =====================================================================================

        public void SetConnectionDefaults(string baseUrl, string code)
        {
            if (_url != null) _url.text = baseUrl ?? "";
            if (_code != null) _code.text = code ?? "";
        }

        private bool _paired;
        private bool _mediaOpen;
        private bool _confirmOpen;

        public void SetPaired(bool paired)
        {
            _paired = paired;
            if (!paired) { _confirmOpen = false; _rigOpen = false; }
            RefreshGroups();
        }

        /// <summary>
        /// Exactly one interactive layer at a time. The pointer hits BoxColliders by physics
        /// raycast and every group sits in the same plane, so an overlay drawn "on top" of the
        /// chat would still have the chat's buttons under it at the same depth — and the ray
        /// could click a button you cannot see. Hiding the layer underneath is the only
        /// arrangement where what you see is what you click.
        /// </summary>
        private void RefreshGroups()
        {
            // The keyboard sits above everything: it is always opened FROM a field on screen and
            // closes back to it. A confirmation card that arrives meanwhile waits underneath.
            bool kb = _keyboardOpen;
            // While a video or image is open the panel steps aside: only the transport strip
            // (and a confirmation card, which must never wait unseen) is shown.
            bool play = _playback;
            foreach (var c in _chrome) if (c != null) c.SetActive(!play || _confirmOpen);
            bool mediaTop = _mediaOpen && !_rigOpen && !_confirmOpen && !kb;
            foreach (var b in _brand) if (b != null) b.SetActive((!play || _confirmOpen) && !mediaTop);
            _keyboardGroup?.SetActive(kb);
            // MEDIER opens without a rig too: Stash is a different server and needs no pairing.
            _pairGroup?.SetActive(!_paired && !_mediaOpen && !kb && !play);
            _confirmGroup?.SetActive(_paired && _confirmOpen && !kb);
            bool overlay = _confirmOpen || kb;
            _rigGroup?.SetActive(_paired && _rigOpen && !overlay && !play);
            _mediaGroup?.SetActive(_mediaOpen && !_rigOpen && !overlay && !play);
            _chatGroup?.SetActive(_paired && !_mediaOpen && !_rigOpen && !overlay && !play);
            _transportGroup?.SetActive(play && _controlsVisible && !overlay);
        }

        public void SetStatus(string text, bool error)
        {
            if (_status == null) return;
            _status.text = text ?? "";
            _status.color = error ? Danger : (text != null && text.StartsWith("Forbundet") ? Ok : Muted);
        }

        public void SetBodyStatus(string text, bool error)
        {
            if (_bodyStatus == null) return;
            _bodyStatus.text = "KROP · " + (text ?? "");
            _bodyStatus.color = error ? Danger : Ok;
        }

        public void SetBusy(bool busy)
        {
            if (_pairButton != null) _pairButton.interactable = !busy;
        }

        private Button _findButton;
        private Text _findLabel;

        public string RigAddressField => _url != null ? _url.text : "";

        public void SetRigAddress(string url)
        {
            if (_url != null) _url.text = url ?? "";
        }

        /// <summary>The FIND RIG button shows the scan's progress while it runs.</summary>
        public void SetFindRigState(bool scanning, float progress)
        {
            if (_findLabel != null)
                _findLabel.text = scanning ? $"SØGER {Mathf.RoundToInt(progress * 100)} %" : "FIND RIG";
            if (_findButton != null) _findButton.interactable = !scanning;
        }

        public void SetComposerBusy(bool busy)
        {
            if (_sendButton != null) _sendButton.interactable = !busy;
            if (_prompt != null) _prompt.interactable = !busy;
        }

        public void SetModels(List<string> models, string selected)
        {
            _models.Clear();
            if (models != null) _models.AddRange(models);
            _modelIndex = Math.Max(0, _models.IndexOf(selected));
            RefreshModelLabel();
        }

        public void SetModes(bool rag, bool tools, string ragSource = null)
        {
            string src = string.IsNullOrEmpty(ragSource) ? "TIL"
                : (ragSource.Length > 10 ? ragSource.Substring(0, 9) + "…" : ragSource);
            if (_ragLabel != null) _ragLabel.text = rag ? "VIDEN · " + src : "VIDEN · FRA";
            if (_ragImage != null) _ragImage.color = rag ? Ok : Elevated;
            if (_toolsLabel != null) _toolsLabel.text = tools ? "VÆRKTØJER · TIL" : "VÆRKTØJER · FRA";
            if (_toolsImage != null) _toolsImage.color = tools ? Ok : Elevated;
        }

        public void SetStopAvailable(bool available)
        {
            if (_stopButton != null) _stopButton.gameObject.SetActive(available);
        }

        public void SetRetryAvailable(bool available)
        {
            if (_retryButton != null) _retryButton.gameObject.SetActive(available);
        }

        /// <summary>The talk button doubles as the recording indicator.</summary>
        public void SetVoiceState(bool recording, float level, float seconds, bool enabled)
        {
            if (_talkButton != null) _talkButton.interactable = enabled || recording;
            if (_talkLabel != null)
                _talkLabel.text = recording ? $"SEND TALE {Mathf.FloorToInt(seconds)}s" : "TAL";
            if (_talkImage != null)
                _talkImage.color = recording ? Color.Lerp(Danger, Accent, Mathf.Clamp01(level * 3f)) : Elevated;
        }

        // ---- transcript -------------------------------------------------------------------

        public void BindConversation(KalivConversation conversation)
        {
            if (_conversation != null) _conversation.Changed -= MarkTranscriptDirty;
            _conversation = conversation;
            if (_conversation != null) _conversation.Changed += MarkTranscriptDirty;
            MarkTranscriptDirty();
        }

        /// <summary>A streaming caret, or null. Shown after the last message while it grows.</summary>
        public void SetLiveSuffix(string suffix)
        {
            _liveSuffix = suffix;
            MarkTranscriptDirty();
        }

        /// <summary>
        /// Called per token. The Text component is NOT rebuilt here: a token arrives every few
        /// tens of milliseconds and each assignment re-lays out the whole transcript, which is
        /// real work on a Quest. LateUpdate coalesces it to at most one rebuild per frame.
        /// </summary>
        public void MarkTranscriptDirty() => _transcriptDirty = true;

        // ---- placement -------------------------------------------------------------------

        private Camera _camera;
        private bool _placed;
        private float _placeAfter;
        private bool _prevRecenterButton;
        private const float PlaceFallbackSeconds = 3f;
        private const float PanelDistance = 2.0f;
        /// <summary>A head higher than this above the floor-level origin means tracking has arrived.</summary>
        private const float TrackedHeadHeight = 0.5f;

        /// <summary>
        /// Put the panel in front of the user at eye height, upright and facing them. Only the
        /// head's YAW is used: looking down at the controller while it is placed must not leave
        /// the panel tilted on the floor. Slightly below eye level reads most comfortably.
        /// </summary>
        public void PlaceInFront()
        {
            // SkyPlayer's FaceCamera: along the ACTUAL gaze and oriented to the head's up, so the
            // panel is readable sitting, looking up, or lying down (Anders: it stayed fixed and
            // was hard to reach lying down). The earlier yaw-only rule existed because the panel
            // was placed before tracking arrived — that is handled by waiting for tracking.
            if (_camera == null || _canvas == null) return;
            var head = _camera.transform;
            Vector3 gaze = head.forward;
            if (gaze.sqrMagnitude < 0.0001f) gaze = Vector3.forward;
            gaze.Normalize();
            Vector3 up = head.up;

            var rt = (RectTransform)_canvas.transform;
            rt.position = head.position + gaze * PanelDistance + up * PanelHeightOffset;
            rt.rotation = Quaternion.LookRotation(gaze, up);
            _placed = true;
            _following = false;
        }

        private const float PanelHeightOffset = -0.12f;
        private bool _following;

        /// <summary>
        /// SkyPlayer's lazy follow: the panel stays put while you look around it, and glides
        /// back in front once you look far enough away (22°; 45° for the transport strip during
        /// playback, so it never chases your eyes while you watch).
        /// </summary>
        private void LazyFollow()
        {
            if (_camera == null || _canvas == null || !_canvas.gameObject.activeSelf) return;
            float enterAng = _playback ? 45f : 22f;
            float settleAng = _playback ? 10f : 4f;
            float ease = _playback ? 9f : 6f;

            var head = _camera.transform;
            Vector3 gaze = head.forward;
            if (gaze.sqrMagnitude < 1e-6f) return;
            gaze.Normalize();
            Vector3 up = head.up;

            // Measured from the panel centre also during playback: the strip hangs a fixed ~17°
            // below it, so centre-in-view means strip-in-view, and the settle test still ends.
            var rt = (RectTransform)_canvas.transform;
            Vector3 toPanel = rt.position - head.position;
            if (toPanel.sqrMagnitude < 1e-6f) return;

            float ang = Vector3.Angle(toPanel.normalized, gaze);
            if (ang > enterAng) _following = true;
            if (!_following) return;

            Vector3 targetPos = head.position + gaze * PanelDistance + up * PanelHeightOffset;
            Quaternion targetRot = Quaternion.LookRotation(gaze, up);
            float k = 1f - Mathf.Exp(-ease * Time.unscaledDeltaTime);
            rt.position = Vector3.Lerp(rt.position, targetPos, k);
            rt.rotation = Quaternion.Slerp(rt.rotation, targetRot, k);
            if (ang < settleAng) _following = false;
        }

        /// <summary>
        /// First placement waits for a real head pose (or gives up waiting after a few seconds,
        /// so a seated user at a low origin still gets a panel). After that, B or Y brings the
        /// panel back in front — the same buttons recenter in SkyPlayer.
        /// </summary>
        private void UpdatePlacement()
        {
            if (_camera == null) return;
            if (!_placed)
            {
                bool tracked = _camera.transform.localPosition.y > TrackedHeadHeight ||
                               _camera.transform.position.y > TrackedHeadHeight;
                if (tracked || Time.realtimeSinceStartup > _placeAfter) PlaceInFront();
                return;
            }

            bool pressed = SecondaryButton(UnityEngine.XR.XRNode.RightHand) ||
                           SecondaryButton(UnityEngine.XR.XRNode.LeftHand);
            if (pressed && !_prevRecenterButton) PlaceInFront();
            _prevRecenterButton = pressed;
            // Hidden controls during playback have nothing to follow.
            if (!_playback || _controlsVisible) LazyFollow();
        }

        private static bool SecondaryButton(UnityEngine.XR.XRNode node)
        {
            var d = UnityEngine.XR.InputDevices.GetDeviceAtXRNode(node);
            return d.isValid && d.TryGetFeatureValue(UnityEngine.XR.CommonUsages.secondaryButton, out bool v) && v;
        }

        private void LateUpdate()
        {
            UpdatePlacement();
            UpdatePlaybackControls();
            UpdateListScroll();
            UpdateTimelineScrub();

            if (_confirmGroup != null && _confirmGroup.activeSelf && _confirmDeadline > 0f)
            {
                float left = _confirmDeadline - Time.realtimeSinceStartup;
                _confirmExpiry.text = left > 0
                    ? $"Udløber om {Mathf.CeilToInt(left)} s — intet sker, hvis du ikke svarer."
                    : "Forslaget er udløbet — intet blev udført.";
                if (left <= 0) UpdateConfirmButtons();   // the gate says expired: GODKEND off
            }

            if (!_transcriptDirty || _transcript == null) return;
            _transcriptDirty = false;
            _transcript.text = RenderTranscript();
        }

        private string RenderTranscript()
        {
            if (_conversation == null || _conversation.Count == 0)
                return $"<color={MutedHex}>Kaliv VR er forbundet. Skriv eller tal nedenfor.</color>";

            // Build from the newest message backwards until the window is full, so a long
            // conversation costs the same as a short one.
            var blocks = new List<string>();
            int total = 0;
            var msgs = _conversation.Messages;
            for (int i = msgs.Count - 1; i >= 0 && total < TranscriptWindow; i--)
            {
                string block = RenderMessage(msgs[i], i == msgs.Count - 1);
                blocks.Add(block);
                total += block.Length;
            }
            blocks.Reverse();
            return string.Join("\n\n", blocks);
        }

        private string RenderMessage(KalivMessage m, bool isLast)
        {
            var sb = new StringBuilder();
            bool user = m.Role == "user";
            // When the rig has a Person Profile selected, say who answered — as Android does.
            string who = KalivRichText.Speaker(user, m.Person);
            sb.Append("<b><color=").Append(AccentHex).Append('>').Append(who);
            if (m.Spoken) sb.Append(" · tale");
            sb.Append("</color></b>\n");

            string text = m.Text ?? "";
            if (m.Error)
                sb.Append("<color=").Append(DangerHex).Append('>').Append(Escape(text)).Append("</color>");
            else
                sb.Append(Escape(text));

            if (isLast && !string.IsNullOrEmpty(_liveSuffix)) sb.Append(_liveSuffix);
            if (m.Stopped) sb.Append("\n<color=").Append(MutedHex).Append(">— stoppet</color>");
            if (!string.IsNullOrEmpty(m.Tool))
                sb.Append("\n<color=").Append(OkHex).Append(">værktøj · ").Append(Escape(m.Tool)).Append("</color>");
            if (m.Sources.Count > 0)
                sb.Append("\n<color=").Append(MutedHex).Append(">kilder · ")
                  .Append(Escape(string.Join(" · ", m.Sources))).Append("</color>");
            return sb.ToString();
        }

        /// <summary>
        /// Unity's Text has no escape for rich text. A zero-width space after '<' stops the
        /// model's own output (say, "<b>" in a code answer) from being read as markup.
        /// </summary>
        private static string Escape(string s) => KalivRichText.Escape(s);

        // ---- confirmation -----------------------------------------------------------------

        public void ShowConfirmation(KalivToolTurn turn)
        {
            if (_confirmGroup == null || turn == null) return;
            var sb = new StringBuilder();
            sb.Append("<b>").Append(Escape(turn.Tool ?? "værktøj")).Append("</b>");
            if (!string.IsNullOrEmpty(turn.Risk) || !string.IsNullOrEmpty(turn.Impact))
            {
                sb.Append("   <color=").Append(DangerHex).Append('>');
                sb.Append(Escape(turn.Impact ?? turn.Risk));
                sb.Append("</color>");
            }
            _confirmHeader = sb.ToString();
            _confirmDeadline = turn.ExpiresInSeconds > 0 ? Time.realtimeSinceStartup + turn.ExpiresInSeconds : 0f;
            _confirmGate.Show(new KalivConfirmPages(turn.Summary ?? "Riggen sendte ingen beskrivelse af handlingen."),
                              _confirmDeadline);
            _confirmExpiry.text = _confirmDeadline > 0 ? "" : "Intet sker, hvis du ikke svarer.";
            _confirmOpen = true;
            RefreshGroups();
            RenderConfirmPage();
            _confirmGroup.transform.SetAsLastSibling();
        }

        private void ConfirmPage(int step)
        {
            if (_confirmPages == null) return;
            if (step > 0) _confirmPages.Next(); else _confirmPages.Prev();
            RenderConfirmPage();
        }

        /// <summary>
        /// Show the current page. GODKEND is enabled only when every page has been shown AND
        /// the shown page really fits the box when rendered: if a page would still overflow,
        /// approval stays off and AFVIS is the only way out (fail closed).
        /// </summary>
        private void RenderConfirmPage()
        {
            if (_confirmPages == null) return;
            var sb = new StringBuilder(_confirmHeader ?? "");
            sb.Append("\n\n");
            for (int i = 0; i < _confirmPages.Lines.Count; i++)
            {
                if (i > 0) sb.Append('\n');
                sb.Append(Escape(_confirmPages.Lines[i]));
            }
            _confirmBody.text = sb.ToString();
            // Recorded per page; one overflow anywhere blocks this confirmation for good.
            bool fits = _confirmBody.preferredHeight <= ConfirmBodyHeight;
            _confirmPages.RecordRender(fits);

            bool paged = _confirmPages.Count > 1;
            _confirmPrev.gameObject.SetActive(paged);
            _confirmNext.gameObject.SetActive(paged);
            _confirmPrev.interactable = _confirmPages.Current > 0;
            _confirmNext.interactable = _confirmPages.Current < _confirmPages.Count - 1;
            _confirmPageLabel.text = _confirmPages.Overflowed ? "kan ikke vises helt — afvis"
                : !paged ? ""
                : _confirmPages.AllSeen ? $"side {_confirmPages.Current + 1}/{_confirmPages.Count}"
                : $"side {_confirmPages.Current + 1}/{_confirmPages.Count} · læs til ende";
            _confirmPageLabel.color = _confirmPages.Overflowed ? Danger : Muted;
            UpdateConfirmButtons();
        }

        /// <summary>Both buttons follow KalivConfirmGate — the single approval rule.</summary>
        private void UpdateConfirmButtons()
        {
            if (_approveButton != null) _approveButton.interactable = _confirmGate.CanApprove(Time.realtimeSinceStartup);
            if (_denyButton != null) _denyButton.interactable = _confirmGate.CanDeny;
        }

        public void SetConfirmationBusy(bool busy)
        {
            _confirmGate.Busy = busy;
            UpdateConfirmButtons();
        }

        public void HideConfirmation()
        {
            _confirmDeadline = 0f;
            _confirmGate.Close();
            _confirmOpen = false;
            RefreshGroups();
        }

        public bool ConfirmationOpen => _confirmOpen;

        /// <summary>Every page shown and the shown page fits: only then may an approval be sent.</summary>
        public bool ConfirmationApprovable => _confirmGate.CanApprove(Time.realtimeSinceStartup);

        /// <summary>An open card that is not already answering may be refused.</summary>
        public bool ConfirmationDeniable => _confirmGate.CanDeny;

        // ---- media ------------------------------------------------------------------------

        public void ShowMediaBrowser(bool show)
        {
            if (_mediaGroup == null) return;
            _mediaOpen = show;
            RefreshGroups();
            if (show) _mediaGroup.transform.SetAsLastSibling();
        }

        public void SetMediaStatus(string text, bool error)
        {
            if (_mediaStatus == null) return;
            _mediaStatus.text = text ?? "";
            _mediaStatus.color = error ? Danger : Muted;
            UpdateEmpty();
        }

        /// <summary>With no rows, the status message moves to the middle of the list, larger.</summary>
        private void UpdateEmpty()
        {
            if (_mediaEmpty == null || _mediaStatus == null) return;
            bool empty = _listRows.Count == 0 && !string.IsNullOrEmpty(_mediaStatus.text);
            _mediaEmpty.gameObject.SetActive(empty);
            _mediaStatus.enabled = !empty;
            if (!empty) return;
            _mediaEmpty.text = _mediaStatus.text;
            _mediaEmpty.color = _mediaStatus.color;
        }

        /// <summary>Rig gallery items as rows; a click plays the item.</summary>
        public void SetMediaItems(IReadOnlyList<KalivMediaItem> items, bool hasMore)
        {
            var rows = new List<MediaRowData>();
            if (items != null)
                foreach (var it in items)
                {
                    var item = it;
                    rows.Add(new MediaRowData { Key = item.Id, Label = DescribeMedia(item), OnClick = () => _app.PlayMedia(item) });
                }
            SetMediaRows(rows, false, hasMore);
        }

        // ---- The list: everything loaded so far, six rows visible, scrolled with the stick ----
        private readonly List<MediaRowData> _listRows = new List<MediaRowData>();
        private readonly Dictionary<string, Texture2D> _listThumbs = new Dictionary<string, Texture2D>();
        private int _listTop;
        private bool _listScroll;      // true: one long list (Stash, studios/categories); false: the rig's pages
        private bool _listHasMore;
        private bool _listLoading;
        private float _scrollRepeat;
        private bool _pagedPrev, _pagedMore;

        /// <summary>Pages, the old way: FORRIGE/FLERE ask the app (the rig's gallery).</summary>
        public void SetMediaRows(IReadOnlyList<MediaRowData> rows, bool hasPrev, bool hasMore)
        {
            _listScroll = false;
            _pagedPrev = hasPrev;
            _pagedMore = hasMore;
            ResetList(rows);
        }

        /// <summary>
        /// One long list, scrolled with either thumbstick — up/down, faster the further you
        /// push. FORRIGE/FLERE jump a screenful. Near the end, <see cref="KalivVrApp.MediaNeedMore"/>
        /// fetches the next batch, so it simply keeps going.
        /// </summary>
        public void SetMediaList(IReadOnlyList<MediaRowData> rows, bool hasMore)
        {
            _listScroll = true;
            _listHasMore = hasMore;
            _listLoading = false;
            ResetList(rows);
        }

        public void AppendMediaList(IReadOnlyList<MediaRowData> rows, bool hasMore)
        {
            if (rows != null) _listRows.AddRange(rows);
            _listHasMore = hasMore;
            _listLoading = false;
            RenderList();
        }

        private void ResetList(IReadOnlyList<MediaRowData> rows)
        {
            _listRows.Clear();
            _listThumbs.Clear();
            if (rows != null) _listRows.AddRange(rows);
            _listTop = 0;
            RenderList();
        }

        public int MediaListCount => _listRows.Count;

        private void RenderList()
        {
            int visible = _mediaRows.Count;
            _listTop = Mathf.Clamp(_listTop, 0, Math.Max(0, _listRows.Count - visible));
            for (int i = 0; i < visible; i++)
            {
                var row = _mediaRows[i];
                int idx = _listTop + i;
                row.Data = idx < _listRows.Count ? _listRows[idx] : null;
                row.Root.SetActive(row.Data != null);
                if (row.Data == null) continue;
                row.Label.text = row.Data.Label;
                row.Thumb.gameObject.SetActive(row.Data.Key != null);
                // Rows without a picture (studios, categories) start at the left edge instead
                // of leaving an empty thumbnail gap.
                bool pic = row.Data.Key != null;
                row.Label.rectTransform.anchoredPosition = new Vector2(pic ? LabelWithThumbX : 0, 0);
                row.Label.rectTransform.sizeDelta = new Vector2(pic ? LabelWithThumbW : 1030, 100);
                if (row.Data.Key != null && _listThumbs.TryGetValue(row.Data.Key, out var tex) && tex != null)
                {
                    row.Thumb.texture = tex;
                    row.Thumb.color = Color.white;
                }
                else
                {
                    row.Thumb.texture = null;
                    row.Thumb.color = Border;
                }
            }

            bool prev = _listTop > 0 || (!_listScroll && _pagedPrev);
            bool more = _listTop + visible < _listRows.Count || (_listScroll ? _listHasMore : _pagedMore);
            if (_mediaPrev != null) _mediaPrev.gameObject.SetActive(prev);
            if (_mediaMore != null) _mediaMore.gameObject.SetActive(more);
            UpdateEmpty();
            if (_listScroll && _listRows.Count > 0 && _mediaPosition != null)
                _mediaPosition.text = $"{_listTop + 1}–{Math.Min(_listRows.Count, _listTop + visible)} af {_listRows.Count}{(_listHasMore ? "+" : "")}";
            else if (_mediaPosition != null)
                _mediaPosition.text = "";

            // Nearly at the end of what is loaded: fetch more before the user gets there.
            if (_listScroll && _listHasMore && !_listLoading && _listTop + visible >= _listRows.Count - 4)
            {
                _listLoading = true;
                _app.MediaNeedMore();
            }
        }

        /// <summary>FORRIGE/FLERE in a long list: a screenful at a time. False: the app pages instead.</summary>
        public bool ScrollListPage(int direction)
        {
            int visible = _mediaRows.Count;
            if (!_listScroll)
            {
                // The rig's gallery: a page holds up to 50 items but only six rows show. Walk
                // through the loaded page first; only past its ends ask the app for the rig's
                // previous/next page (Codex P2 on #2403: items 7-50 were unreachable).
                bool inside = direction > 0 ? _listTop + visible < _listRows.Count : _listTop > 0;
                if (!inside) return false;
            }
            _listTop += direction * visible;
            RenderList();
            return true;
        }

        /// <summary>A failed fetch: allow the next scroll to try again.</summary>
        public void MediaListLoadFailed() => _listLoading = false;

        private void UpdateListScroll()
        {
            if (!_listScroll || _mediaGroup == null || !_mediaGroup.activeInHierarchy || _keyboardOpen) return;
            float y = StickY(UnityEngine.XR.XRNode.RightHand);
            float ly = StickY(UnityEngine.XR.XRNode.LeftHand);
            if (Mathf.Abs(ly) > Mathf.Abs(y)) y = ly;
            if (Mathf.Abs(y) < 0.35f) { _scrollRepeat = 0f; return; }

            if ((_scrollRepeat -= Time.unscaledDeltaTime) > 0f) return;
            // Further push, faster scroll: from ~4 to ~16 rows a second.
            float strength = Mathf.InverseLerp(0.35f, 1f, Mathf.Abs(y));
            _scrollRepeat = Mathf.Lerp(0.25f, 0.06f, strength);
            _listTop += y < 0 ? 1 : -1;   // stick down = further down the list
            RenderList();
        }

        private static float StickY(UnityEngine.XR.XRNode node)
        {
            var d = UnityEngine.XR.InputDevices.GetDeviceAtXRNode(node);
            return d.isValid && d.TryGetFeatureValue(UnityEngine.XR.CommonUsages.primary2DAxis, out Vector2 v) ? v.y : 0f;
        }

        public void SetMediaThumbnail(string key, Texture2D texture)
        {
            if (key == null) return;
            _listThumbs[key] = texture;
            foreach (var row in _mediaRows)
            {
                if (row.Data == null || row.Data.Key != key) continue;
                row.Thumb.texture = texture;
                row.Thumb.color = Color.white;
            }
        }

        /// <summary>Forget an evicted thumbnail; its row falls back to the placeholder.</summary>
        public void ClearMediaThumbnail(string key)
        {
            if (key == null || !_listThumbs.Remove(key)) return;
            foreach (var row in _mediaRows)
            {
                if (row.Data == null || row.Data.Key != key) continue;
                row.Thumb.texture = null;
                row.Thumb.color = Border;
            }
        }

        public void SetMediaSource(bool stash)
        {
            if (_srcRigImage != null) _srcRigImage.color = stash ? Elevated : Accent;
            if (_srcStashImage != null) _srcStashImage.color = stash ? Accent : Elevated;
            _stashControls?.SetActive(stash);
        }

        public void SetStashControls(string order, string studio, string tag, string query)
        {
            if (_stashOrderLabel != null) _stashOrderLabel.text = order;
            if (_stashStudioLabel != null) _stashStudioLabel.text = Short(studio ?? "STUDIE", 14);
            if (_stashTagLabel != null) _stashTagLabel.text = Short(tag ?? "KATEGORI", 14);
            if (_stashQueryLabel != null) _stashQueryLabel.text = string.IsNullOrEmpty(query) ? "SØG" : Short("\"" + query + "\"", 12);
        }

        private static string Short(string s, int max) => s.Length > max ? s.Substring(0, max - 1) + "…" : s;

        private static string DescribeMedia(KalivMediaItem item)
        {
            var sb = new StringBuilder();
            sb.Append(item.Kind == KalivMediaKind.Video ? "VIDEO" : "BILLEDE");
            sb.Append("  ·  ").Append(item.CreatedAtUtc.ToLocalTime().ToString("dd-MM-yyyy HH:mm"));
            if (item.DurationSeconds != null)
            {
                var t = TimeSpan.FromSeconds(item.DurationSeconds.Value);
                sb.Append("  ·  ").Append(t.TotalHours >= 1 ? t.ToString(@"h\:mm\:ss") : t.ToString(@"m\:ss"));
            }
            sb.Append("  ·  ").Append(FormatSize(item.SizeBytes));
            string hint = item.FormatHint;
            sb.Append("  ·  ").Append(hint ?? "format ikke understøttet");
            return sb.ToString();
        }

        private static string FormatSize(long bytes)
        {
            if (bytes >= 1L << 30) return (bytes / (double)(1L << 30)).ToString("0.0") + " GB";
            if (bytes >= 1L << 20) return (bytes / (double)(1L << 20)).ToString("0") + " MB";
            return Math.Max(1, bytes / 1024) + " KB";
        }

        private void OnMediaRow(int index)
        {
            if (index < 0 || index >= _mediaRows.Count) return;
            _mediaRows[index].Data?.OnClick?.Invoke();
        }

        /// <summary>
        /// Playback mode on/off. On: the panel disappears and only the transport strip remains;
        /// it hides itself after a few seconds of playing and comes back on the trigger or A/X.
        /// Off: the panel returns where it was.
        /// </summary>
        public void ShowTransport(bool show)
        {
            _playback = show;
            _controlsVisible = true;
            _controlsIdle = 0f;
            RefreshGroups();
        }

        // ---- Timeline ----
        private Text _timelineTime, _timelineHover;
        private Button _timelineButton;
        private RectTransform _timelineRect;
        private Image _timelineFill;
        private double _timelineLength, _timelineNow;
        private float _scrubThrottle;
        private const float TimelineWidth = 1000f;
        private const float TimelineX = 75f;

        /// <summary>Position and length, from the app's transport tick.</summary>
        public void SetTimeline(double now, double length)
        {
            _timelineNow = now;
            _timelineLength = length;
            if (_timelineTime != null)
                _timelineTime.text = length > 0 ? $"{Clock(now)} / {Clock(length)}" : "";
            if (_timelineFill != null)
            {
                float f = length > 0 ? Mathf.Clamp01((float)(now / length)) : 0f;
                _timelineFill.rectTransform.sizeDelta = new Vector2(f * TimelineWidth, 12);
                _timelineFill.enabled = f > 0.004f;   // a zero-width sliced image still draws its caps
            }
        }

        private float PointerFraction()
        {
            if (_timelineRect == null) return -1f;
            Vector3 local = _timelineRect.InverseTransformPoint(KalivVrPointer.HitPoint);
            return Mathf.Clamp01((local.x + TimelineWidth * 0.5f) / TimelineWidth);
        }

        private void SeekAtPointer()
        {
            if (_timelineLength <= 0) return;
            float f = PointerFraction();
            if (f < 0) return;
            _controlsIdle = 0f;
            _app.MediaSeekFraction(f);
            SetTimeline(f * _timelineLength, _timelineLength);   // move the fill now, not at the next tick
        }

        /// <summary>Hover shows the time under the ray; a held trigger scrubs.</summary>
        private void UpdateTimelineScrub()
        {
            if (_timelineButton == null || _timelineHover == null) return;
            bool over = _playback && _timelineButton.gameObject.activeInHierarchy &&
                        KalivVrPointer.Hovered == _timelineButton.gameObject && _timelineLength > 0;
            if (!over) { _timelineHover.text = ""; return; }

            float f = PointerFraction();
            _timelineHover.text = Clock(f * _timelineLength);
            var hp = _timelineHover.rectTransform.anchoredPosition;
            _timelineHover.rectTransform.anchoredPosition = new Vector2(TimelineX - TimelineWidth * 0.5f + f * TimelineWidth, hp.y);
            _controlsIdle = 0f;   // pointing at the timeline counts as using the controls

            bool held = Button(UnityEngine.XR.XRNode.RightHand, UnityEngine.XR.CommonUsages.triggerButton) ||
                        Button(UnityEngine.XR.XRNode.LeftHand, UnityEngine.XR.CommonUsages.triggerButton);
            if (!held) { _scrubThrottle = 0f; return; }
            if ((_scrubThrottle += Time.unscaledDeltaTime) < 0.2f) return;
            _scrubThrottle = 0f;
            SeekAtPointer();
        }

        /// <summary>
        /// Hidden while the splash plays, so the splash is the first and only thing seen; on
        /// release the panel appears in front of wherever the user now looks.
        /// </summary>
        public void SetSuppressed(bool suppressed)
        {
            if (_canvas == null) return;
            _canvas.gameObject.SetActive(!suppressed);
            if (!suppressed && _placed) PlaceInFront();
        }

        private static string Clock(double seconds)
        {
            var t = TimeSpan.FromSeconds(Math.Max(0, seconds));
            return t.TotalHours >= 1 ? t.ToString(@"h\:mm\:ss") : t.ToString(@"m\:ss");
        }

        private readonly List<GameObject> _chrome = new List<GameObject>();
        private readonly List<GameObject> _brand = new List<GameObject>();
        private bool _playback;
        private bool _controlsVisible = true;
        private float _controlsIdle;
        private bool _transportPlaying;
        private bool _prevShowButton;
        private bool _prevTrigger;
        private const float ControlsHideAfter = 6f;

        /// <summary>Controls during playback, SkyPlayer-style: out of the way until asked for.</summary>
        private void UpdatePlaybackControls()
        {
            if (!_playback) return;
            bool show = Button(UnityEngine.XR.XRNode.RightHand, UnityEngine.XR.CommonUsages.primaryButton) ||
                        Button(UnityEngine.XR.XRNode.LeftHand, UnityEngine.XR.CommonUsages.primaryButton);
            bool trigger = Button(UnityEngine.XR.XRNode.RightHand, UnityEngine.XR.CommonUsages.triggerButton) ||
                           Button(UnityEngine.XR.XRNode.LeftHand, UnityEngine.XR.CommonUsages.triggerButton);

            if (show && !_prevShowButton)
            {
                // A/X toggles: show the strip, or put it away at once.
                _controlsVisible = !_controlsVisible;
                _controlsIdle = 0f;
                RefreshGroups();
            }
            else if (trigger && !_prevTrigger)
            {
                // The trigger only ever brings the strip back; a click ON it is a button press.
                _controlsIdle = 0f;
                if (!_controlsVisible) { _controlsVisible = true; RefreshGroups(); }
            }
            _prevShowButton = show;
            _prevTrigger = trigger;

            // Paused stays visible — you are about to do something. Playing hides after a while.
            if (_controlsVisible && _transportPlaying && !_confirmOpen && !_keyboardOpen)
            {
                if ((_controlsIdle += Time.unscaledDeltaTime) > ControlsHideAfter)
                {
                    _controlsVisible = false;
                    RefreshGroups();
                }
            }
            else
            {
                _controlsIdle = 0f;
            }
        }

        private static bool Button(UnityEngine.XR.XRNode node, UnityEngine.XR.InputFeatureUsage<bool> usage)
        {
            var d = UnityEngine.XR.InputDevices.GetDeviceAtXRNode(node);
            return d.isValid && d.TryGetFeatureValue(usage, out bool v) && v;
        }

        public void SetTransportInfo(string info, bool playing)
        {
            _transportPlaying = playing;
            if (_transportInfo != null) _transportInfo.text = info ?? "";
            if (_transportPlay != null) _transportPlay.text = playing ? "PAUSE" : "AFSPIL";
        }

        // =====================================================================================
        // Helpers
        // =====================================================================================

        private void CycleModel()
        {
            if (_models.Count == 0) { _app.RefreshModels(); return; }
            _modelIndex = (_modelIndex + 1) % _models.Count;
            _app.SelectModel(_models[_modelIndex]);
            RefreshModelLabel();
        }

        private void RefreshModelLabel()
        {
            if (_modelLabel == null) return;
            _modelLabel.text = _models.Count == 0 ? "MODEL · ingen" : "MODEL · " + _models[_modelIndex];
        }

        private static GameObject Group(string name, Transform parent)
        {
            var go = new GameObject(name, typeof(RectTransform));
            go.transform.SetParent(parent, false);
            return go;
        }

        private static Image AddImage(Transform parent, string name, Vector2 size, Vector2 pos, Color color)
        {
            var go = new GameObject(name, typeof(Image));
            go.transform.SetParent(parent, false);
            var image = go.GetComponent<Image>();
            image.color = color;
            Round(image, 14);
            var rt = image.rectTransform;
            rt.sizeDelta = size;
            rt.anchoredPosition = pos;
            return image;
        }

        private static Text AddText(Transform parent, string value, int size, Color color,
                                    TextAnchor anchor, Vector2 box, Vector2 pos,
                                    FontStyle style = FontStyle.Normal)
        {
            var go = new GameObject("Text", typeof(Text));
            go.transform.SetParent(parent, false);
            var text = go.GetComponent<Text>();
            text.font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
            text.fontSize = size;
            text.fontStyle = style;
            text.color = color;
            text.alignment = anchor;
            // Plain text by default: labels show rig and Stash strings (model, scene, studio,
            // source names) that must not be read as markup. Only the transcript and the
            // confirmation card opt back in, and they escape every rig string.
            text.supportRichText = false;
            text.text = value;
            text.raycastTarget = false;
            var rt = text.rectTransform;
            rt.sizeDelta = box;
            rt.anchoredPosition = pos;
            return text;
        }

        private static InputField AddInput(Transform parent, string name, string placeholder,
                                           Vector2 size, Vector2 pos)
        {
            var root = new GameObject(name, typeof(Image), typeof(InputField), typeof(BoxCollider));
            root.transform.SetParent(parent, false);
            var image = root.GetComponent<Image>();
            image.color = Elevated;
            Round(image, 14);
            var rt = image.rectTransform;
            rt.sizeDelta = size;
            rt.anchoredPosition = pos;

            var outline = root.AddComponent<Outline>();
            outline.effectColor = Border;
            outline.effectDistance = new Vector2(1.5f, -1.5f);

            var text = AddText(root.transform, "", 18, TextMain, TextAnchor.MiddleLeft,
                new Vector2(size.x - 36, size.y - 12), Vector2.zero);
            var hint = AddText(root.transform, placeholder, 18, Muted, TextAnchor.MiddleLeft,
                new Vector2(size.x - 36, size.y - 12), Vector2.zero);

            var input = root.GetComponent<InputField>();
            input.textComponent = text;
            input.placeholder = hint;
            input.lineType = InputField.LineType.SingleLine;

            var collider = root.GetComponent<BoxCollider>();
            collider.size = new Vector3(size.x, size.y, 60f);
            return input;
        }

        private static Button AddButton(Transform parent, string label, Vector2 size, Vector2 pos,
                                        Color color, UnityEngine.Events.UnityAction click)
        {
            var root = new GameObject(string.IsNullOrEmpty(label) ? "Button" : label,
                typeof(Image), typeof(Button), typeof(BoxCollider));
            root.transform.SetParent(parent, false);
            var image = root.GetComponent<Image>();
            image.color = color;
            Round(image, 14);
            var rt = image.rectTransform;
            rt.sizeDelta = size;
            rt.anchoredPosition = pos;

            AddText(root.transform, label, 15, color == Accent ? OnAccent : TextMain,
                TextAnchor.MiddleCenter, size, Vector2.zero, FontStyle.Bold);

            var button = root.GetComponent<Button>();
            button.targetGraphic = image;
            // Hover in design v2.1's electric blue: the button lights up under the ray.
            var colors = button.colors;
            colors.normalColor = Color.white;
            colors.highlightedColor = new Color(0.80f, 0.93f, 1f, 1f);
            colors.pressedColor = new Color(0.62f, 0.86f, 1f, 1f);
            colors.selectedColor = Color.white;
            colors.fadeDuration = 0.08f;
            button.colors = colors;
            if (color == Elevated || color == Surface)
            {
                var edge = root.AddComponent<Outline>();
                edge.effectColor = new Color(Glow.r, Glow.g, Glow.b, 0.30f);
                edge.effectDistance = new Vector2(1.2f, -1.2f);
            }
            button.onClick.AddListener(click);

            var collider = root.GetComponent<BoxCollider>();
            collider.size = new Vector3(size.x, size.y, 60f);
            return button;
        }

        // =====================================================================================
        // Design v2.1 helpers: rounded corners, the menu backdrop, icons
        // =====================================================================================

        private static readonly Dictionary<int, Sprite> RoundedCache = new Dictionary<int, Sprite>();

        /// <summary>
        /// A white rounded-rectangle sprite, 9-sliced so any size keeps the same corner radius
        /// (design tokens: 14 px buttons, 22 px panels). Generated once per radius — no asset.
        /// </summary>
        private static Sprite Rounded(int radius)
        {
            if (RoundedCache.TryGetValue(radius, out var cached) && cached != null) return cached;
            int size = radius * 2 + 4;
            var tex = new Texture2D(size, size, TextureFormat.RGBA32, false)
            {
                wrapMode = TextureWrapMode.Clamp,
                filterMode = FilterMode.Bilinear,
                name = "Rounded" + radius,
            };
            var px = new Color32[size * size];
            float r = radius;
            for (int y = 0; y < size; y++)
            for (int x = 0; x < size; x++)
            {
                // Distance to the nearest corner centre, only inside the corner squares.
                float cx = x < radius ? radius : (x >= size - radius ? size - radius - 1 : x);
                float cy = y < radius ? radius : (y >= size - radius ? size - radius - 1 : y);
                float d = Mathf.Sqrt((x - cx) * (x - cx) + (y - cy) * (y - cy));
                float a = Mathf.Clamp01(r - d + 0.5f);   // one pixel of anti-aliasing
                px[y * size + x] = new Color32(255, 255, 255, (byte)(a * 255));
            }
            tex.SetPixels32(px);
            tex.Apply(false, true);
            var border = new Vector4(radius + 1, radius + 1, radius + 1, radius + 1);
            var sprite = Sprite.Create(tex, new Rect(0, 0, size, size), new Vector2(0.5f, 0.5f), 100f, 0,
                SpriteMeshType.FullRect, border);
            RoundedCache[radius] = sprite;
            return sprite;
        }

        private static void Round(Image image, int radius)
        {
            if (image == null) return;
            image.sprite = Rounded(radius);
            image.type = Image.Type.Sliced;
        }

        /// <summary>
        /// The panel's backdrop: design v2.1's menu art (a flat 2:1 crop of the approved splash),
        /// cropped to the panel's shape, under a deep-blue veil so text stays readable.
        /// Rounded by masking with the panel's own rounded background.
        /// </summary>
        private static void DecorateBackground(Image bg)
        {
            // First headset look (15 Nov): the splash art behind the controls was too busy —
            // the figure and the big wordmark competed with every button. The art belongs to the
            // splash; the panel gets SkyPlayer's treatment instead: a quiet vertical gradient
            // with one soft glow, here in design v2.1's blues.
            Round(bg, 22);
            var mask = bg.gameObject.AddComponent<Mask>();
            mask.showMaskGraphic = true;
            var size = bg.rectTransform.sizeDelta;

            var grad = new GameObject("Gradient", typeof(RawImage));
            grad.transform.SetParent(bg.transform, false);
            var g = grad.GetComponent<RawImage>();
            g.texture = VerticalGradient(Surface, CanvasBg);
            g.raycastTarget = false;
            g.rectTransform.sizeDelta = size;

            var glowGo = new GameObject("Glow", typeof(RawImage));
            glowGo.transform.SetParent(bg.transform, false);
            var glow = glowGo.GetComponent<RawImage>();
            glow.texture = RadialGlow(new Color(Glow.r, Glow.g, Glow.b, 0.16f));
            glow.raycastTarget = false;
            glow.rectTransform.sizeDelta = new Vector2(size.x * 1.1f, size.y * 0.9f);
            glow.rectTransform.anchoredPosition = new Vector2(0, size.y * 0.42f);

            var rim = bg.gameObject.AddComponent<Outline>();
            rim.effectColor = new Color(Glow.r, Glow.g, Glow.b, 0.55f);
            rim.effectDistance = new Vector2(2f, -2f);
        }

        private static Texture2D VerticalGradient(Color top, Color bottom)
        {
            const int h = 64;
            var t = new Texture2D(2, h, TextureFormat.RGBA32, false) { wrapMode = TextureWrapMode.Clamp, filterMode = FilterMode.Bilinear };
            for (int y = 0; y < h; y++)
            {
                var c = Color.Lerp(bottom, top, y / (float)(h - 1));
                t.SetPixel(0, y, c);
                t.SetPixel(1, y, c);
            }
            t.Apply(false, true);
            return t;
        }

        private static Texture2D RadialGlow(Color centre)
        {
            const int n = 128;
            var t = new Texture2D(n, n, TextureFormat.RGBA32, false) { wrapMode = TextureWrapMode.Clamp, filterMode = FilterMode.Bilinear };
            for (int y = 0; y < n; y++)
            for (int x = 0; x < n; x++)
            {
                float dx = (x + 0.5f) / n * 2f - 1f, dy = (y + 0.5f) / n * 2f - 1f;
                float f = Mathf.Clamp01(1f - Mathf.Sqrt(dx * dx + dy * dy));
                f = f * f * (3f - 2f * f);   // smoothstep: no visible edge
                t.SetPixel(x, y, new Color(centre.r, centre.g, centre.b, centre.a * f));
            }
            t.Apply(false, true);
            return t;
        }

        /// <summary>
        /// Put one of design v2.1's line icons at the left of a button and nudge its label
        /// right. Missing icon → the button simply stays text-only.
        /// </summary>
        private static void AddIcon(Button button, string icon)
        {
            if (button == null) return;
            var tex = Resources.Load<Texture2D>("Branding/Icons/" + icon);
            if (tex == null) return;
            var rt = (RectTransform)button.transform;
            float h = rt.sizeDelta.y;
            float s = Mathf.Round(h * 0.55f);
            var go = new GameObject("Icon", typeof(RawImage));
            go.transform.SetParent(button.transform, false);
            var img = go.GetComponent<RawImage>();
            img.texture = tex;
            img.raycastTarget = false;
            bool onGold = button.targetGraphic is Image bi && bi.color == Accent;
            img.color = onGold ? OnAccent : Color.white;
            img.rectTransform.sizeDelta = new Vector2(s, s);
            var label = button.GetComponentInChildren<Text>();
            bool iconOnly = label == null || string.IsNullOrEmpty(label.text);
            img.rectTransform.anchoredPosition = iconOnly ? Vector2.zero : new Vector2(-rt.sizeDelta.x * 0.5f + s * 0.5f + 12f, 0);
            if (!iconOnly)
            {
                label.rectTransform.anchoredPosition = new Vector2(s * 0.5f + 4f, 0);
                label.rectTransform.sizeDelta = new Vector2(rt.sizeDelta.x - s - 20f, h);
            }
        }

        private static Color Hex(string value)
        {
            ColorUtility.TryParseHtmlString(value, out Color color);
            return color;
        }
    }
}
