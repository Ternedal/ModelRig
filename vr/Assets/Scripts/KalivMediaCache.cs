using System;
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
        public static string PartialPathFor(string path) =>
            path + "." + Guid.NewGuid().ToString("N") + PartialSuffix;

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
                if (IsValid(path, declaredBytes)) { DeleteQuietly(partial); return null; }
                if (!File.Exists(path)) File.Move(partial, path);   // throws if another request got there first
                else ReplaceInvalid(partial, path);
                return null;
            }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException)
            {
                DeleteQuietly(partial);
                if (IsValid(path, declaredBytes)) return null;   // lost a race to a valid concurrent copy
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
        /// Remove partial downloads older than <paramref name="maxAge"/> (left behind by a crash
        /// or a killed app). A partial younger than that may belong to a live request and is
        /// kept. Returns the number removed; errors are ignored.
        /// </summary>
        public static int SweepStalePartials(string dir, TimeSpan maxAge, DateTime nowUtc)
        {
            int removed = 0;
            try
            {
                if (!Directory.Exists(dir)) return 0;
                foreach (string f in Directory.GetFiles(dir, "*" + PartialSuffix))
                {
                    try
                    {
                        if (nowUtc - File.GetLastWriteTimeUtc(f) <= maxAge) continue;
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
