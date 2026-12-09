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

    /// <summary>
    /// The viewer's read gate (ChatGPT C5): a refused image yields NO bytes, so it can never reach
    /// LoadImage. Real files in a fresh temp folder.
    /// </summary>
    public sealed class KalivViewerReadGateTests
    {
        private string _dir;

        [SetUp] public void SetUp() { _dir = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "kaliv-img-" + Guid.NewGuid().ToString("N")); System.IO.Directory.CreateDirectory(_dir); }
        [TearDown] public void TearDown() { try { System.IO.Directory.Delete(_dir, true); } catch (System.IO.IOException) { } }

        private static byte[] PngHeader(uint w, uint h)
        {
            var b = new byte[64];
            new byte[] { 0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0, 0, 0, 13, (byte)'I', (byte)'H', (byte)'D', (byte)'R' }.CopyTo(b, 0);
            b[16] = (byte)(w >> 24); b[17] = (byte)(w >> 16); b[18] = (byte)(w >> 8); b[19] = (byte)w;
            b[20] = (byte)(h >> 24); b[21] = (byte)(h >> 16); b[22] = (byte)(h >> 8); b[23] = (byte)h;
            return b;
        }

        private string File(string name, byte[] data)
        {
            string p = System.IO.Path.Combine(_dir, name);
            System.IO.File.WriteAllBytes(p, data);
            return p;
        }

        private static void Refused(string error, byte[] bytes)
        {
            Assert.IsNotNull(error);
            Assert.IsNull(bytes, "a refused image never yields bytes for LoadImage");
        }

        [Test]
        public void AValidImage_PassesWithItsHeaderDimensions()
        {
            Assert.IsNull(KalivStash.TryReadViewerImage(File("ok.png", PngHeader(1920, 1080)), "image/png",
                                                        out byte[] bytes, out int w, out int h));
            Assert.IsNotNull(bytes);
            Assert.AreEqual(1920, w);
            Assert.AreEqual(1080, h);
        }

        [Test]
        public void AnOversizedFile_IsRefusedWithoutReadingIt()
        {
            string p = System.IO.Path.Combine(_dir, "huge.png");
            using (var fs = new System.IO.FileStream(p, System.IO.FileMode.Create))
            {
                fs.Write(PngHeader(100, 100), 0, 64);
                fs.SetLength(KalivStash.ViewerMaxFileBytes + 1);   // sparse: nothing big is written
            }
            Refused(KalivStash.TryReadViewerImage(p, "image/png", out byte[] bytes, out _, out _), bytes);
            StringAssert.Contains("for stor", KalivStash.TryReadViewerImage(p, "image/png", out _, out _, out _));
        }

        [TestCase(16384u, 100u)]
        [TestCase(100u, 16384u)]
        [TestCase(8192u, 8192u)]
        [TestCase(6000u, 6000u)]
        [TestCase(0u, 100u)]
        [TestCase(0x80000000u, 1u)]
        public void ExtremeDimensionsOrPixelBudget_AreRefused(uint w, uint h)
        {
            Refused(KalivStash.TryReadViewerImage(File("big.png", PngHeader(w, h)), "image/png",
                                                  out byte[] bytes, out _, out _), bytes);
        }

        [Test]
        public void ADefectiveHeader_IsRefused()
        {
            Refused(KalivStash.TryReadViewerImage(File("junk.png", new byte[] { 1, 2, 3, 4, 5, 6, 7, 8, 9, 10 }), "image/png",
                                                  out byte[] bytes, out _, out _), bytes);
            Refused(KalivStash.TryReadViewerImage(File("empty.png", new byte[0]), "image/png",
                                                  out bytes, out _, out _), bytes);
            StringAssert.Contains("WebP", KalivStash.TryReadViewerImage(File("x.webp", new byte[] { (byte)'R', (byte)'I', (byte)'F', (byte)'F' }),
                                                                       "image/webp", out _, out _, out _));
        }

        [Test]
        public void MisleadingRigMetadata_IsIgnored_TheHeaderDecides()
        {
            // The rig's gallery says 100x100; the file is really 16384x16384.
            var item = new KalivMediaItem { Width = 100, Height = 100, MimeType = "image/png" };
            Assert.IsTrue(KalivStash.ViewerSizeAllowed(item.Width.Value, item.Height.Value), "the metadata alone would pass");
            Refused(KalivStash.TryReadViewerImage(File("liar.png", PngHeader(16384, 16384)), item.MimeType,
                                                  out byte[] bytes, out _, out _), bytes);
        }

        [Test]
        public void AMissingFile_IsAnErrorNotAnException()
        {
            Refused(KalivStash.TryReadViewerImage(System.IO.Path.Combine(_dir, "gone.png"), "image/png",
                                                  out byte[] bytes, out _, out _), bytes);
        }
    }

    /// <summary>ChatGPT C6: a pause discards a held capture; the next tap starts a new recording.</summary>
    public sealed class KalivCaptureSessionTests
    {
        [Test]
        public void PauseDuringAnActiveRecording_DiscardsIt_AndTheNextTapStartsANewOne()
        {
            var c = new KalivCaptureSession();
            Assert.AreEqual(KalivVoiceTap.StartRecording, c.NextTap);
            c.Started();
            Assert.AreEqual(KalivVoiceTap.SendCapture, c.NextTap, "while recording, a tap sends");
            Assert.IsTrue(c.Pause(), "the capture was discarded");
            Assert.IsFalse(c.Held);
            Assert.AreEqual(KalivVoiceTap.StartRecording, c.NextTap, "after resume: a NEW recording, nothing sent");
        }

        [Test]
        public void PauseAfterThe60SecondCap_AlsoDiscards()
        {
            var c = new KalivCaptureSession();
            c.Started();
            // The microphone stopped by itself at the cap: the capture is still HELD and the
            // next tap would send it — unless the app paused in between.
            Assert.AreEqual(KalivVoiceTap.SendCapture, c.NextTap);
            Assert.IsTrue(c.Pause());
            Assert.AreEqual(KalivVoiceTap.StartRecording, c.NextTap);
        }

        [Test]
        public void PauseWithNothingHeld_ReportsNothing()
        {
            var c = new KalivCaptureSession();
            Assert.IsFalse(c.Pause());
            c.Started();
            c.Finished();
            Assert.IsFalse(c.Pause(), "a sent capture is not 'discarded' again");
            Assert.AreEqual(KalivVoiceTap.StartRecording, c.NextTap);
        }

        [Test]
        public void ANewRecordingAfterResume_IsHeldNormally()
        {
            var c = new KalivCaptureSession();
            c.Started();
            c.Pause();
            c.Started();
            Assert.AreEqual(KalivVoiceTap.SendCapture, c.NextTap);
        }
    }

    /// <summary>ChatGPT C7a/C7b: markup in rig strings is never read as a tag.</summary>
    public sealed class KalivRichTextTests
    {
        private static bool HasUnityTag(string s) =>
            System.Text.RegularExpressions.Regex.IsMatch(s, "</?(b|i|size|color|material|quad)\\b", System.Text.RegularExpressions.RegexOptions.IgnoreCase);

        [TestCase("<size=100>stor</size>")]
        [TestCase("<color=red>rød</color>")]
        [TestCase("</b></color>")]
        [TestCase("<b><i>x")]
        [TestCase("<quad material=1 size=500>")]
        public void PersonNamesWithMarkup_AreInert(string person)
        {
            string line = KalivRichText.Speaker(false, person);
            StringAssert.StartsWith("KALIV · ", line);
            Assert.IsFalse(HasUnityTag(line), line);
        }

        [TestCase("<size=100>")]
        [TestCase("<color=red>")]
        [TestCase("</b>")]
        public void AnyRigString_IsInert_AndKeepsItsText(string text)
        {
            string e = KalivRichText.Escape(text);
            Assert.IsFalse(HasUnityTag(e), e);
            Assert.AreEqual(text, e.Replace("\u200B", ""), "only an invisible zero-width space is added");
        }

        [Test]
        public void SpeakerWithoutPerson_AndUser_AreUnchanged()
        {
            Assert.AreEqual("DIG", KalivRichText.Speaker(true, "<b>x"));
            Assert.AreEqual("KALIV", KalivRichText.Speaker(false, null));
            Assert.AreEqual("KALIV · ANNA", KalivRichText.Speaker(false, "Anna"));
            Assert.AreEqual("", KalivRichText.Escape(null));
        }
    }

    /// <summary>Claude C8: rig thumbnails have their own (gallery-contract) size limit.</summary>
    public sealed class KalivRigThumbSizeTests
    {
        [TestCase(512, 512, true)]
        [TestCase(1536, 1536, true)]
        [TestCase(2048, 1152, true)]
        [TestCase(2048, 2048, true)]
        [TestCase(2049, 100, false)]
        [TestCase(100, 2049, false)]
        [TestCase(16384, 16384, false)]
        [TestCase(0, 10, false)]
        public void RigThumbnailSize(int w, int h, bool allowed)
        {
            Assert.AreEqual(allowed, KalivStash.RigThumbnailSizeAllowed(w, h));
        }

        [Test]
        public void ARealisticGeneratedImage_IsAllowedAsRigThumbnail_ButNotAsAStashListThumb()
        {
            Assert.IsTrue(KalivStash.RigThumbnailSizeAllowed(1536, 1536));
            Assert.IsFalse(KalivStash.ThumbnailSizeAllowed(1536, 1536), "Stash list thumbs keep their tighter limit");
        }
    }

    /// <summary>C8/C10b: the byte limit holds WHILE receiving, with or without Content-Length.</summary>
    public sealed class KalivByteCapTests
    {
        [Test]
        public void AStreamPastTheLimit_IsCutOff_AndYieldsNoBytes()
        {
            var cap = new KalivByteCap(100);
            var chunk = new byte[40];
            Assert.IsTrue(cap.Append(chunk, 40));
            Assert.IsTrue(cap.Append(chunk, 40));
            Assert.IsFalse(cap.Append(chunk, 40), "the third chunk would pass 100: stop receiving");
            Assert.IsTrue(cap.Exceeded);
            Assert.IsNull(cap.Bytes, "nothing over the limit is ever handed on for decoding");
            Assert.IsFalse(cap.Append(chunk, 1), "nothing more is accepted");
        }

        [Test]
        public void AnEndlessBodyWithoutContentLength_NeverBuffersPastTheLimit()
        {
            var cap = new KalivByteCap(4 * 1024 * 1024);
            var chunk = new byte[16 * 1024];
            int accepted = 0;
            for (int i = 0; i < 100000 && cap.Append(chunk, chunk.Length); i++) accepted++;
            Assert.IsTrue(cap.Exceeded);
            Assert.AreEqual(256, accepted, "exactly 4 MiB of 16 KiB chunks, then cut off");
        }

        [Test]
        public void ABodyAtTheLimit_IsKept()
        {
            var cap = new KalivByteCap(10);
            Assert.IsTrue(cap.Append(new byte[10], 10));
            Assert.AreEqual(10, cap.Bytes.Length);
            Assert.IsTrue(cap.Append(null, 0));
        }
    }

    /// <summary>C8: a full 50-item gallery page never has more than N downloads in flight.</summary>
    public sealed class KalivFetchQueueTests
    {
        [Test]
        public void AFullGalleryPage_RunsAtMostFourAtOnce_AndFinishesAll()
        {
            var q = new KalivFetchQueue<int>(4);
            for (int i = 0; i < 50; i++) q.Enqueue(i, epoch: 1);
            var started = new List<int>(q.Next(e => e == 1));
            Assert.AreEqual(4, started.Count);
            int peak = q.InFlight;
            while (q.InFlight > 0)
            {
                q.Done();
                started.AddRange(q.Next(e => e == 1));
                peak = Math.Max(peak, q.InFlight);
            }
            Assert.AreEqual(4, peak);
            CollectionAssert.AreEqual(System.Linq.Enumerable.Range(0, 50), started, "every item, in order");
        }

        [Test]
        public void JobsForAPageThatIsGone_AreSkipped()
        {
            var q = new KalivFetchQueue<int>(4);
            for (int i = 0; i < 10; i++) q.Enqueue(i, epoch: 1);
            for (int i = 10; i < 12; i++) q.Enqueue(i, epoch: 2);
            var started = q.Next(e => e == 2);   // page 1 was replaced
            CollectionAssert.AreEqual(new[] { 10, 11 }, started);
            Assert.AreEqual(0, q.Queued);
        }
    }

    /// <summary>C9: page changes and late callbacks leave a bounded number of live textures.</summary>
    public sealed class KalivOwnedThumbsTests
    {
        private sealed class Tex { public bool Destroyed; }

        [Test]
        public void RepeatedPageChanges_DestroyEveryPreviousPagesTextures()
        {
            var live = new HashSet<Tex>();
            int doubleDestroy = 0;
            var owner = new KalivOwnedThumbs<Tex>(96L * 1024 * 1024, t => { if (t.Destroyed) doubleDestroy++; t.Destroyed = true; live.Remove(t); });
            for (int page = 0; page < 30; page++)
            {
                owner.Release();   // a new page
                for (int i = 0; i < 50; i++)
                {
                    var t = new Tex();
                    live.Add(t);
                    owner.Keep($"p{page}-{i}", t, 512L * 512 * 4, new List<string>());
                }
            }
            Assert.AreEqual(50, live.Count, "only the current page's textures are alive");
            Assert.AreEqual(50, owner.Count);
            Assert.AreEqual(0, doubleDestroy);
        }

        [Test]
        public void TheBudgetBoundsLiveTextures_EvenWithoutAPageChange()
        {
            var live = new HashSet<Tex>();
            var owner = new KalivOwnedThumbs<Tex>(10L * 1024 * 1024, t => { t.Destroyed = true; live.Remove(t); });
            for (int i = 0; i < 200; i++)
            {
                var t = new Tex();
                live.Add(t);
                owner.Keep("k" + i, t, 1024L * 1024, new List<string>());
            }
            Assert.AreEqual(10, live.Count);
            Assert.LessOrEqual(owner.Used, 10L * 1024 * 1024);
        }

        [Test]
        public void AReplacedKey_DestroysTheOldTexture_NotTheNewOne()
        {
            var a = new Tex(); var b = new Tex();
            var owner = new KalivOwnedThumbs<Tex>(1000, t => t.Destroyed = true);
            owner.Keep("x", a, 10, new List<string>());
            owner.Keep("x", b, 10, new List<string>());
            Assert.IsTrue(a.Destroyed);
            Assert.IsFalse(b.Destroyed);
            Assert.AreEqual(1, owner.Count);
        }

        [Test]
        public void ATextureLargerThanTheBudget_IsDestroyedAtOnce()
        {
            var big = new Tex();
            var owner = new KalivOwnedThumbs<Tex>(100, t => t.Destroyed = true);
            Assert.IsFalse(owner.Keep("big", big, 101, new List<string>()));
            Assert.IsTrue(big.Destroyed);
            Assert.AreEqual(0, owner.Count);
        }

        [Test]
        public void ReleaseTwice_DestroysOnce()
        {
            int destroyed = 0;
            var owner = new KalivOwnedThumbs<Tex>(1000, t => destroyed++);
            owner.Keep("a", new Tex(), 10, new List<string>());
            owner.Release();
            owner.Release();
            Assert.AreEqual(1, destroyed);
        }
    }

    /// <summary>C10a: overlapping FIND STASH calls; the oldest ending last cannot touch the newest.</summary>
    public sealed class KalivDiscoveryRunsTests
    {
        [Test]
        public void TheOldestEndingLast_DoesNotAffectTheNewest()
        {
            var runs = new KalivDiscoveryRuns();
            var first = runs.Begin();
            var second = runs.Begin();
            Assert.IsFalse(first.Running, "a newer call stops the older");
            Assert.IsTrue(second.Running);

            second.Report("http://10.0.0.5:8099");
            runs.End(second);
            first.Report("http://10.0.0.9:8099");   // the old thread hears something late
            runs.End(first);                          // ...and ends last

            Assert.AreEqual("http://10.0.0.5:8099", second.Found);
            Assert.IsNull(first.Found, "a stopped run never reports");
            Assert.IsNull(runs.Current);
        }

        [Test]
        public void TheOldestEndingFirst_DoesNotStopTheNewest()
        {
            var runs = new KalivDiscoveryRuns();
            var first = runs.Begin();
            var second = runs.Begin();
            runs.End(first);
            Assert.IsTrue(second.Running, "the old run's end must not stop the newer one");
            Assert.AreSame(second, runs.Current);
            second.Report("http://10.0.0.5:8099");
            Assert.AreEqual("http://10.0.0.5:8099", second.Found);
        }

        [Test]
        public void FirstAnswerWins()
        {
            var run = new KalivDiscoveryRuns().Begin();
            run.Report(null);
            run.Report("http://a:1");
            run.Report("http://b:1");
            Assert.AreEqual("http://a:1", run.Found);
        }
    }

    /// <summary>ChatGPT P2.1 (6146748335): the rig gallery does not survive a pairing change.</summary>
    public sealed class KalivGalleryPairingTests
    {
        [Test]
        public void ALateGalleryPage_AcrossForgetAndANewPairing_IsStale()
        {
            var g = new KalivMediaGenerations();
            g.Restore(stashActive: false);
            int page = g.BeginRigPage();       // requested under pairing A
            g.PairingChanged();                // ForgetRig
            g.PairingChanged();                // pairing B claimed
            Assert.IsFalse(g.RigCurrent(page), "rig A's page must not show under rig B");
        }

        [Test]
        public void QueuedThumbnailsOfTheOldPage_AreNeverStartedWithTheNewToken()
        {
            var g = new KalivMediaGenerations();
            g.Restore(false);
            int page = g.BeginRigPage();
            var q = new KalivFetchQueue<string>(4);
            for (int i = 0; i < 10; i++) q.Enqueue("old-" + i, page);
            var first = q.Next(g.RigCurrent);
            Assert.AreEqual(4, first.Count, "started under the old pairing, with its token");
            g.PairingChanged();
            for (int i = 0; i < 4; i++) q.Done();
            CollectionAssert.IsEmpty(q.Next(g.RigCurrent), "nothing of the old page starts after the change");
        }

        [Test]
        public void APlaybackDownloadAcrossAPairingChange_IsStale()
        {
            var g = new KalivMediaGenerations();
            int ticket = g.BeginPlayback();
            g.PairingChanged();
            Assert.IsFalse(g.PlaybackCurrent(ticket));
        }

        [Test]
        public void StashIsNotPaired_AndIsUnaffected()
        {
            var g = new KalivMediaGenerations();
            g.Restore(stashActive: true);
            int list = g.BeginStashList();
            g.PairingChanged();
            Assert.IsTrue(g.StashCurrent(list));
        }

        [Test]
        public void ANewPageAfterThePairingChange_IsCurrent()
        {
            var g = new KalivMediaGenerations();
            g.Restore(false);
            g.PairingChanged();
            Assert.IsTrue(g.RigCurrent(g.BeginRigPage()));
        }
    }

    /// <summary>ChatGPT P2.2 (6146748335): oversized JSON replies never reach success.</summary>
    public sealed class KalivJsonReplyTests
    {
        private static KalivByteCap Feed(int limit, int total)
        {
            var cap = new KalivByteCap(limit);
            var chunk = new byte[1024];
            for (int sent = 0; sent < total && cap.Append(chunk, Math.Min(chunk.Length, total - sent)); sent += chunk.Length) { }
            return cap;
        }

        [Test]
        public void AnOversizedSuccessWithoutContentLength_IsAFailure()
        {
            var cap = Feed(KalivJsonReply.DefaultMaxBytes, KalivJsonReply.DefaultMaxBytes + 4096);
            Assert.IsTrue(cap.Exceeded);
            // Unity reports the aborted receive as a transport error, but even "success" must fail.
            Assert.IsFalse(KalivJsonReply.Decide(true, cap.Exceeded, cap.Bytes, null, out string text, out string error));
            Assert.IsNull(text);
            Assert.AreEqual(KalivJsonReply.TooLarge, error);
            Assert.IsFalse(KalivJsonReply.Decide(false, cap.Exceeded, cap.Bytes, "Request aborted", out _, out error));
            Assert.AreEqual(KalivJsonReply.TooLarge, error);
        }

        [Test]
        public void AnOversizedErrorBody_IsAFailureWithoutItsBody()
        {
            var cap = Feed(1000, 5000);
            Assert.IsFalse(KalivJsonReply.Decide(false, cap.Exceeded, cap.Bytes, "HTTP/1.1 500", out string text, out string error));
            Assert.IsNull(text, "an oversized error body is not parsed for a reason");
            Assert.AreEqual(KalivJsonReply.TooLarge, error);
        }

        [Test]
        public void ANormalReply_PassesThrough()
        {
            var body = Encoding.UTF8.GetBytes("{\"ok\":true}");
            Assert.IsTrue(KalivJsonReply.Decide(true, false, body, null, out string text, out _));
            Assert.AreEqual("{\"ok\":true}", text);
        }

        [Test]
        public void ANormalErrorReply_KeepsItsBodyForTheReason()
        {
            var body = Encoding.UTF8.GetBytes("{\"detail\":\"nope\"}");
            Assert.IsFalse(KalivJsonReply.Decide(false, false, body, "HTTP/1.1 409", out string text, out string error));
            Assert.AreEqual("{\"detail\":\"nope\"}", text);
            Assert.AreEqual("HTTP/1.1 409", error);
        }

        [Test]
        public void ACutOffConfirmation_StaysAnUnknownOutcome()
        {
            // The rig answered 200 but the body was cut off: the action may have run.
            Assert.AreEqual(KalivConfirmOutcome.Unknown, KalivConfirmResult.Classify(200));
        }
    }

    /// <summary>ChatGPT P2 (6146830432): a long summary can not be approved unread.</summary>
    public sealed class KalivConfirmPagesTests
    {
        private static string LongSummary(out string last)
        {
            var sb = new StringBuilder();
            for (int i = 0; i < 40; i++) sb.Append("Kopierer fil nummer ").Append(i).Append(" til arkivmappen. ");
            last = "SLETTER DEREFTER HELE KILDEMAPPEN PERMANENT";
            sb.Append('\n').Append(last);
            return sb.ToString();
        }

        [Test]
        public void ALongSummary_ConsequenceOnTheLastLine_IsOnTheLastPage_AndApprovalWaitsForIt()
        {
            var p = new KalivConfirmPages(LongSummary(out string last));
            Assert.Greater(p.Count, 1);
            p.RecordRender(true);
            Assert.IsFalse(p.CanApprove, "page 1 of several: approval locked");
            while (p.Current < p.Count - 1)
            {
                Assert.IsFalse(p.CanApprove);
                CollectionAssert.DoesNotContain(p.Lines, last);
                p.Next();
                p.RecordRender(true);
            }
            Assert.IsTrue(p.CanApprove, "the last page was shown");
            StringAssert.Contains(last, string.Join("\n", p.Lines));
            p.Prev();
            Assert.IsTrue(p.CanApprove, "going back after reading everything keeps approval");
        }

        [Test]
        public void NothingIsCutOff_EveryWordIsOnAPage_AndEveryPageFits()
        {
            string text = LongSummary(out _) + " " + new string('X', 150);
            var p = new KalivConfirmPages(text);
            var all = new StringBuilder();
            for (int page = 0; page < p.Count; page++)
            {
                Assert.LessOrEqual(p.Lines.Count, KalivConfirmPages.PageLines);
                foreach (var line in p.Lines)
                {
                    Assert.LessOrEqual(line.Length, KalivConfirmPages.LineChars);
                    all.Append(line).Append(' ');
                }
                p.Next();
            }
            string joined = all.ToString().Replace(" ", "");
            Assert.AreEqual(text.Replace(" ", "").Replace("\n", ""), joined, "every character survives paging");
        }

        [Test]
        public void AShortSummary_IsOnePage_AndApprovableAtOnce()
        {
            var p = new KalivConfirmPages("Tilføjer en note til dagens liste.");
            Assert.AreEqual(1, p.Count);
            Assert.IsFalse(p.CanApprove, "not before it has been rendered");
            p.RecordRender(true);
            Assert.IsTrue(p.CanApprove);
            Assert.IsFalse(p.Next());
            Assert.IsFalse(p.Prev());
        }

        [Test]
        public void ExactlyOnePageOfLines_IsOnePage()
        {
            var lines = new List<string>();
            for (int i = 0; i < KalivConfirmPages.PageLines; i++) lines.Add("linje " + i);
            var p = new KalivConfirmPages(string.Join("\n", lines));
            Assert.AreEqual(1, p.Count);
            p.RecordRender(true);
            Assert.IsTrue(p.CanApprove);
            p = new KalivConfirmPages(string.Join("\n", lines) + "\nen til");
            Assert.AreEqual(2, p.Count);
            p.RecordRender(true);
            Assert.IsFalse(p.CanApprove);
        }

        [Test]
        public void TrailingNewlines_DoNotAddAnEmptyPageToPageThrough()
        {
            var lines = new List<string>();
            for (int i = 0; i < KalivConfirmPages.PageLines; i++) lines.Add("linje " + i);
            var p = new KalivConfirmPages(string.Join("\n", lines) + "\n\n\n");
            Assert.AreEqual(1, p.Count);
            p.RecordRender(true);
            Assert.IsTrue(p.CanApprove);
        }

        [Test]
        public void EmptySummary_IsOneApprovablePage()
        {
            var p = new KalivConfirmPages("");
            Assert.AreEqual(1, p.Count);
            p.RecordRender(true);
            Assert.IsTrue(p.CanApprove);
        }
    }

    /// <summary>ChatGPT review 6147107543: overflow is permanent; one gate includes the deadline.</summary>
    public sealed class KalivConfirmGateTests
    {
        private static KalivConfirmPages ThreePages()
        {
            var sb = new StringBuilder();
            for (int i = 0; i < 3 * KalivConfirmPages.PageLines; i++) sb.Append("linje ").Append(i).Append('\n');
            var p = new KalivConfirmPages(sb.ToString());
            Assert.AreEqual(3, p.Count);
            return p;
        }

        [TestCase(0)]
        [TestCase(1)]
        public void AnOverflowOnAnEarlierPage_IsNeverUndoneByALaterPageThatFits(int overflowPage)
        {
            var p = ThreePages();
            for (int page = 0; page < p.Count; page++)
            {
                p.RecordRender(page != overflowPage);
                if (page < p.Count - 1) p.Next();
            }
            Assert.IsTrue(p.AllSeen);
            Assert.IsTrue(p.Overflowed);
            Assert.IsFalse(p.CanApprove, "the last page fitting does not unblock it");
            p.Prev(); p.RecordRender(true); p.Next(); p.RecordRender(true);
            Assert.IsFalse(p.CanApprove, "re-rendering does not clear an overflow either");
        }

        [Test]
        public void AllPagesShownAndFitting_IsApprovable()
        {
            var p = ThreePages();
            p.RecordRender(true); p.Next(); p.RecordRender(true); p.Next(); p.RecordRender(true);
            Assert.IsTrue(p.CanApprove);
        }

        private static KalivConfirmGate ReadyGate(double deadline)
        {
            var p = new KalivConfirmPages("kort");
            p.RecordRender(true);
            var g = new KalivConfirmGate();
            g.Show(p, deadline);
            return g;
        }

        [Test]
        public void AnExpiredConfirmation_CannotBeReEnabled_ByNavigationBusyOrADirectCall()
        {
            // Three real pages, all read and fitted, so navigation actually changes page.
            var pages = ThreePages();
            pages.RecordRender(true); pages.Next(); pages.RecordRender(true); pages.Next(); pages.RecordRender(true);
            var g = new KalivConfirmGate();
            g.Show(pages, deadline: 100);
            Assert.IsTrue(g.CanApprove(99));
            Assert.IsFalse(g.CanApprove(100), "expired at the deadline");
            Assert.IsTrue(g.Pages.Prev());
            Assert.AreEqual(1, g.Pages.Current, "navigation really moved");
            g.Pages.RecordRender(true);
            Assert.IsFalse(g.CanApprove(101));
            Assert.IsTrue(g.Pages.Next());
            g.Pages.RecordRender(true);                                       // navigation
            Assert.IsFalse(g.CanApprove(101));
            g.Busy = true; g.Busy = false;                                    // busy toggled
            Assert.IsFalse(g.CanApprove(101));
            Assert.IsTrue(g.CanDeny, "AFVIS still works on an expired card");
        }

        [Test]
        public void NoDeadline_NeverExpires()
        {
            var g = ReadyGate(deadline: 0);
            Assert.IsTrue(g.CanApprove(1e12));
        }

        [Test]
        public void BusyOrClosed_BlocksBothAnswers()
        {
            var g = ReadyGate(0);
            g.Busy = true;
            Assert.IsFalse(g.CanApprove(0));
            Assert.IsFalse(g.CanDeny);
            g.Close();
            Assert.IsFalse(g.CanApprove(0));
            Assert.IsFalse(g.CanDeny);
        }

        [Test]
        public void ANewConfirmation_StartsFreshButNeverInheritsApproval()
        {
            var g = ReadyGate(0);
            g.Busy = true;
            g.Show(new KalivConfirmPages("ny"), 0);
            Assert.IsFalse(g.Busy);
            Assert.IsFalse(g.CanApprove(0), "the new card has not been rendered yet");
            g.Pages.RecordRender(true);
            Assert.IsTrue(g.CanApprove(0));
        }
    }
}
