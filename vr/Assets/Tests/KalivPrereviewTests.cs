using System;
using System.Collections.Generic;
using System.Text;
using NUnit.Framework;

namespace Kaliv.VR.Tests
{
    /// <summary>NDJSON line bounds (the stream must not grow without a newline).</summary>
    public sealed class KalivNdjsonLinesTests
    {
        private static bool Feed(KalivNdjsonLines l, string text) => l.Append(text.ToCharArray(), text.Length);

        [Test]
        public void LinesSplitAcrossChunks_ArriveWhole_AndInOrder()
        {
            var got = new List<string>();
            var l = new KalivNdjsonLines(got.Add);
            Assert.IsTrue(Feed(l, "{\"a\":1}\n{\"b\""));
            Assert.IsTrue(Feed(l, ":2}"));
            Assert.IsTrue(Feed(l, "\n\n{\"c\":3}"));
            l.FlushTail();
            CollectionAssert.AreEqual(new[] { "{\"a\":1}", "{\"b\":2}", "", "{\"c\":3}" }, got);
        }

        [Test]
        public void ABodyWithoutNewlines_StopsAtTheCap_AndNothingIsDelivered()
        {
            var got = new List<string>();
            var l = new KalivNdjsonLines(got.Add, maxLineChars: 100);
            Assert.IsTrue(Feed(l, new string('x', 60)));
            Assert.IsFalse(Feed(l, new string('x', 60)), "past the cap: stop receiving");
            Assert.IsTrue(l.Overflowed);
            Assert.IsFalse(Feed(l, "ok\n"), "nothing is accepted after an overflow");
            l.FlushTail();
            CollectionAssert.IsEmpty(got, "a truncated line is never delivered as if complete");
        }

        [Test]
        public void AnOverlongLineInsideOneChunk_IsAlsoRefused()
        {
            var got = new List<string>();
            var l = new KalivNdjsonLines(got.Add, maxLineChars: 10);
            Assert.IsFalse(Feed(l, "short\n" + new string('y', 11) + "\nnext\n"));
            CollectionAssert.AreEqual(new[] { "short" }, got);
        }

        [Test]
        public void ALineExactlyAtTheCap_IsAccepted()
        {
            var got = new List<string>();
            var l = new KalivNdjsonLines(got.Add, maxLineChars: 10);
            Assert.IsTrue(Feed(l, new string('z', 10)));
            Assert.IsTrue(Feed(l, "\n"));
            CollectionAssert.AreEqual(new[] { new string('z', 10) }, got);
        }

        [Test]
        public void TheDefaultCap_HoldsARealTtsSentence()
        {
            Assert.GreaterOrEqual(KalivNdjsonLines.MaxLineChars, 4 * 1024 * 1024);
        }
    }

    /// <summary>A hostile or broken WAV is a FormatException, never another exception or a huge allocation.</summary>
    public sealed class KalivWavBoundsTests
    {
        private static byte[] Wav(uint dataSize, int channels = 1, int rate = 16000, int bits = 16, int actualData = 4,
                                  uint? skipChunkSize = null)
        {
            var b = new List<byte>();
            void S(string t) => b.AddRange(Encoding.ASCII.GetBytes(t));
            void U32(uint v) => b.AddRange(BitConverter.GetBytes(v));
            void U16(int v) => b.AddRange(BitConverter.GetBytes((short)v));
            S("RIFF"); U32(0); S("WAVE");
            if (skipChunkSize.HasValue) { S("LIST"); U32(skipChunkSize.Value); b.AddRange(new byte[8]); }
            S("fmt "); U32(16); U16(1); U16(channels); U32((uint)rate); U32((uint)(rate * channels * bits / 8));
            U16(channels * bits / 8); U16(bits);
            S("data"); U32(dataSize); b.AddRange(new byte[actualData]);
            return b.ToArray();
        }

        [Test]
        public void HugeDataSize_TakesOnlyWhatIsThere()
        {
            var pcm = KalivWav.Decode(Wav(0x7FFFFFF8u));
            Assert.AreEqual(2, pcm.Samples.Length);
            pcm = KalivWav.Decode(Wav(0xFFFFFFFFu));
            Assert.AreEqual(2, pcm.Samples.Length, "0xFFFFFFFF (streaming writer) is not negative");
        }

        [Test]
        public void HugeSkippedChunk_IsAFormatException_NotAWrappedOffset()
        {
            Assert.Throws<FormatException>(() => KalivWav.Decode(Wav(4, skipChunkSize: 0x7FFFFFF0u)));
            Assert.Throws<FormatException>(() => KalivWav.Decode(Wav(4, skipChunkSize: 0xFFFFFFF0u)));
        }

