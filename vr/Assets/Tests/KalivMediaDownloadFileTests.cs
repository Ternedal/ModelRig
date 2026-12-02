using System;
using System.IO;
using NUnit.Framework;

namespace Kaliv.VR.Tests
{
    /// <summary>
    /// Partial files, promotion and setup failures of a rig media download (ChatGPT P2.7 on
    /// #2403, review 6144653805). Real files in a fresh temp folder per test.
    /// </summary>
    public sealed class KalivMediaDownloadFileTests
    {
        private string _dir;
        private string _path;

        [SetUp]
        public void SetUp()
        {
            _dir = Path.Combine(Path.GetTempPath(), "kaliv-dl-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(_dir);
            _path = Path.Combine(_dir, "clip.mp4");
        }

        [TearDown]
        public void TearDown()
        {
            try { Directory.Delete(_dir, true); } catch (IOException) { }
        }

        private static string Write(string file, int bytes, byte fill)
        {
            var data = new byte[bytes];
            for (int i = 0; i < bytes; i++) data[i] = fill;
            File.WriteAllBytes(file, data);
            return file;
        }

        [Test]
        public void OverlappingRequestsForOneItem_GetDifferentPartials()
        {
            string a = KalivMediaCache.PartialPathFor(_path);
            string b = KalivMediaCache.PartialPathFor(_path);
            Assert.AreNotEqual(a, b);
            StringAssert.StartsWith(_path + ".", a);
            StringAssert.EndsWith(KalivMediaCache.PartialSuffix, a);
            Assert.AreEqual(_dir, Path.GetDirectoryName(a));
        }

        [Test]
        public void OverlappingRequests_BothSucceed_FirstValidCopyIsKept()
        {
            string a = Write(KalivMediaCache.PartialPathFor(_path), 100, 1);
            string b = Write(KalivMediaCache.PartialPathFor(_path), 100, 2);

            Assert.IsNull(KalivMediaCache.Promote(a, _path, 100));
            Assert.IsNull(KalivMediaCache.Promote(b, _path, 100), "the later request reuses the valid copy");

            Assert.IsTrue(KalivMediaCache.IsValid(_path, 100));
            Assert.AreEqual(1, File.ReadAllBytes(_path)[0], "a valid copy is never replaced by a racing request");
            Assert.IsFalse(File.Exists(a));
            Assert.IsFalse(File.Exists(b), "the losing request removes only its own partial");
        }

        [Test]
        public void AFailingRequest_NeverTouchesAnotherRequestsPartialOrTheValidCopy()
        {
            string good = Write(KalivMediaCache.PartialPathFor(_path), 100, 1);
            string torn = Write(KalivMediaCache.PartialPathFor(_path), 40, 2);

            Assert.IsNotNull(KalivMediaCache.Promote(torn, _path, 100));
            Assert.IsFalse(File.Exists(torn));
            Assert.IsTrue(File.Exists(good), "the other live request's partial survives");
            Assert.IsFalse(File.Exists(_path));

            Assert.IsNull(KalivMediaCache.Promote(good, _path, 100));
            Write(KalivMediaCache.PartialPathFor(_path), 10, 3);   // a third, still running
            string torn2 = Write(KalivMediaCache.PartialPathFor(_path), 99, 4);
            Assert.IsNotNull(KalivMediaCache.Promote(torn2, _path, 100));
            Assert.IsTrue(KalivMediaCache.IsValid(_path, 100), "a torn download never removes a valid copy");
            Assert.AreEqual(1, File.ReadAllBytes(_path)[0]);
        }

        [Test]
        public void ManyConcurrentPromotions_AllSucceedAndLeaveOneValidCopy()
        {
            for (int round = 0; round < 20; round++)
            {
                if (File.Exists(_path)) File.Delete(_path);
                const int n = 8;
                var partials = new string[n];
                var errors = new string[n];
                for (int i = 0; i < n; i++) partials[i] = Write(KalivMediaCache.PartialPathFor(_path), 4096, (byte)(i + 1));
                var threads = new System.Threading.Thread[n];
                using var go = new System.Threading.ManualResetEventSlim(false);
                for (int i = 0; i < n; i++)
                {
                    int k = i;
                    threads[i] = new System.Threading.Thread(() => { go.Wait(); errors[k] = KalivMediaCache.Promote(partials[k], _path, 4096); });
                    threads[i].Start();
                }
                go.Set();
                foreach (var t in threads) t.Join();
                for (int i = 0; i < n; i++) Assert.IsNull(errors[i], $"round {round} request {i}: {errors[i]}");
                Assert.IsTrue(KalivMediaCache.IsValid(_path, 4096));
                Assert.AreEqual(0, Directory.GetFiles(_dir, "*" + KalivMediaCache.PartialSuffix).Length);
            }
        }

        [Test]
        public void AnInvalidExistingCopy_IsReplaced()
        {
            Write(_path, 30, 9);
            string a = Write(KalivMediaCache.PartialPathFor(_path), 100, 1);
            Assert.IsNull(KalivMediaCache.Promote(a, _path, 100));
            Assert.IsTrue(KalivMediaCache.IsValid(_path, 100));
            Assert.AreEqual(1, File.ReadAllBytes(_path)[0]);
            Assert.IsFalse(File.Exists(a));
        }

        [Test]
        public void MissingPartial_IsAnErrorAndLeavesTheCacheAlone()
        {
            Assert.IsNotNull(KalivMediaCache.Promote(Path.Combine(_dir, "gone.part"), _path, 100));
            Assert.IsFalse(File.Exists(_path));
        }

        [Test]
        public void SetupFailure_IsReportedAndRemovesThePartial()
        {
            string partial = Write(KalivMediaCache.PartialPathFor(_path), 5, 1);
            foreach (Exception e in new Exception[]
                     {
                         new IOException("disk full"), new UnauthorizedAccessException("read-only"),
                         new ArgumentException("bad path"), new NotSupportedException("x"),
                         new InvalidOperationException("y"),
                     })
            {
                Write(partial, 5, 1);
                string error = KalivMediaCache.GuardSetup(() => throw e, partial);
                Assert.IsNotNull(error, e.GetType().Name);
                StringAssert.Contains(e.Message, error);
                Assert.IsFalse(File.Exists(partial), e.GetType().Name);
            }
        }

        [Test]
        public void SetupSuccess_RunsTheSetupAndKeepsThePartial()
        {
            string partial = Write(KalivMediaCache.PartialPathFor(_path), 5, 1);
            bool ran = false;
            Assert.IsNull(KalivMediaCache.GuardSetup(() => ran = true, partial));
            Assert.IsTrue(ran);
            Assert.IsTrue(File.Exists(partial));
        }

        [Test]
        public void StaleSweep_RemovesOnlyOldPartials()
        {
            DateTime now = DateTime.UtcNow;
            string old = Write(KalivMediaCache.PartialPathFor(_path), 5, 1);
            string fresh = Write(KalivMediaCache.PartialPathFor(_path), 5, 2);
            string legacy = Write(_path + ".part", 5, 3);
            Write(_path, 100, 4);
            File.SetLastWriteTimeUtc(old, now.AddHours(-7));
            File.SetLastWriteTimeUtc(legacy, now.AddDays(-2));
            File.SetLastWriteTimeUtc(_path, now.AddDays(-30));

            Assert.AreEqual(2, KalivMediaCache.SweepStalePartials(_dir, TimeSpan.FromHours(6), now));
            Assert.IsFalse(File.Exists(old));
            Assert.IsFalse(File.Exists(legacy));
            Assert.IsTrue(File.Exists(fresh), "a live download's partial is kept");
            Assert.IsTrue(File.Exists(_path), "a cached medium is never swept");
            Assert.AreEqual(0, KalivMediaCache.SweepStalePartials(Path.Combine(_dir, "none"), TimeSpan.Zero, now));
        }
    }
}
