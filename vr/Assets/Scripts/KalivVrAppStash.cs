using System;
using System.Collections.Generic;
using SkyPlayer.Engine;
using UnityEngine;

namespace Kaliv.VR
{
    /// <summary>
    /// STASH in the media browser: SkyPlayer's library — order pills, studio and category,
    /// search, ROULETTE, resume — played in Kaliv VR's own engine, with RUM (the AR background
    /// key) on top.
    ///
    /// The Stash server is a DIFFERENT MACHINE from the rig. Nothing here uses the rig's
    /// address or token: the companion is found with its own UDP discovery (FIND STASH, the
    /// same probe as SkyPlayer's FIND SERVER) and its address is kept separately. The rig can
    /// be down while Stash works, and the other way round.
    /// </summary>
    public sealed partial class KalivVrApp
    {
        private const string StashUrlKey = "kaliv.vr.stash.url";
        private const string KeyPrefsKey = "kaliv.vr.key";

        private KalivStashClient _stash;
        // Source + request identities live in a pure, unit-tested class (KalivStash.cs).
        private readonly KalivMediaGenerations _gen = new KalivMediaGenerations();
        private bool _stashSource => _gen.StashActive;
        private KalivStashOrder _stashOrder = KalivStashOrder.Newest;
        private string _stashQuery;
        private KalivStashFacet _stashStudio, _stashTag;
        private int _stashPage = 1;
        private string _stashSeed;
        private int _stashCount;
        private KalivStashScene _stashPlaying;
        private float _stashProgressTimer;
        // Decoded thumbnails, bounded by KalivStash.ThumbBudgetBytes (ChatGPT P2 on #2403).
        // Owned in one place under the budget; every evicted, replaced or released texture is
        // destroyed exactly once (KalivOwnedThumbs, Claude C9).
        private KalivOwnedThumbs<Texture2D> _stashThumbs;
        private readonly KalivFetchQueue<(string key, string url)> _stashThumbQueue =
            new KalivFetchQueue<(string, string)>(KalivStash.ThumbMaxConcurrent);

        private BackgroundKeySettings _key = SkyPlayerKeyDefaults();

        // The engine's defaults differ from SkyPlayer's in one place: SkyPlayer starts on
        // hole-fill 2 ("HÅR BLØD", soften 0.65), the engine on 1 (0.45). Start where SkyPlayer
        // starts so the same video keys the same way in both apps.
        private static BackgroundKeySettings SkyPlayerKeyDefaults()
        {
            var key = BackgroundKeySettings.Default;
            key.DetailMode = 2;
            return key;
        }
        private bool _pipetActive;

        private static readonly string[] KeyModeLabels =
            { "AUTO BG", "SORT BG", "HVID BG", "GRØN BG", "GRÅ/BLÅ", "RØD BG", "LILLA BG", "PIPET" };
        private static readonly string[] DetailLabels = { "HUL-FIX FRA", "HUL-FIX LET", "HUL-FIX", "HUL-FIX STÆRK" };

        private void InitializeStash()
        {
            _stashThumbs = new KalivOwnedThumbs<Texture2D>(KalivStash.ThumbBudgetBytes, t => { if (t != null) Destroy(t); });
            _rigThumbs = new KalivOwnedThumbs<Texture2D>(KalivStash.ThumbBudgetBytes, t => { if (t != null) Destroy(t); });
            _stash = gameObject.AddComponent<KalivStashClient>();
            _stash.BaseUrl = PlayerPrefs.GetString(StashUrlKey, "");
            _gen.Restore(PlayerPrefs.GetInt(MediaSourceKey, 0) == 1);
            LoadKey();
        }

        // =====================================================================================
        // Browsing
        // =====================================================================================

        public void MediaShowStash()
        {
            _gen.ShowStash();   // late rig gallery replies and thumbnails must not reach Stash
            ReleaseRigThumbs();
            PlayerPrefs.SetInt(MediaSourceKey, 1);
            PlayerPrefs.Save();
            _panel.SetMediaSource(true);
            UpdateStashControls();
            if (string.IsNullOrWhiteSpace(_stash.BaseUrl)) { StashFind(); return; }
            StashLoad(1);
        }

