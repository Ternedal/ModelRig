using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

namespace Kaliv.VR
{
    /// <summary>
    /// Where a downloaded rig medium is cached, and when a cached or downloaded file counts as
    /// valid. Pure (no UnityEngine), so it is unit-tested directly (ChatGPT P2.6/P2.7 on #2403).
    /// </summary>
    public static class KalivMediaCache
    {
        public const string RootName = "kaliv-media";

        /// <summary>
        /// A cache namespace per rig AND authorization context: the normalized base URL plus a
        /// hash of the device token. The raw token never appears in a path. A different rig, a
        /// re-pair (new token) or a revoked token therefore never reuses another context's
        /// files, even for the same media id and size.
        /// </summary>
        public static string Scope(string baseUrl, string token)
        {
            string url = (baseUrl ?? "").Trim().TrimEnd('/').ToLowerInvariant();
            string tokenHash = Hex(Sha256(Encoding.UTF8.GetBytes((token ?? "").Trim())));
            return Hex(Sha256(Encoding.UTF8.GetBytes("kaliv-media-scope-v1\n" + url + "\n" + tokenHash))).Substring(0, 24);
        }

        private static readonly Regex SafeId = new Regex("^[A-Za-z0-9_-]{1,128}$");

        /// <summary>
        /// The file name for a media item. An id that is not a plain token (path separators,
        /// "..", odd characters) is replaced by its hash, so it can never leave the cache folder.
        /// </summary>
        public static string FileName(string id, string mimeType)
        {
            string safe = id != null && SafeId.IsMatch(id)
                ? id
                : "h" + Hex(Sha256(Encoding.UTF8.GetBytes(id ?? ""))).Substring(0, 32);
            return safe + Extension(mimeType);
        }

        public static string Extension(string mimeType) => mimeType switch
        {
            "video/mp4" => ".mp4",
            "image/png" => ".png",
            "image/jpeg" => ".jpg",
            "image/webp" => ".webp",
            _ => "",
        };

        /// <summary>
        /// A file is a valid copy only if the item declares a positive size and the file has
        /// exactly that length. Used both for a cache hit and before promoting a download.
        /// </summary>
        public static bool LengthMatches(long actualBytes, long declaredBytes) =>
            declaredBytes > 0 && actualBytes == declaredBytes;

        public const string PartialSuffix = ".part";

        /// <summary>
        /// A partial-download path unique to ONE request (ChatGPT P2.7 on #2403). Two overlapping
        /// downloads of the same item never share a partial, so neither one's cleanup or
        /// promotion can delete or truncate the other's file.
        /// </summary>
        public static string PartialPathFor(string path)
        {
            string partial = path + "." + Guid.NewGuid().ToString("N") + PartialSuffix;
            lock (Active) Active.Add(Path.GetFullPath(partial));
            return partial;
        }

        /// <summary>
        /// The request owning <paramref name="partial"/> is over (success, failure or abort).
        /// From now on the sweep may remove a file left behind under that name.
        /// </summary>
        public static void Release(string partial)
        {
            lock (Active) Active.Remove(Path.GetFullPath(partial));
        }

        /// <summary>Partials of requests still running in this process. Never swept.</summary>
        private static readonly HashSet<string> Active = new HashSet<string>(StringComparer.Ordinal);

        /// <summary>
        /// One lock per destination file while a promotion of it runs: validate-then-install is
        /// atomic per item. Reference-counted and removed when the last user leaves, so the
        /// table never outgrows the promotions in flight (ChatGPT 6145754644, non-blocking).
        /// </summary>
        private static readonly Dictionary<string, (object gate, int users)> DestinationLocks =
            new Dictionary<string, (object, int)>(StringComparer.Ordinal);

        private static object AcquireLock(string key)
        {
            lock (DestinationLocks)
            {
                DestinationLocks.TryGetValue(key, out var e);
                if (e.gate == null) e.gate = new object();
                DestinationLocks[key] = (e.gate, e.users + 1);
                return e.gate;
            }
        }

        private static void ReleaseLock(string key)
        {
            lock (DestinationLocks)
            {
                if (!DestinationLocks.TryGetValue(key, out var e)) return;
                if (e.users <= 1) DestinationLocks.Remove(key);
                else DestinationLocks[key] = (e.gate, e.users - 1);
            }
        }

        /// <summary>Destinations with a promotion in flight. For tests: zero when idle.</summary>
        public static int LocksInUse { get { lock (DestinationLocks) return DestinationLocks.Count; } }

