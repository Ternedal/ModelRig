using System;
using System.Collections.Generic;
using System.Text;

namespace Kaliv.VR
{
    /// <summary>One Stash scene, as the SkyPlayer companion reports it.</summary>
    public sealed class KalivStashScene
    {
        public string Id;
        public string Title;
        public int DurationSeconds;
        public int ResumeSeconds;
        public bool Favorite;
        public bool Watched;
        public string Studio;
        public string ThumbnailUrl;
        public string StreamUrl;
        /// <summary>SkyPlayer-Engine's own vocabulary (FLAT, VR180_SBS …) — the companion already speaks it.</summary>
        public string FormatHint;
        public int Width;
        public int Height;

        public bool IsImmersive => FormatHint != null && (FormatHint.StartsWith("VR180") || FormatHint.StartsWith("VR360") || FormatHint == "OU_TB");
    }

    /// <summary>A studio or a tag: the companion uses one shape for both.</summary>
    public sealed class KalivStashFacet
    {
        public string Id;
        public string Name;
        public int SceneCount;
    }

    public sealed class KalivStashPage
    {
        public List<KalivStashScene> Scenes = new List<KalivStashScene>();
        public int Count;
    }

    /// <summary>The library's sort/filter pills, exactly SkyPlayer's (LibraryScreen.cs).</summary>
    public enum KalivStashOrder { All, Newest, Favorites, Vr, Random }

    /// <summary>
    /// The Stash side of Kaliv VR: the SkyPlayer companion's HTTP API, read with the same
    /// field names SkyPlayer's Models.cs uses, so the two clients cannot drift apart.
    ///
    /// The companion runs on the STASH SERVER, a different machine from the rig. It has no
    /// pairing and no token: it is a LAN service, found by its own UDP discovery on 8098
    /// (SkyPlayer's FIND SERVER), and nothing about it touches the rig.
    /// </summary>
    public static class KalivStash
    {
        public const int DiscoveryPort = 8098;
        public const string DiscoveryProbe = "SKYPLAYER_DISCOVER";
        public const string ServiceName = "stash-skyplayer-companion";
        public const int DefaultPort = 8099;
        // One fetch from the companion. The browser shows 6 rows at a time and scrolls through
        // everything fetched; nearing the end, it fetches the next batch.
        public const int PageSize = 24;

        public static readonly string[] OrderLabels = { "ALLE", "SENESTE", "FAVORITTER", "VR", "TILFÆLDIG" };

        public static string FilterFor(KalivStashOrder o) =>
            o == KalivStashOrder.Favorites ? "favorites" : o == KalivStashOrder.Vr ? "vr" : "";

        public static string SortFor(KalivStashOrder o) =>
            o == KalivStashOrder.Newest ? "created_at" : o == KalivStashOrder.Random ? "random" : "";

        /// <summary>
        /// GET /api/v1/scenes with SkyPlayer's parameters. A random order needs the SAME seed on
        /// every page — a fresh shuffle per request would repeat scenes on page two and hide others.
        /// </summary>
        public static string ScenesUrl(string baseUrl, KalivStashOrder order, string query, string studioId,
                                       string tagId, int page, string seed)
        {
            var sb = new StringBuilder(Normalize(baseUrl));
            sb.Append("/api/v1/scenes?per_page=").Append(PageSize).Append("&page=").Append(Math.Max(1, page));
            string filter = FilterFor(order), sort = SortFor(order);
            if (filter.Length > 0) sb.Append("&filter=").Append(Uri.EscapeDataString(filter));
            if (!string.IsNullOrWhiteSpace(query)) sb.Append("&q=").Append(Uri.EscapeDataString(query.Trim()));
            if (sort.Length > 0) sb.Append("&sort=").Append(sort).Append("&direction=desc");
            if (!string.IsNullOrEmpty(studioId)) sb.Append("&studio=").Append(Uri.EscapeDataString(studioId));
            if (!string.IsNullOrEmpty(tagId)) sb.Append("&tag=").Append(Uri.EscapeDataString(tagId));
            if (order == KalivStashOrder.Random && !string.IsNullOrEmpty(seed))
                sb.Append("&seed=").Append(Uri.EscapeDataString(seed));
            return sb.ToString();
        }

