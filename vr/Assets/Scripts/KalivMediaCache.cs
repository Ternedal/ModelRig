using System;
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
