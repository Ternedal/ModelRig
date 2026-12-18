using System.IO;
using NUnit.Framework;

namespace Kaliv.VR.Tests
{
    /// <summary>Rig media cache namespacing and validity (ChatGPT P2.6/P2.7 on #2403).</summary>
    public sealed class KalivMediaCacheTests
    {
        private const string Token = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

        [Test]
        public void SameIdAndSize_DifferentRigs_DoNotShareACacheFolder()
        {
            Assert.AreNotEqual(KalivMediaCache.Scope("http://192.168.1.10:8080", Token),
                               KalivMediaCache.Scope("http://192.168.1.11:8080", Token));
        }

        [Test]
        public void SameRig_RePairedToken_GetsANewScope()
        {
            Assert.AreNotEqual(KalivMediaCache.Scope("http://rig:8080", Token),
                               KalivMediaCache.Scope("http://rig:8080", Token.Replace('0', '1')));
        }

        [Test]
        public void Scope_IsStable_AndNormalizesTheUrl()
        {
            Assert.AreEqual(KalivMediaCache.Scope("http://Rig:8080/", Token),
                            KalivMediaCache.Scope(" http://rig:8080 ", Token + " "));
        }

        [Test]
        public void Scope_NeverContainsTheToken()
        {
            string scope = KalivMediaCache.Scope("http://rig:8080", Token);
            StringAssert.DoesNotContain(Token.Substring(0, 12), scope);
            Assert.AreEqual(24, scope.Length);
        }

        [TestCase("abc-123_X", "video/mp4", "abc-123_X.mp4")]
        [TestCase("img1", "image/jpeg", "img1.jpg")]
        [TestCase("img2", "application/octet-stream", "img2")]
        public void PlainIds_KeepTheirName(string id, string mime, string expected)
        {
            Assert.AreEqual(expected, KalivMediaCache.FileName(id, mime));
        }

        [TestCase("../../etc/passwd")]
        [TestCase("a/b")]
        [TestCase("a\\b")]
        [TestCase("..")]
        [TestCase("")]
        [TestCase(null)]
        public void UnsafeIds_AreHashed_AndCannotLeaveTheFolder(string id)
        {
            string name = KalivMediaCache.FileName(id, "video/mp4");
            StringAssert.StartsWith("h", name);
            Assert.AreEqual(name, Path.GetFileName(name), "no directory part");
            StringAssert.DoesNotContain("..", name);
        }

        [Test]
        public void LengthMatches_RequiresTheExactDeclaredPositiveSize()
        {
            Assert.IsTrue(KalivMediaCache.LengthMatches(1000, 1000));
            Assert.IsFalse(KalivMediaCache.LengthMatches(999, 1000), "short download");
            Assert.IsFalse(KalivMediaCache.LengthMatches(1001, 1000), "long download");
            Assert.IsFalse(KalivMediaCache.LengthMatches(0, 0), "no declared size is never a valid copy");
            Assert.IsFalse(KalivMediaCache.LengthMatches(-1, 1000), "missing file");
        }
    }
}