        /// <summary>GET /api/v1/random — ROULETTE: one scene within the active filters.</summary>
        public static string RandomUrl(string baseUrl, string query, string studioId, string tagId)
        {
            var parts = new List<string>();
            if (!string.IsNullOrWhiteSpace(query)) parts.Add("q=" + Uri.EscapeDataString(query.Trim()));
            if (!string.IsNullOrEmpty(studioId)) parts.Add("studio=" + Uri.EscapeDataString(studioId));
            if (!string.IsNullOrEmpty(tagId)) parts.Add("tag=" + Uri.EscapeDataString(tagId));
            return Normalize(baseUrl) + "/api/v1/random" + (parts.Count > 0 ? "?" + string.Join("&", parts) : "");
        }

        /// <summary>Studio counts are scoped to the active tag and vice versa, so a choice never leads to nothing.</summary>
        public static string FacetsUrl(string baseUrl, bool studios, string scopeId)
        {
            string url = Normalize(baseUrl) + (studios ? "/api/v1/studios" : "/api/v1/tags");
            if (!string.IsNullOrEmpty(scopeId)) url += (studios ? "?tag=" : "?studio=") + Uri.EscapeDataString(scopeId);
            return url;
        }

        public static KalivStashPage ParseScenes(string body)
        {
            var o = KalivJson.TryParseObject(body);
            var page = new KalivStashPage { Count = KalivJson.Int(o, "count") };
            var arr = KalivJson.Arr(o, "scenes");
            if (arr == null) return page;
            foreach (var item in arr)
            {
                var s = ParseScene(item as Dictionary<string, object>);
                if (s != null) page.Scenes.Add(s);
            }
            return page;
        }

        /// <summary>Null when the scene has nothing to play: no id or no stream address.</summary>
        public static KalivStashScene ParseScene(Dictionary<string, object> s)
        {
            string id = KalivJson.Str(s, "id");
            string stream = KalivJson.Str(s, "streamUrl");
            if (id.Length == 0 || stream.Length == 0) return null;
            var video = KalivJson.Obj(s, "video");
            string hint = KalivJson.Str(video, "formatHint");
            string title = KalivJson.Str(s, "title");
            return new KalivStashScene
            {
                Id = id,
                Title = title.Length > 0 ? title : "Scene " + id,
                DurationSeconds = KalivJson.Int(s, "duration"),
                ResumeSeconds = KalivJson.Int(s, "resumeTime"),
                Favorite = KalivJson.Bool(s, "favorite"),
                Watched = KalivJson.Bool(s, "watched"),
                Studio = NullIfBlank(KalivJson.Str(s, "studio")),
                ThumbnailUrl = NullIfBlank(KalivJson.Str(s, "thumbnailUrl")),
                StreamUrl = stream,
                FormatHint = hint.Length > 0 ? hint : "FLAT",
                Width = KalivJson.Int(video, "width"),
                Height = KalivJson.Int(video, "height"),
            };
        }

        public static KalivStashScene ParseRandom(string body) =>
            ParseScene(KalivJson.Obj(KalivJson.TryParseObject(body), "scene"));

        public static List<KalivStashFacet> ParseFacets(string body, bool studios)
        {
            var list = new List<KalivStashFacet>();
            var arr = KalivJson.Arr(KalivJson.TryParseObject(body), studios ? "studios" : "tags");
            if (arr == null) return list;
            foreach (var item in arr)
            {
                var f = item as Dictionary<string, object>;
                string id = KalivJson.Str(f, "id");
                if (id.Length == 0) continue;
                string name = KalivJson.Str(f, "name");
                list.Add(new KalivStashFacet { Id = id, Name = name.Length > 0 ? name : id, SceneCount = KalivJson.Int(f, "sceneCount") });
            }
            return list;
        }

        /// <summary>The companion's discovery reply → its base URL, or null if it is not the companion.</summary>
        public static string ParseDiscoveryReply(string json, string fromIp)
        {
            var o = KalivJson.TryParseObject(json);
            if (o == null || KalivJson.Str(o, "service") != ServiceName || string.IsNullOrEmpty(fromIp)) return null;
            int port = KalivJson.Int(o, "port", DefaultPort);
            if (port <= 0 || port > 65535) port = DefaultPort;
            return $"http://{fromIp}:{port}";
        }

        /// <summary>POST /api/v1/progress body — resume is local-first on the companion, nothing is written to Stash.</summary>
        public static string ProgressBody(string sceneId, double position, double duration, bool finished) =>
            KalivJson.Serialize(new Dictionary<string, object>
            {
                ["sceneId"] = sceneId,
                ["positionSeconds"] = Math.Max(0, position),
                ["durationSeconds"] = Math.Max(0, duration),
                ["finished"] = finished,
            });

