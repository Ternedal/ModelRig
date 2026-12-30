using System;
using System.Collections.Generic;
using System.IO;
using NUnit.Framework;

namespace Kaliv.VR.Tests
{
    /// <summary>History persistence recovery and the history bound (ChatGPT P2.4/P2.5 on #2403).</summary>
    public sealed class KalivConversationPersistTests
    {
        private string _dir;
        private string Path_ => Path.Combine(_dir, "history.json");

        [SetUp] public void SetUp() { _dir = Path.Combine(Path.GetTempPath(), "kaliv-conv-" + Guid.NewGuid().ToString("N")); Directory.CreateDirectory(_dir); }
        [TearDown] public void TearDown() { try { Directory.Delete(_dir, true); } catch (IOException) { } }

        private static KalivConversation With(params string[] userTexts)
        {
            var c = new KalivConversation();
            foreach (var t in userTexts) c.Add(new KalivMessage { Role = "user", Text = t });
            return c;
        }

        [Test]
        public void SaveThenLoad_RoundTrips_AndLeavesNoTmp()
        {
            With("a", "b").Save(Path_);
            With("a", "b", "c").Save(Path_);   // replace an existing file
            var loaded = new KalivConversation();
            Assert.IsTrue(loaded.Load(Path_));
            Assert.AreEqual(3, loaded.Count);
            Assert.IsFalse(File.Exists(KalivConversation.TempPathFor(Path_)));
        }

        [Test]
        public void CrashAfterDeleteBeforeMove_IsRecoveredFromTmp()
        {
            // The old non-atomic window: main file gone, complete .tmp left behind.
            File.WriteAllText(KalivConversation.TempPathFor(Path_), With("x", "y").ToJson());
            var loaded = new KalivConversation();
            Assert.IsTrue(loaded.Load(Path_), "a complete .tmp must be recovered");
            Assert.AreEqual(2, loaded.Count);
            Assert.IsTrue(File.Exists(Path_), "recovered history is promoted");
            Assert.IsFalse(File.Exists(KalivConversation.TempPathFor(Path_)));
        }

        [Test]
        public void CompleteTmpNextToOldFile_TheNewerSaveWins()
        {
            With("old").Save(Path_);
            File.WriteAllText(KalivConversation.TempPathFor(Path_), With("new1", "new2").ToJson());
            var loaded = new KalivConversation();
            Assert.IsTrue(loaded.Load(Path_));
            Assert.AreEqual(2, loaded.Count);
        }

        [Test]
        public void TornTmp_IsDiscarded_AndTheMainFileIsUsed()
        {
            With("keep", "me").Save(Path_);
            string full = With("a", "b", "c").ToJson();
            File.WriteAllText(KalivConversation.TempPathFor(Path_), full.Substring(0, full.Length / 2));
            var loaded = new KalivConversation();
            Assert.IsTrue(loaded.Load(Path_));
            Assert.AreEqual(2, loaded.Count);
            Assert.IsFalse(File.Exists(KalivConversation.TempPathFor(Path_)), "a torn .tmp is removed");
        }

        [Test]
        public void NothingOnDisk_LoadsNothing()
        {
            Assert.IsFalse(new KalivConversation().Load(Path_));
        }

        [Test]
        public void Trim_BoundHoldsForTwoOrMoreMessages()
        {
            var convo = new List<(string, string)> { ("user", new string('a', 15_000)), ("assistant", new string('b', 15_000)), ("user", "hi") };
            var t = KalivConversation.Trim(convo, 20, 24_000);
            int total = 0; foreach (var m in t) total += m.Item2.Length;
            Assert.LessOrEqual(total, 24_000);
            Assert.AreEqual("hi", t[t.Count - 1].Item2, "the newest message is always kept");
        }

        [Test]
        public void Trim_ParityException_ALoneOversizedNewestMessageIsKeptWhole()
        {
            // Same as Android trimHistory and the worker's _trim_history: the user's own newest
            // message is never cut, so the bound applies to resent history, not to one message.
            var big = new string('z', 30_000);
            var t = KalivConversation.Trim(new List<(string, string)> { ("user", "older"), ("user", big) }, 20, 24_000);
            Assert.AreEqual(1, t.Count);
            Assert.AreEqual(30_000, t[0].Item2.Length);
        }
    }
}