        /// <summary>
        /// Test seam: runs inside the destination lock, after validation and before the install.
        /// Null in the app. Lets a test interleave another promotion at exactly that point.
        /// </summary>
        public static Action<string> BeforeInstallForTests;

        /// <summary>
        /// Run the setup of a download (creating the file handler opens the partial) and turn a
        /// filesystem failure into an error message instead of an exception escaping the
        /// coroutine. The partial is removed on failure. Null on success.
        /// </summary>
        public static string GuardSetup(Action setup, string partial)
        {
            try
            {
                setup();
                return null;
            }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException ||
                                      e is ArgumentException || e is NotSupportedException ||
                                      e is InvalidOperationException)
            {
                DeleteQuietly(partial);
                return "Mediet kunne ikke hentes til headsettet: " + e.Message;
            }
        }

        /// <summary>
        /// Move THIS request's finished partial into the cache. Null on success.
        ///
        /// * The partial must have exactly the declared size, otherwise it is removed and the
        ///   cache is left untouched.
        /// * If a concurrent request already promoted a valid copy, that copy wins and is never
        ///   deleted or replaced; this request's partial is simply dropped.
        /// * Only an INVALID existing file is replaced, atomically where the platform allows.
        /// * Every filesystem error is reported, and this request's partial is removed. Another
        ///   request's partial is never touched (each has its own name).
        /// </summary>
        public static string Promote(string partial, string path, long declaredBytes)
        {
            try
            {
                long actual = File.Exists(partial) ? new FileInfo(partial).Length : -1;
                if (!LengthMatches(actual, declaredBytes))
                {
                    DeleteQuietly(partial);
                    return $"Hentningen var ufuldstændig ({actual} af {declaredBytes} bytes).";
                }
                // Serialized per destination (ChatGPT 6145692819): no other promotion of this
                // item can install a valid copy between the check and the install below, so a
                // valid copy is never overwritten or deleted.
                string key = Path.GetFullPath(path);
                object gate = AcquireLock(key);
                try
                {
                    lock (gate)
                    {
                        if (IsValid(path, declaredBytes)) { DeleteQuietly(partial); return null; }
                        BeforeInstallForTests?.Invoke(path);
                        if (!File.Exists(path)) File.Move(partial, path);
                        else ReplaceInvalid(partial, path);
                        return null;
                    }
                }
                finally
                {
                    ReleaseLock(key);
                }
            }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException)
            {
                DeleteQuietly(partial);
                return "Mediet kunne ikke gemmes på headsettet: " + e.Message;
            }
        }

        private static void ReplaceInvalid(string partial, string path)
        {
            try { File.Replace(partial, path, null); }
            catch (PlatformNotSupportedException) { File.Delete(path); File.Move(partial, path); }
        }

        /// <summary>True when <paramref name="path"/> is a complete copy of the declared size.</summary>
        public static bool IsValid(string path, long declaredBytes)
        {
            try { return File.Exists(path) && LengthMatches(new FileInfo(path).Length, declaredBytes); }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException) { return false; }
        }

        /// <summary>
        /// Remove partial downloads no running request owns (left behind by a crash, a killed
        /// app or a failed delete). Age proves nothing — a download has no timeout and can run
        /// for hours — so a partial is kept exactly while its request is registered as active
        /// (ChatGPT 6145692819). Returns the number removed; errors are ignored.
        /// </summary>
        public static int SweepStalePartials(string dir)
        {
            int removed = 0;
            try
            {
                if (!Directory.Exists(dir)) return 0;
                foreach (string f in Directory.GetFiles(dir, "*" + PartialSuffix))
                {
                    try
                    {
                        bool active;
                        lock (Active) active = Active.Contains(Path.GetFullPath(f));
                        if (active) continue;
                        File.Delete(f);
                        removed++;
                    }
                    catch (Exception e) when (e is IOException || e is UnauthorizedAccessException) { }
                }
            }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException) { }
            return removed;
        }

        public static void DeleteQuietly(string file)
        {
            try { if (File.Exists(file)) File.Delete(file); }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException) { }
        }

        private static byte[] Sha256(byte[] data)
        {
            using var sha = SHA256.Create();
            return sha.ComputeHash(data);
        }

        private static string Hex(byte[] bytes)
        {
            var sb = new StringBuilder(bytes.Length * 2);
            foreach (byte b in bytes) sb.Append(b.ToString("x2"));
            return sb.ToString();
        }
    }
}