        /// <summary>Resume only from a meaningful point, and not from the very end.</summary>
        public static double ResumeFrom(KalivStashScene s)
        {
            if (s == null || s.ResumeSeconds < 10) return 0;
            if (s.DurationSeconds > 0 && s.ResumeSeconds > s.DurationSeconds - 15) return 0;
            return s.ResumeSeconds;
        }

        public static string Describe(KalivStashScene s)
        {
            var t = TimeSpan.FromSeconds(Math.Max(0, s.DurationSeconds));
            string dur = s.DurationSeconds <= 0 ? "" : "  ·  " + (t.TotalHours >= 1 ? t.ToString(@"h\:mm\:ss") : t.ToString(@"m\:ss"));
            string studio = s.Studio == null ? "" : "  ·  " + s.Studio;
            string flags = (s.Favorite ? "  ·  ♥" : "") + (s.ResumeSeconds >= 10 ? "  ·  fortsæt" : "");
            string title = s.Title.Length > 60 ? s.Title.Substring(0, 57) + "…" : s.Title;
            return $"{title}{studio}{dur}  ·  {s.FormatHint}{flags}";
        }

        private static string NullIfBlank(string s) => string.IsNullOrWhiteSpace(s) ? null : s;

        private static string Normalize(string baseUrl)
        {
            string v = (baseUrl ?? "").Trim();
            while (v.EndsWith("/")) v = v.Substring(0, v.Length - 1);
            return v;
        }

        // ---- Thumbnails on a headset (ChatGPT P2 on #2403): bound DECODED memory, not bytes ----

        /// <summary>Largest decoded thumbnail accepted: 1920x1080-class (about 8 MiB RGBA).</summary>
        public const int ThumbMaxPixels = 1920 * 1080;
        public const int ThumbMaxSide = 2048;
        /// <summary>Total decoded RGBA kept for the Stash list; the oldest thumbnails are evicted past it.</summary>
        public const long ThumbBudgetBytes = 96L * 1024 * 1024;
        public const int ThumbMaxConcurrent = 4;

        /// <summary>
        /// Largest rig gallery thumbnail decoded: the gallery contract sets no thumbnail size,
        /// so a generated image (e.g. 1536x1536 or 2048x1152) can be its own thumbnail. 2048 a
        /// side, 4 Mpx (16 MiB RGBA); the shared budget bounds the total.
        /// </summary>
        public const int RigThumbMaxSide = 2048;
        public const long RigThumbMaxPixels = 2048L * 2048;

        public static bool RigThumbnailSizeAllowed(int width, int height) =>
            width > 0 && height > 0 && width <= RigThumbMaxSide && height <= RigThumbMaxSide
            && (long)width * height <= RigThumbMaxPixels;

        /// <summary>
        /// Largest full image the viewer decodes: the GPU's 8192 side limit, and 32 Mpx (128 MiB
        /// RGBA, e.g. an 8192x4096 stereo pair). Bigger would exhaust a Quest's shared memory.
        /// </summary>
        public const int ViewerMaxSide = 8192;
        public const long ViewerMaxPixels = 8192L * 4096;

        /// <summary>Largest image FILE the viewer reads into memory at all.</summary>
        public const long ViewerMaxFileBytes = 64L * 1024 * 1024;

        /// <summary>
        /// The only way the full-image viewer gets bytes to decode (ChatGPT C5 on #2403). Checks,
        /// in order and before anything is decoded:
        /// 1. the file size on disk (the file is never read past <see cref="ViewerMaxFileBytes"/>),
        /// 2. the real width/height from the PNG/JPEG header — the rig's metadata is NOT trusted,
        /// 3. the side and pixel limits (<see cref="ViewerSizeAllowed"/>).
        /// Returns null and the bytes when decoding may proceed, otherwise a user-facing error
        /// and no bytes. Filesystem errors are errors, never exceptions.
        /// </summary>
        public static string TryReadViewerImage(string path, string mimeType, out byte[] bytes,
                                                out int width, out int height)
        {
            bytes = null;
            width = height = 0;
            try
            {
                long size = new System.IO.FileInfo(path).Length;
                if (size > ViewerMaxFileBytes)
                    return $"Billedfilen er for stor til headsettet ({size / (1024 * 1024)} MiB).";
                byte[] data = System.IO.File.ReadAllBytes(path);
                if (!TryImageSize(data, out int w, out int h))
                    return mimeType == "image/webp"
                        ? "WebP-billeder kan Unity ikke afkode på headsettet — kun PNG og JPEG."
                        : "Billedet kunne ikke afkodes.";
                if (!ViewerSizeAllowed(w, h)) return $"Billedet er for stort til headsettet ({w}×{h}).";
                bytes = data;
                width = w;
                height = h;
                return null;
            }
            catch (Exception e) when (e is System.IO.IOException || e is UnauthorizedAccessException)
            {
                return "Billedet kunne ikke læses: " + e.Message;
            }
        }

