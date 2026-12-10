using NUnit.Framework;

namespace Kaliv.VR.Tests
{
    /// <summary>
    /// Late replies across a source switch, in BOTH directions, and competing actions within a
    /// source (ChatGPT reviews 6134728745 / 6137615797 on #2403).
    /// </summary>
    public sealed class KalivMediaGenerationsTests
    {
        [Test]
        public void StashToRig_LateStashReplyIsStale()
        {
            var g = new KalivMediaGenerations();
            g.ShowStash();
            int list = g.BeginStashList();
            var (rg, rt) = g.BeginRoulette();
            g.ShowRig();
            Assert.IsFalse(g.StashCurrent(list), "a late Stash list must not overwrite the rig list");
            Assert.IsFalse(g.RouletteCurrent(rg, rt), "a late roulette must not start playback");
        }

        [Test]
        public void RigToStash_LateRigReplyIsStale()
        {
            var g = new KalivMediaGenerations();
            g.ShowRig();
            int page = g.BeginRigPage();
            Assert.IsTrue(g.RigCurrent(page));
            g.ShowStash();
            Assert.IsFalse(g.RigCurrent(page), "a late rig page/thumbnail must not reach the Stash list");
        }

        [Test]
        public void SwitchingBack_DoesNotReviveAnOldRequest()
        {
            var g = new KalivMediaGenerations();
            g.ShowRig();
            int page = g.BeginRigPage();
            g.ShowStash();
            g.ShowRig();
            Assert.IsFalse(g.RigCurrent(page), "rig -> Stash -> rig: the first rig request stays stale");

            g.ShowStash();
            int list = g.BeginStashList();
            g.ShowRig();
            g.ShowStash();
            Assert.IsFalse(g.StashCurrent(list), "Stash -> rig -> Stash: the first Stash request stays stale");
        }

        [Test]
        public void NewerRigPage_SupersedesOlder()
        {
            var g = new KalivMediaGenerations();
            int first = g.BeginRigPage();
            int second = g.BeginRigPage();
            Assert.IsFalse(g.RigCurrent(first));
            Assert.IsTrue(g.RigCurrent(second));
        }

        [Test]
        public void FacetRequest_SupersedesAListLoadInFlight_AndAnOlderFacet()
        {
            var g = new KalivMediaGenerations();
            g.ShowStash();
            int list = g.BeginStashList();
            int facetA = g.BeginStashList();
            int facetB = g.BeginStashList();
            Assert.IsFalse(g.StashCurrent(list), "the facet picker replaces the list");
            Assert.IsFalse(g.StashCurrent(facetA), "an older facet request loses to the newer one");
            Assert.IsTrue(g.StashCurrent(facetB));
        }

        [Test]
        public void OnlyTheNewestRoulettePlays_AndRouletteDoesNotCancelTheList()
        {
            var g = new KalivMediaGenerations();
            g.ShowStash();
            int list = g.BeginStashList();
            var (g1, t1) = g.BeginRoulette();
            var (g2, t2) = g.BeginRoulette();
            Assert.IsFalse(g.RouletteCurrent(g1, t1), "the older roulette must not play");
            Assert.IsTrue(g.RouletteCurrent(g2, t2));
            Assert.IsTrue(g.StashCurrent(list), "roulette does not invalidate the list being shown");
        }

        [Test]
        public void RouletteStartedBeforeANewList_IsStale()
        {
            var g = new KalivMediaGenerations();
            g.ShowStash();
            var (rg, rt) = g.BeginRoulette();
            g.BeginStashList();   // a new filter/list replaces the context the roulette was for
            Assert.IsFalse(g.RouletteCurrent(rg, rt));
        }

        [Test]
        public void StashRequestWhileRigIsActive_NeverTouchesTheBrowser()
        {
            var g = new KalivMediaGenerations();
            g.ShowRig();
            int list = g.BeginStashList();
            var (rg, rt) = g.BeginRoulette();
            Assert.IsFalse(g.StashCurrent(list));
            Assert.IsFalse(g.RouletteCurrent(rg, rt));
        }

        // ---- P2.3: a rig download must not open playback after the user has moved on ----

        [Test]
        public void Playback_BackOrClose_CancelsTheDownloadInFlight()
        {
            var g = new KalivMediaGenerations();
            int t = g.BeginPlayback();
            Assert.IsTrue(g.PlaybackCurrent(t));
            g.CancelPlayback();   // TILBAGE, LUK/CloseMedia, ForgetRig
            Assert.IsFalse(g.PlaybackCurrent(t), "a late completion must not open playback");
        }

        [Test]
        public void Playback_ANewSelectionSupersedesTheOld()
        {
            var g = new KalivMediaGenerations();
            int first = g.BeginPlayback();
            int second = g.BeginPlayback();
            Assert.IsFalse(g.PlaybackCurrent(first));
            Assert.IsTrue(g.PlaybackCurrent(second));
        }

        [Test]
        public void Playback_SourceSwitchInEitherDirectionCancelsIt()
        {
            var g = new KalivMediaGenerations();
            int t1 = g.BeginPlayback();
            g.ShowStash();
            Assert.IsFalse(g.PlaybackCurrent(t1), "rig download, then switch to Stash");
            int t2 = g.BeginPlayback();
            g.ShowRig();
            Assert.IsFalse(g.PlaybackCurrent(t2), "switch to the rig");
        }

        [Test]
        public void Playback_UnrelatedListActivityDoesNotCancelIt()
        {
            var g = new KalivMediaGenerations();
            g.ShowRig();
            int t = g.BeginPlayback();
            g.BeginRigPage();   // paging the gallery while a video downloads
            Assert.IsTrue(g.PlaybackCurrent(t));
        }

        [Test]
        public void Restore_SetsTheSourceWithoutInventingRequests()
        {
            var g = new KalivMediaGenerations();
            g.Restore(true);
            Assert.IsTrue(g.StashActive);
            Assert.IsTrue(g.StashCurrent(g.StashGen));
            Assert.IsFalse(g.RigCurrent(g.RigGen));
        }
    }
}
