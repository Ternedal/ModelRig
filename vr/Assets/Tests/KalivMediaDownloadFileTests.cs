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
            KalivMediaCache.BeforeInstallForTests = null;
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
                Assert.AreEqual(0, KalivMediaCache.LocksInUse, "no lock outlives its promotions");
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
        public void Sweep_KeepsEveryActivePartialHoweverOld_AndRemovesOrphans()
        {
            DateTime now = DateTime.UtcNow;
            string live = Write(KalivMediaCache.PartialPathFor(_path), 5, 1);       // still downloading
            string finished = Write(KalivMediaCache.PartialPathFor(_path), 5, 2);   // request over, file left behind
            KalivMediaCache.Release(finished);
            string legacy = Write(_path + ".part", 5, 3);                            // from an older app run
            Write(_path, 100, 4);
            File.SetLastWriteTimeUtc(live, now.AddDays(-3));   // a long download with no timeout
            File.SetLastWriteTimeUtc(_path, now.AddDays(-30));

            Assert.AreEqual(2, KalivMediaCache.SweepStalePartials(_dir));
            Assert.IsTrue(File.Exists(live), "an active download is never swept, whatever its age");
            Assert.IsFalse(File.Exists(finished));
            Assert.IsFalse(File.Exists(legacy));
            Assert.IsTrue(File.Exists(_path), "a cached medium is never swept");

            KalivMediaCache.Release(live);
            Assert.AreEqual(1, KalivMediaCache.SweepStalePartials(_dir), "swept once its request is over");
            Assert.AreEqual(0, KalivMediaCache.SweepStalePartials(Path.Combine(_dir, "none")));
        }

        /// <summary>
        /// The exact interleaving from review 6145692819, made deterministic: the destination
        /// starts INVALID; request A has validated it and is about to install when request B
        /// tries to promote. B must not get in between; afterwards the first installed valid
        /// copy (A's bytes) is kept and B's partial is dropped.
        /// </summary>
        [Test]
        public void InterleavedPromotion_OntoAnInvalidDestination_KeepsTheWinnersBytes()
        {
            Write(_path, 30, 9);   // invalid: wrong size
            string a = Write(KalivMediaCache.PartialPathFor(_path), 100, 0xAA);
            string b = Write(KalivMediaCache.PartialPathFor(_path), 100, 0xBB);
            string errorB = "not run";
            bool bFinishedInsideAWindow = false;
            System.Threading.Thread tb = null;

            KalivMediaCache.BeforeInstallForTests = p =>
            {
                KalivMediaCache.BeforeInstallForTests = null;   // only A's install is intercepted
                tb = new System.Threading.Thread(() => errorB = KalivMediaCache.Promote(b, _path, 100));
                tb.Start();
                // B runs while A sits between its check and its install. Without the per-
                // destination lock B installs its valid copy here and A then overwrites it.
                bFinishedInsideAWindow = tb.Join(500);
            };

            Assert.IsNull(KalivMediaCache.Promote(a, _path, 100));
            Assert.IsTrue(tb.Join(5000));
            Assert.IsFalse(bFinishedInsideAWindow, "B must wait for A's validate-and-install to finish");
            Assert.IsNull(errorB, "B succeeds by reusing A's valid copy");
            byte[] bytes = File.ReadAllBytes(_path);
            Assert.AreEqual(100, bytes.Length);
            Assert.AreEqual(0xAA, bytes[0], "the winner's bytes are retained");
            Assert.AreEqual(0xAA, bytes[99]);
            Assert.IsFalse(File.Exists(a));
            Assert.IsFalse(File.Exists(b));
            Assert.AreEqual(0, KalivMediaCache.LocksInUse);
        }

        [Test]
        public void AValidDestination_IsNeverInstalledOver()
        {
            // The seam sits between validation and install, inside the lock, and runs only
            // when an install actually happens.
            Write(_path, 30, 9);
            string a = Write(KalivMediaCache.PartialPathFor(_path), 100, 0xAA);
            int calls = 0;
            KalivMediaCache.BeforeInstallForTests = p => calls++;
            Assert.IsNull(KalivMediaCache.Promote(a, _path, 100));
            Assert.AreEqual(1, calls, "the seam runs once, between validation and install");
            string again = Write(KalivMediaCache.PartialPathFor(_path), 100, 0xCC);
            Assert.IsNull(KalivMediaCache.Promote(again, _path, 100));
            Assert.AreEqual(1, calls, "a valid destination is never installed over");
            Assert.AreEqual(0xAA, File.ReadAllBytes(_path)[0]);
        }
    }
}