        /// <summary>True when a full image of this size may be decoded on the headset.</summary>
        public static bool ViewerSizeAllowed(int width, int height) =>
            width > 0 && height > 0 && width <= ViewerMaxSide && height <= ViewerMaxSide
            && (long)width * height <= ViewerMaxPixels;

        /// <summary>
        /// Width and height from a PNG (IHDR) or baseline/progressive JPEG (SOFn) header, read
        /// BEFORE decoding so a small file that would decode to a huge bitmap is never decoded.
        /// False for anything else, which is then not decoded at all (fail-closed).
        /// </summary>
        public static bool TryImageSize(byte[] b, out int width, out int height)
        {
            width = height = 0;
            if (b == null) return false;
            if (b.Length >= 24 && b[0] == 0x89 && b[1] == 0x50 && b[2] == 0x4E && b[3] == 0x47
                && b[4] == 0x0D && b[5] == 0x0A && b[6] == 0x1A && b[7] == 0x0A
                && b[12] == (byte)'I' && b[13] == (byte)'H' && b[14] == (byte)'D' && b[15] == (byte)'R')
            {
                long w = ((long)b[16] << 24) | ((long)b[17] << 16) | ((long)b[18] << 8) | b[19];
                long h = ((long)b[20] << 24) | ((long)b[21] << 16) | ((long)b[22] << 8) | b[23];
                if (w <= 0 || h <= 0 || w > int.MaxValue || h > int.MaxValue) return false;
                width = (int)w; height = (int)h;
                return true;
            }
            if (b.Length < 4 || b[0] != 0xFF || b[1] != 0xD8) return false;
            int i = 2;
            while (i + 3 < b.Length)
            {
                if (b[i] != 0xFF) return false;
                byte marker = b[i + 1];
                if (marker == 0xFF) { i++; continue; }               // fill byte
                if (marker == 0xD8 || (marker >= 0xD0 && marker <= 0xD7) || marker == 0x01) { i += 2; continue; }
                if (marker == 0xD9 || marker == 0xDA) return false;    // no frame header before data
                int len = (b[i + 2] << 8) | b[i + 3];
                if (len < 2 || i + 2 + len > b.Length) return false;
                bool sof = marker >= 0xC0 && marker <= 0xCF && marker != 0xC4 && marker != 0xC8 && marker != 0xCC;
                if (sof)
                {
                    if (len < 7) return false;
                    height = (b[i + 5] << 8) | b[i + 6];
                    width = (b[i + 7] << 8) | b[i + 8];
                    return width > 0 && height > 0;
                }
                i += 2 + len;
            }
            return false;
        }

        public static bool ThumbnailSizeAllowed(int width, int height) =>
            width > 0 && height > 0 && width <= ThumbMaxSide && height <= ThumbMaxSide
            && (long)width * height <= ThumbMaxPixels;

        public static long DecodedBytes(int width, int height) => (long)width * height * 4;
    }

    /// <summary>
    /// The decoded-memory budget for list thumbnails: insertion-ordered, the oldest are evicted
    /// once the total passes the budget. Pure bookkeeping; the app destroys the evicted textures.
    /// </summary>
    public sealed class KalivThumbBudget
    {
        private readonly long _budget;
        private readonly LinkedList<KeyValuePair<string, long>> _order = new LinkedList<KeyValuePair<string, long>>();
        private readonly Dictionary<string, LinkedListNode<KeyValuePair<string, long>>> _byKey =
            new Dictionary<string, LinkedListNode<KeyValuePair<string, long>>>();

        public KalivThumbBudget(long budgetBytes) { _budget = budgetBytes; }

        public long Used { get; private set; }
        public int Count => _byKey.Count;
        public bool Contains(string key) => key != null && _byKey.ContainsKey(key);

