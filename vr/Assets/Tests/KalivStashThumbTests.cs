using System.Linq;
using NUnit.Framework;

namespace Kaliv.VR.Tests
{
    /// <summary>
    /// Thumbnail memory on the headset (ChatGPT P2 on #2403): dimensions are read from the
    /// header BEFORE decoding, and the decoded total is bounded with oldest-first eviction.
    /// </summary>
    public sealed class KalivStashThumbTests
    {
        private static byte[] Png(uint w, uint h)
        {
            var b = new byte[33];
            new byte[] { 0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0, 0, 0, 13, (byte)'I', (byte)'H', (byte)'D', (byte)'R' }.CopyTo(b, 0);
            b[16] = (byte)(w >> 24); b[17] = (byte)(w >> 16); b[18] = (byte)(w >> 8); b[19] = (byte)w;
            b[20] = (byte)(h >> 24); b[21] = (byte)(h >> 16); b[22] = (byte)(h >> 8); b[23] = (byte)h;
            return b;
        }

        // SOI, APP0 (16 bytes), SOFn with height/width, EOI.
        private static byte[] Jpeg(byte sof, int w, int h) => new byte[]
        {
            0xFF, 0xD8,
            0xFF, 0xE0, 0x00, 0x10, (byte)'J', (byte)'F', (byte)'I', (byte)'F', 0, 1, 1, 0, 0, 1, 0, 1, 0, 0,
            0xFF, sof, 0x00, 0x11, 0x08, (byte)(h >> 8), (byte)h, (byte)(w >> 8), (byte)w, 3,
            1, 0x22, 0, 2, 0x11, 1, 3, 0x11, 1,
            0xFF, 0xD9,
        };

        [Test]
        public void Png_ReadsIhdr()
        {
            Assert.IsTrue(KalivStash.TryImageSize(Png(1280, 720), out int w, out int h));
            Assert.AreEqual((1280, 720), (w, h));
        }

        [TestCase((byte)0xC0)] // baseline
        [TestCase((byte)0xC2)] // progressive
        public void Jpeg_ReadsSof(byte sof)
        {
            Assert.IsTrue(KalivStash.TryImageSize(Jpeg(sof, 640, 360), out int w, out int h));
            Assert.AreEqual((640, 360), (w, h));
        }

        [Test]
        public void Jpeg_SkipsDhtAndFillBytes()
        {
            var j = Jpeg(0xC0, 320, 200).ToList();
            j.InsertRange(20, new byte[] { 0xFF, 0xFF, 0xC4, 0x00, 0x03, 0x00 });   // fill byte + DHT
            Assert.IsTrue(KalivStash.TryImageSize(j.ToArray(), out int w, out int h));
            Assert.AreEqual((320, 200), (w, h));
        }

        [Test]
        public void UnknownOrBroken_IsNotDecoded()
        {
            Assert.IsFalse(KalivStash.TryImageSize(null, out _, out _));
            Assert.IsFalse(KalivStash.TryImageSize(new byte[] { 1, 2, 3 }, out _, out _));
            Assert.IsFalse(KalivStash.TryImageSize(System.Text.Encoding.ASCII.GetBytes("GIF89a.........."), out _, out _));
            Assert.IsFalse(KalivStash.TryImageSize(Png(1280, 720).Take(20).ToArray(), out _, out _), "truncated PNG");
            Assert.IsFalse(KalivStash.TryImageSize(Jpeg(0xC0, 640, 360).Take(24).ToArray(), out _, out _), "truncated JPEG");
            // Bytes after SOS are entropy-coded data: an SOF-shaped run there is not a frame header.
            var scanFirst = new byte[] { 0xFF, 0xD8, 0xFF, 0xDA, 0, 2,
                0xFF, 0xC0, 0x00, 0x11, 0x08, 0x00, 0x10, 0x00, 0x10, 3, 1, 0x22, 0, 2, 0x11, 1, 3, 0x11, 1 };
            Assert.IsFalse(KalivStash.TryImageSize(scanFirst, out _, out _), "scan before frame");
            Assert.IsFalse(KalivStash.TryImageSize(Png(0, 720), out _, out _), "zero width");
        }

        [Test]
        public void DecompressionBomb_IsRefusedBeforeDecoding()
        {
            // A few dozen bytes on the wire, 1.6 GB decoded: refused on the header alone.
            Assert.IsTrue(KalivStash.TryImageSize(Png(20000, 20000), out int w, out int h));
            Assert.IsFalse(KalivStash.ThumbnailSizeAllowed(w, h));
            Assert.IsFalse(KalivStash.ThumbnailSizeAllowed(4096, 64), "one side too long");
            Assert.IsFalse(KalivStash.ThumbnailSizeAllowed(2048, 2048), "too many pixels");
            Assert.IsTrue(KalivStash.ThumbnailSizeAllowed(1920, 1080));
            Assert.IsTrue(KalivStash.ThumbnailSizeAllowed(320, 180));
        }

        [Test]
        public void Budget_EvictsOldestFirst()
        {
            var b = new KalivThumbBudget(100);
            CollectionAssert.IsEmpty(b.Add("a", 40));
            CollectionAssert.IsEmpty(b.Add("b", 40));
            CollectionAssert.AreEqual(new[] { "a" }, b.Add("c", 40));
            Assert.AreEqual(80, b.Used);
            Assert.IsFalse(b.Contains("a"));
            Assert.IsTrue(b.Contains("b") && b.Contains("c"));
            CollectionAssert.AreEqual(new[] { "b", "c" }, b.Add("d", 100));
            Assert.AreEqual(100, b.Used);
            Assert.AreEqual(1, b.Count);
        }

        [Test]
        public void Budget_NeverKeepsAnEntryLargerThanItself()
        {
            var b = new KalivThumbBudget(100);
            b.Add("a", 50);
            CollectionAssert.AreEqual(new[] { "huge" }, b.Add("huge", 101));
            Assert.IsFalse(b.Contains("huge"));
            Assert.IsTrue(b.Contains("a"), "a rejected entry evicts nothing else");
            Assert.AreEqual(50, b.Used);
        }

        [Test]
        public void Budget_ReplacingAKeyReleasesItsOldEntry()
        {
            var b = new KalivThumbBudget(100);
            b.Add("a", 60);
            CollectionAssert.AreEqual(new[] { "a" }, b.Add("a", 30));
            Assert.AreEqual(30, b.Used);
            Assert.AreEqual(1, b.Count);
        }

        [Test]
        public void Budget_ClearReleasesEverything()
        {
            var b = new KalivThumbBudget(100);
            b.Add("a", 60);
            b.Clear();
            Assert.AreEqual(0, b.Used);
            Assert.AreEqual(0, b.Count);
            CollectionAssert.IsEmpty(b.Add("b", 100));
        }

        [Test]
        public void DefaultBudget_HoldsAPageButNotAnEndlessList()
        {
            long full = KalivStash.DecodedBytes(1920, 1080);
            Assert.GreaterOrEqual(KalivStash.ThumbBudgetBytes / full, 6, "at least the six visible rows at full size");
            Assert.Less(KalivStash.ThumbBudgetBytes, 128L * 1024 * 1024, "well under the Quest's app budget");
        }
    }
}