        /// <summary>FIND STASH: the companion answers SkyPlayer's own UDP probe.</summary>
        public void StashFind()
        {
            _panel.SetMediaRows(new List<KalivVrPanel.MediaRowData>(), false, false);
            _panel.SetMediaStatus("Leder efter Stash-serveren på netværket …", false);
            int epoch = _gen.BeginStashList();
            StartCoroutine(_stash.Discover(4f, url =>
            {
                if (!StashCurrent(epoch)) return;   // left Stash, or a newer action won
                if (url == null)
                {
                    _panel.SetMediaStatus(
                        "Ingen Stash-server svarede. Kører SkyPlayer-companion på Stash-serveren, og er UDP 8098 åben i dens firewall?", true);
                    return;
                }
                _stash.BaseUrl = url;
                PlayerPrefs.SetString(StashUrlKey, url);
                PlayerPrefs.Save();
                _panel.SetMediaStatus($"Stash-server fundet: {url}", false);
                StashLoad(1);
            }));
        }

        public void StashCycleOrder()
        {
            _stashOrder = (KalivStashOrder)(((int)_stashOrder + 1) % KalivStash.OrderLabels.Length);
            UpdateStashControls();
            StashLoad(1);
        }

        public void StashSearch()
        {
            _panel.RequestText("SØG I STASH", _stashQuery ?? "", 120, "SØG", text =>
            {
                _stashQuery = string.IsNullOrWhiteSpace(text) ? null : text.Trim();
                UpdateStashControls();
                StashLoad(1);
            });
        }

        /// <summary>
        /// Pick a studio or a category. Counts are scoped to the other filter, so a choice can
        /// never lead to an empty list — SkyPlayer's faceted filter, served by the companion.
        /// </summary>
        public void StashPickFacet(bool studios)
        {
            string scope = studios ? _stashTag?.Id : _stashStudio?.Id;
            _panel.SetMediaStatus(studios ? "Henter studier …" : "Henter kategorier …", false);
            // The facet picker replaces the list, so it ADVANCES the list generation: a list
            // load still in flight, or an older facet request, can no longer overwrite it.
            int epoch = _gen.BeginStashList();
            StartCoroutine(_stash.Facets(studios, scope, facets =>
            {
                if (!StashCurrent(epoch)) return;
                _facetList = facets;
                _facetStudios = studios;
                ShowFacetPage(0);
            }, error => { if (StashCurrent(epoch)) _panel.SetMediaStatus(error, true); }));
        }

        private List<KalivStashFacet> _facetList;
        private bool _facetStudios;
        private int _facetPage;

        private void ShowFacetPage(int page)
        {
            _facetPage = 0;
            var rows = new List<KalivVrPanel.MediaRowData>
            {
                new KalivVrPanel.MediaRowData
                {
                    Label = _facetStudios ? "ALLE STUDIER" : "ALLE KATEGORIER",
                    OnClick = () => ChooseFacet(null),
                },
            };
            foreach (var facet in _facetList)
            {
                var f = facet;
                // A studio or category with no scenes (within the other filter) can only lead to
                // an empty list — third headset look: "Adult Prime · 0 scener".
                if (f.SceneCount <= 0) continue;
                rows.Add(new KalivVrPanel.MediaRowData
                {
                    Label = $"{f.Name}  ·  {f.SceneCount} scener",
                    OnClick = () => ChooseFacet(f),
                });
            }
            _facetPicking = true;
            _panel.SetMediaList(rows, false);   // the whole list, scrolled with the stick
            _panel.SetMediaStatus(_facetStudios ? "Vælg et studie." : "Vælg en kategori.", false);
        }

        private bool _facetPicking;

        private void ChooseFacet(KalivStashFacet f)
        {
            _facetPicking = false;
            if (_facetStudios) _stashStudio = f; else _stashTag = f;
            UpdateStashControls();
            StashLoad(1);
        }

        private void UpdateStashControls() =>
            _panel.SetStashControls(KalivStash.OrderLabels[(int)_stashOrder], _stashStudio?.Name, _stashTag?.Name, _stashQuery);

        /// <summary>FORRIGE/FLERE: through the studio/category list while it is shown, else through scenes.</summary>
        private void StashPageStep(int step)
        {
            if (_facetPicking) { ShowFacetPage(_facetPage + step); return; }
            if (_stashPage + step >= 1) StashLoad(_stashPage + step);
        }


        /// <summary>
        /// A Stash callback may only touch the browser while Stash is still the active source AND
        /// its generation is current. MediaShowRig bumps the generation, so a late Stash reply can
        /// neither overwrite the rig list nor start playback (ChatGPT P2 on #2403).
        /// </summary>
        private bool StashCurrent(int epoch) => _gen.StashCurrent(epoch);

        /// <summary>Leaving Stash: invalidate every in-flight Stash request and free its thumbnails.</summary>
        private void LeaveStash()
        {
            _gen.ShowRig();
            _facetPicking = false;
            ReleaseStashThumbs();
        }