        /// <summary>
        /// Record a thumbnail. Returns the keys to release, oldest first. A key already held is
        /// replaced (its old entry is returned). A single entry larger than the budget is
        /// returned at once, and never kept.
        /// </summary>
        public List<string> Add(string key, long bytes)
        {
            var evicted = new List<string>();
            if (key == null) return evicted;
            if (_byKey.TryGetValue(key, out var old)) { Remove(old); evicted.Add(key); }
            if (bytes < 0 || bytes > _budget) { evicted.Add(key); return evicted; }
            _byKey[key] = _order.AddLast(new KeyValuePair<string, long>(key, bytes));
            Used += bytes;
            while (Used > _budget && _order.First != null && _order.First.Value.Key != key)
            {
                var first = _order.First;
                evicted.Add(first.Value.Key);
                Remove(first);
            }
            return evicted;
        }

        public void Clear() { _order.Clear(); _byKey.Clear(); Used = 0; }

        private void Remove(LinkedListNode<KeyValuePair<string, long>> node)
        {
            _order.Remove(node);
            _byKey.Remove(node.Value.Key);
            Used -= node.Value.Value;
        }
    }

    /// <summary>
    /// Which media browser source is active, and the request identities that decide whether a
    /// late reply may still touch the browser (ChatGPT reviews 6134728745 / 6137615797 on #2403).
    /// Switching source invalidates the OTHER source's in-flight requests; a newer list/facet
    /// request supersedes an older one; only the newest roulette may play.
    /// </summary>
    public sealed class KalivMediaGenerations
    {
        public bool StashActive { get; private set; }
        public int StashGen { get; private set; }
        public int RigGen { get; private set; }
        public int RouletteTicket { get; private set; }

        public void Restore(bool stashActive) => StashActive = stashActive;

        /// <summary>To Stash: every rig reply in flight becomes stale.</summary>
        public void ShowStash() { RigGen++; PlaybackTicket++; StashActive = true; }

        /// <summary>
        /// To the rig: every Stash reply (list, facets, roulette, thumbnails) becomes stale. A
        /// roulette carries the list generation, so bumping StashGen invalidates it as well.
        /// </summary>
        public void ShowRig() { StashGen++; PlaybackTicket++; StashActive = false; }

        /// <summary>
        /// The pairing changed (forgotten, or a new one claimed). Every rig gallery reply, rig
        /// thumbnail and rig playback download in flight belonged to the OLD rig and token: none
        /// may update the browser or start a request with the new pairing (ChatGPT P2.1 on
        /// #2403, review 6146748335). Stash is not paired with the rig and is left alone.
        /// </summary>
        public void PairingChanged() { RigGen++; PlaybackTicket++; }

        /// <summary>A Stash list or facet request: supersedes older ones.</summary>
        public int BeginStashList() => ++StashGen;

        /// <summary>A rig gallery page request: supersedes older ones.</summary>
        public int BeginRigPage() => ++RigGen;

        /// <summary>A roulette request: carries the current list generation plus its own ticket.</summary>
        public (int gen, int ticket) BeginRoulette() => (StashGen, ++RouletteTicket);

        /// <summary>
        /// The playback request: a rig download that, on success, would open a video or image.
        /// Any user navigation away, a new selection, a source switch or closing media
        /// supersedes it, so a late completion never opens playback (ChatGPT P2.3 on #2403).
        /// </summary>
        public int PlaybackTicket { get; private set; }
        public int BeginPlayback() => ++PlaybackTicket;
        public void CancelPlayback() => PlaybackTicket++;
        public bool PlaybackCurrent(int ticket) => ticket == PlaybackTicket;

        public bool StashCurrent(int gen) => StashActive && gen == StashGen;
        public bool RigCurrent(int gen) => !StashActive && gen == RigGen;
        public bool RouletteCurrent(int gen, int ticket) => StashCurrent(gen) && ticket == RouletteTicket;
    }

    /// <summary>
    /// A byte buffer that refuses to grow past a limit WHILE data arrives (Claude C8/C10b).
    /// Content-Length is not trusted or needed: an oversized or endless body is cut off at the
    /// limit and its bytes are dropped, so nothing over the limit is ever decoded.
    /// </summary>
    public sealed class KalivByteCap
    {
        private readonly int _limit;
        private readonly System.IO.MemoryStream _buffer = new System.IO.MemoryStream();

        public KalivByteCap(int limit) { _limit = limit; }

        public bool Exceeded { get; private set; }

        /// <summary>The bytes, or null once the limit was exceeded.</summary>
        public byte[] Bytes => Exceeded ? null : _buffer.ToArray();