        [TestCase(0, 16000)] [TestCase(9, 16000)] [TestCase(32767, 16000)]
        [TestCase(1, 10)] [TestCase(1, 400000)]
        public void UnplayableFormats_AreFormatExceptions(int channels, int rate)
        {
            Assert.Throws<FormatException>(() => KalivWav.Decode(Wav(4, channels, rate)));
        }

        [Test]
        public void ANormalSentence_StillDecodes()
        {
            var pcm = KalivWav.Decode(KalivWav.EncodeForRig(new float[1600], 16000));
            Assert.AreEqual(1, pcm.Channels);
            Assert.Greater(pcm.Samples.Length, 0);
        }
    }

    /// <summary>A late answer from an earlier pairing never acts on the current one.</summary>
    public sealed class KalivPairingGenerationTests
    {
        [Test]
        public void ForgetOrRepair_InvalidatesEverythingInFlight()
        {
            var g = new KalivPairingGeneration();
            int before = g.Current;
            Assert.IsTrue(g.IsCurrent(before));
            g.Advance();   // ForgetRig
            Assert.IsFalse(g.IsCurrent(before));
            int forgotten = g.Current;
            g.Advance();   // new pairing claimed
            Assert.IsFalse(g.IsCurrent(forgotten));
            Assert.IsTrue(g.IsCurrent(g.Current));
        }
    }

    /// <summary>Hostile JSON from the rig is "not an object" (null), never an exception or a stack overflow.</summary>
    public sealed class KalivJsonHostileTests
    {
        private static string Nest(int depth) =>
            "{\"a\":" + new string('[', depth) + new string(']', depth) + "}";

        [TestCase("{\"n\":1e999}")]
        [TestCase("{\"n\":-1e999}")]
        [TestCase("{\"n\":99999999999999999999999999999}")]
        [TestCase("{\"n\":-}")]
        [TestCase("{\"n\":1.}")]
        [TestCase("{\"n\":01}")]
        [TestCase("{\"s\":\"\\uZZZZ\"}")]
        [TestCase("{\"s\":\"\\u12\"}")]
        [TestCase("{\"s\":\"\\ud800\"}")]
        [TestCase("{\"s\":\"\\q\"}")]
        [TestCase("{\"s\":\"open")]
        [TestCase("{\"a\":[1,2,}")]
        [TestCase("{\"a\":1,}")]
        [TestCase("{\"a\" 1}")]
        [TestCase("{\"a\":tru}")]
        [TestCase("{} trailing")]
        [TestCase("\u0000")]
        public void Malformed_IsNeverAnException(string json)
        {
            Assert.DoesNotThrow(() => KalivJson.TryParseObject(json));
        }

        [Test]
        public void DeepNesting_IsRefusedWithoutStackOverflow()
        {
            Assert.IsNotNull(KalivJson.TryParseObject(Nest(40)));
            Assert.IsNull(KalivJson.TryParseObject(Nest(65)));
            Assert.IsNull(KalivJson.TryParseObject(Nest(200000)), "a stack overflow would kill the test host, not fail it");
            Assert.IsNull(KalivJson.TryParseObject(new string('{', 200000)));
        }
    }

    /// <summary>The full-image viewer bounds decoded memory like the thumbnails do.</summary>
    public sealed class KalivViewerSizeTests
    {
        [TestCase(1920, 1080, true)]
        [TestCase(4096, 4096, true)]
        [TestCase(8192, 4096, true)]
        [TestCase(4096, 8192, true)]
        [TestCase(8193, 100, false)]
        [TestCase(100, 8193, false)]
        [TestCase(8192, 8192, false)]
        [TestCase(6000, 6000, false)]
        [TestCase(0, 100, false)]
        [TestCase(-1, 100, false)]
        public void ViewerSize(int w, int h, bool allowed)
        {
            Assert.AreEqual(allowed, KalivStash.ViewerSizeAllowed(w, h));
        }

        [Test]
        public void AHugePngHeader_IsReadWithoutDecoding_AndRefused()
        {
            var png = new byte[33];
            new byte[] { 0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0, 0, 0, 13, (byte)'I', (byte)'H', (byte)'D', (byte)'R',
                         0, 0, 0x40, 0, 0, 0, 0x40, 0 }.CopyTo(png, 0);   // 16384 x 16384
            Assert.IsTrue(KalivStash.TryImageSize(png, out int w, out int h));
            Assert.AreEqual(16384, w);
            Assert.IsFalse(KalivStash.ViewerSizeAllowed(w, h));
        }
    }
}