        /// <summary>
        /// Start the list over (new filter, order or search): batch 1, a new shuffle. Further
        /// batches come from <see cref="StashLoadMore"/> as the list is scrolled — one endless list.
        /// </summary>
        private void StashLoad(int page)
        {
            _facetPicking = false;
            _stashSeed = UnityEngine.Random.Range(1, 99_999_999).ToString();
            _stashPage = 1;
            int epoch = _gen.BeginStashList();
            _panel.SetMediaStatus("Henter fra Stash …", false);

            StartCoroutine(_stash.Scenes(_stashOrder, _stashQuery, _stashStudio?.Id, _stashTag?.Id, 1, _stashSeed,
                result =>
                {
                    if (!StashCurrent(epoch)) return;   // a newer filter won, or Stash was left
                    ReleaseStashThumbs();
                    _stashCount = result.Count;
                    _panel.SetMediaList(StashRows(result.Scenes), KalivStash.PageSize < _stashCount);
                    _panel.SetMediaStatus(_stashCount == 0
                        ? "Ingen scener matcher filtrene."
                        : $"{_stashCount} scener  ·  scroll med pinden", false);
                    StashThumbs(result.Scenes, epoch);
                },
                error => { if (StashCurrent(epoch)) _panel.SetMediaStatus(error, true); }));
        }

        /// <summary>The next batch, same seed — so a shuffled list continues without repeats.</summary>
        private void StashLoadMore()
        {
            if (_facetPicking) return;
            int epoch = _gen.StashGen;
            int page = _stashPage + 1;
            StartCoroutine(_stash.Scenes(_stashOrder, _stashQuery, _stashStudio?.Id, _stashTag?.Id, page, _stashSeed,
                result =>
                {
                    if (!StashCurrent(epoch)) return;
                    _stashPage = page;
                    _stashCount = result.Count;
                    _panel.AppendMediaList(StashRows(result.Scenes), page * KalivStash.PageSize < _stashCount);
                    StashThumbs(result.Scenes, epoch);
                },
                error =>
                {
                    if (!StashCurrent(epoch)) return;
                    _panel.MediaListLoadFailed();
                    _panel.SetMediaStatus(error, true);
                }));
        }

        private List<KalivVrPanel.MediaRowData> StashRows(IEnumerable<KalivStashScene> scenes)
        {
            var rows = new List<KalivVrPanel.MediaRowData>();
            foreach (var s in scenes)
            {
                var scene = s;
                rows.Add(new KalivVrPanel.MediaRowData
                {
                    Key = "stash:" + scene.Id,
                    Label = KalivStash.Describe(scene),
                    OnClick = () => StashPlay(scene),
                });
            }
            return rows;
        }

        /// <summary>Queue the batch's thumbnails; at most KalivStash.ThumbMaxConcurrent download at once.</summary>
        private void StashThumbs(IEnumerable<KalivStashScene> scenes, int epoch)
        {
            foreach (var s in scenes) _stashThumbQueue.Enqueue(("stash:" + s.Id, s.ThumbnailUrl), epoch);
            PumpStashThumbs(epoch);
        }

        private void PumpStashThumbs(int epoch)
        {
            foreach (var (key, url) in _stashThumbQueue.Next(StashCurrent))   // stale jobs are skipped
                StartCoroutine(StashThumbOne(key, url, epoch));
        }

        private System.Collections.IEnumerator StashThumbOne(string key, string url, int epoch)
        {
            Texture2D received = null;
            yield return _stash.Thumbnail(url, tex => received = tex);
            _stashThumbQueue.Done();
            if (received != null)
            {
                if (!StashCurrent(epoch)) Destroy(received);
                else KeepThumb(_stashThumbs, key, received);
            }
            PumpStashThumbs(_gen.StashGen);
        }

        /// <summary>
        /// Shared by Stash and rig thumbnails: the owner keeps the texture under the decoded
        /// budget and destroys what it evicts or replaces; the panel only borrows it.
        /// </summary>
        private void KeepThumb(KalivOwnedThumbs<Texture2D> owner, string key, Texture2D tex)
        {
            var gone = new List<string>();
            bool kept = owner.Keep(key, tex, KalivStash.DecodedBytes(tex.width, tex.height), gone);
            foreach (var k in gone) _panel.ClearMediaThumbnail(k);
            if (kept) _panel.SetMediaThumbnail(key, tex);
        }

        /// <summary>Thumbnails of the previous list are freed when a new one starts: a headset's RAM is not a desktop's.</summary>
        private void ReleaseStashThumbs()
        {
            _stashThumbs.Release();
            _stashThumbQueue.Clear();
        }