        /// <summary>False when this chunk would pass the limit: stop receiving.</summary>
        public bool Append(byte[] data, int count)
        {
            if (Exceeded) return false;
            if (data == null || count <= 0) return true;
            if (_buffer.Length + count > _limit)
            {
                Exceeded = true;
                _buffer.SetLength(0);
                return false;
            }
            _buffer.Write(data, 0, count);
            return true;
        }
    }

    /// <summary>
    /// At most N jobs at once, the rest queued in order; a job queued for a generation that is no
    /// longer current is skipped when its turn comes (Claude C8: a 50-item rig page used to start
    /// 50 thumbnail downloads at once).
    /// </summary>
    public sealed class KalivFetchQueue<T>
    {
        private readonly int _max;
        private readonly Queue<(T job, int epoch)> _queue = new Queue<(T, int)>();

        public KalivFetchQueue(int maxConcurrent) { _max = Math.Max(1, maxConcurrent); }

        public int InFlight { get; private set; }
        public int Queued => _queue.Count;

        public void Enqueue(T job, int epoch) => _queue.Enqueue((job, epoch));

        /// <summary>Jobs to start now, within the limit, skipping stale ones.</summary>
        public List<T> Next(Func<int, bool> current)
        {
            var start = new List<T>();
            while (InFlight < _max && _queue.Count > 0)
            {
                var (job, epoch) = _queue.Dequeue();
                if (!current(epoch)) continue;
                InFlight++;
                start.Add(job);
            }
            return start;
        }

        public void Done() { if (InFlight > 0) InFlight--; }

        public void Clear() => _queue.Clear();
    }

    /// <summary>
    /// Decoded thumbnails OWNED in one place under a decoded-memory budget (Claude C9). Whatever
    /// is evicted, replaced or released is handed to <c>destroy</c> exactly once; the panel only
    /// borrows. <typeparamref name="T"/> is Texture2D in the app, a plain object in tests.
    /// </summary>
    public sealed class KalivOwnedThumbs<T> where T : class
    {
        private readonly KalivThumbBudget _budget;
        private readonly Dictionary<string, T> _owned = new Dictionary<string, T>();
        private readonly Action<T> _destroy;

        public KalivOwnedThumbs(long budgetBytes, Action<T> destroy)
        {
            _budget = new KalivThumbBudget(budgetBytes);
            _destroy = destroy;
        }

        public int Count => _owned.Count;
        public long Used => _budget.Used;

        /// <summary>
        /// Keep <paramref name="item"/>. Returns the keys whose thumbnails are gone (the panel
        /// clears them). False when the item itself was not kept (larger than the budget) — it
        /// has then already been destroyed.
        /// </summary>
        public bool Keep(string key, T item, long bytes, List<string> gone)
        {
            foreach (var k in _budget.Add(key, bytes))
            {
                if (k == key && !_budget.Contains(key)) { _destroy(item); continue; }
                if (_owned.TryGetValue(k, out var old))
                {
                    if (old != null && !ReferenceEquals(old, item)) _destroy(old);
                    _owned.Remove(k);
                }
                gone?.Add(k);
            }
            if (!_budget.Contains(key)) return false;
            _owned[key] = item;
            return true;
        }

        /// <summary>Destroy everything owned.</summary>
        public void Release()
        {
            foreach (var t in _owned.Values) if (t != null) _destroy(t);
            _owned.Clear();
            _budget.Clear();
        }
    }

    /// <summary>
    /// One FIND STASH run (Claude C10a). Each call gets its own run; starting a new one stops the
    /// previous, and an older run finishing late can neither stop nor overwrite the newer one.
    /// </summary>
    public sealed class KalivDiscoveryRun
    {
        private volatile string _found;
        private volatile bool _running = true;

        public string Found => _found;
        public bool Running => _running;

        /// <summary>First answer wins; later answers and answers after Stop are ignored.</summary>
        public void Report(string url)
        {
            if (_running && _found == null && url != null) _found = url;
        }

        public void Stop() => _running = false;
    }

    /// <summary>Hands out discovery runs; only the newest is current.</summary>
    public sealed class KalivDiscoveryRuns
    {
        public KalivDiscoveryRun Current { get; private set; }

        public KalivDiscoveryRun Begin()
        {
            Current?.Stop();
            Current = new KalivDiscoveryRun();
            return Current;
        }

        /// <summary>A run ended. Only clears <see cref="Current"/> if it is still that run.</summary>
        public void End(KalivDiscoveryRun run)
        {
            run.Stop();
            if (ReferenceEquals(Current, run)) Current = null;
        }

        public void StopAll() => Current?.Stop();
    }
}