        // ---- rig gallery thumbnails: owned, budgeted and throttled like Stash's (Claude C8/C9) ----

        private KalivOwnedThumbs<Texture2D> _rigThumbs;
        private readonly KalivFetchQueue<KalivMediaItem> _rigThumbQueue =
            new KalivFetchQueue<KalivMediaItem>(KalivStash.ThumbMaxConcurrent);

        /// <summary>A new rig page, a switch to Stash or a forgotten rig frees every rig thumbnail.</summary>
        private void ReleaseRigThumbs()
        {
            _rigThumbs.Release();
            _rigThumbQueue.Clear();
        }

        /// <summary>Queue a rig page's thumbnails; at most ThumbMaxConcurrent download at once.</summary>
        private void RigThumbs(IEnumerable<KalivMediaItem> items, int epoch)
        {
            foreach (var item in items)
                if (item?.ThumbnailPath != null) _rigThumbQueue.Enqueue(item, epoch);
            PumpRigThumbs(epoch);
        }

        private void PumpRigThumbs(int epoch)
        {
            foreach (var item in _rigThumbQueue.Next(RigMediaCurrent))
            {
                var it = item;
                StartCoroutine(_client.MediaThumbnail(BaseUrl, Token, it,
                    tex =>
                    {
                        _rigThumbQueue.Done();
                        if (tex != null)
                        {
                            if (RigMediaCurrent(epoch)) KeepThumb(_rigThumbs, it.Id, tex);
                            else Destroy(tex);   // stale: never shown, never kept
                        }
                        PumpRigThumbs(_gen.RigGen);
                    },
                    _ => { _rigThumbQueue.Done(); PumpRigThumbs(_gen.RigGen); }));
            }
        }

        /// <summary>ROULETTE: just start something, within the active filters.</summary>
        // Roulette does not touch the list, so it gets its own ticket instead of advancing the
        // list generation: only the NEWEST roulette may play, and only while Stash is current.
        public void StashRoulette()
        {
            _panel.SetMediaStatus("Roulette …", false);
            var (epoch, ticket) = _gen.BeginRoulette();
            StartCoroutine(_stash.Random(_stashQuery, _stashStudio?.Id, _stashTag?.Id,
                scene => { if (_gen.RouletteCurrent(epoch, ticket)) StashPlay(scene); },
                error => { if (_gen.RouletteCurrent(epoch, ticket)) _panel.SetMediaStatus(error, true); }));
        }

        // =====================================================================================
        // Playback, resume
        // =====================================================================================

        /// <summary>
        /// Stream straight from the companion: unlike the rig's gallery it needs no token, so
        /// the engine can open the URL itself — no download first. Resumes where it was left.
        /// </summary>
        private void StashPlay(KalivStashScene scene)
        {
            if (scene == null) return;
            CloseMedia();
            _stashPlaying = scene;
            _stashProgressTimer = 0f;
            double resume = KalivStash.ResumeFrom(scene);
            // Anders' library is VR180 side-by-side: every Stash video starts there, whatever
            // the file name suggests. FORMAT still cycles from it.
            _mediaFormatIndex = Array.IndexOf(SkyPlayerFormats, StashStartFormat);
            _renderEngine.OpenMedia(scene.StreamUrl, StashStartFormat, resume);
            _resumeTarget = resume;
            _resumeDeadline = Time.realtimeSinceStartup + 20f;
            _renderEngine.SetMediaScreenAsGazeTarget(true);
            _mediaOpen = true;
            _panel.ShowMediaBrowser(false);
            _panel.ShowTransport(true);
            ApplyKey();
            UpdateTransport();
            _panel.SetStatus(resume > 0 ? $"Fortsætter {scene.Title} fra {Clock(resume)}" : scene.Title, false);
        }

        private const string StashStartFormat = "VR180_SBS";
        private double _resumeTarget;
        private float _resumeDeadline;

        /// <summary>
        /// The engine seeks to the resume point only if the stream reports its length the
        /// moment it is ready; over HTTP that can come a little later, and the video then
        /// starts from 0:00. Once the length is known, check, and seek ourselves if needed.
        /// </summary>
        private void ResumeCheck()
        {
            if (_resumeTarget <= 0) return;
            if (Time.realtimeSinceStartup > _resumeDeadline) { _resumeTarget = 0; return; }
            if (_renderEngine.MediaLength <= 0 || _renderEngine.MediaTime <= 0.3) return;
            double target = _resumeTarget;
            _resumeTarget = 0;
            if (target >= _renderEngine.MediaLength - 2) return;
            double gap = target - _renderEngine.MediaTime;
            if (gap > 5) _renderEngine.SeekMediaRelative(gap);
        }

        private void StashProgressTick()
        {
            ResumeCheck();
            if (_stashPlaying == null) return;
            if ((_stashProgressTimer += Time.unscaledDeltaTime) < 15f) return;
            _stashProgressTimer = 0f;
            StashReportProgress(finished: false);
        }

        /// <summary>Resume is local-first on the companion — nothing is written to Stash itself.</summary>
        private void StashReportProgress(bool finished)
        {
            var scene = _stashPlaying;
            if (scene == null || _stash == null) return;
            double pos = _renderEngine.MediaTime, len = _renderEngine.MediaLength;
            if (!finished && pos < 5) return;   // nothing worth remembering yet
            StartCoroutine(_stash.Progress(scene.Id, finished ? 0 : pos, len, finished));
        }

        // =====================================================================================
        // RUM — the AR background key
        // =====================================================================================

        public void KeyToggle()
        {
            _key.Enabled = !_key.Enabled;
            if (_key.Enabled && !_renderEngine.MediaIsImmersive)
                _panel.SetStatus("RUM virker kun på 180°/360°-video — skift FORMAT, hvis den er forkert.", true);
            ApplyKey();
        }

        public void KeyAdjust(int direction)
        {
            _key.Threshold = Mathf.Clamp(_key.Threshold + direction * 0.02f, 0.02f, 0.95f);
            ApplyKey();
        }

        public void KeyCycleMode()
        {
            _key.Mode = (_key.Mode + 1) % KeyModeLabels.Length;
            _pipetActive = _key.Mode == 7;
            ApplyKey();
        }

        public void KeyCycleDetail()
        {
            _key.DetailMode = (_key.DetailMode + 1) % DetailLabels.Length;
            ApplyKey();
        }

        /// <summary>
        /// PIPET: take the colour where you are looking and key exactly that. A green screen is
        /// easy because it is one colour; picking the wall's colour makes any backdrop that case.
        /// </summary>
        public void KeyPipette()
        {
            if (!_renderEngine.TrySampleMediaKeyColor(out Color c))
            {
                _panel.SetStatus("PIPET: kig på baggrunden i en 180°/360°-video, og tryk igen.", true);
                return;
            }
            _key.KeyColor = c;
            _key.Mode = 7;
            _key.Enabled = true;
            _pipetActive = true;
            ApplyKey();
            _panel.SetStatus("PIPET: farven er valgt — juster med KEY − / KEY +.", false);
        }

        private void ApplyKey()
        {
            _renderEngine.ApplyMediaBackgroundKey(_key);
            _panel.SetKeyState(_key.Enabled, KeyModeLabels[Mathf.Clamp(_key.Mode, 0, 7)], _key.Threshold,
                DetailLabels[Mathf.Clamp(_key.DetailMode, 0, 3)], _pipetActive, _renderEngine.MediaIsImmersive);
            SaveKey();
        }

        private void SaveKey()
        {
            PlayerPrefs.SetString(KeyPrefsKey, KalivJson.Serialize(new Dictionary<string, object>
            {
                ["threshold"] = (double)_key.Threshold,
                ["mode"] = (long)_key.Mode,
                ["detail"] = (long)_key.DetailMode,
                ["spill"] = (long)_key.SpillMode,
                ["r"] = (double)_key.KeyColor.r, ["g"] = (double)_key.KeyColor.g, ["b"] = (double)_key.KeyColor.b,
            }));
        }

        /// <summary>Key settings survive a restart; RUM itself always starts off, so a video never opens keyed by surprise.</summary>
        private void LoadKey()
        {
            var o = KalivJson.TryParseObject(PlayerPrefs.GetString(KeyPrefsKey, ""));
            if (o == null) return;
            _key.Threshold = Mathf.Clamp((float)KalivJson.Num(o, "threshold", _key.Threshold), 0.02f, 0.95f);
            _key.Mode = Mathf.Clamp(KalivJson.Int(o, "mode", _key.Mode), 0, 7);
            _key.DetailMode = Mathf.Clamp(KalivJson.Int(o, "detail", _key.DetailMode), 0, 3);
            _key.SpillMode = Mathf.Clamp(KalivJson.Int(o, "spill", _key.SpillMode), 0, 3);
            _key.KeyColor = new Color((float)KalivJson.Num(o, "r", _key.KeyColor.r),
                (float)KalivJson.Num(o, "g", _key.KeyColor.g), (float)KalivJson.Num(o, "b", _key.KeyColor.b), 1f);
            _key.Enabled = false;
            _pipetActive = _key.Mode == 7;
        }
    }
}
