using NUnit.Framework;

namespace Kaliv.VR.Tests
{
    /// <summary>
    /// A failed tool confirmation is either "nothing ran" or "unknown" — never a definitive
    /// failure when the answer was lost (ChatGPT P2.8 on #2403, review 6144653805).
    /// </summary>
    public sealed class KalivConfirmResultTests
    {
        [TestCase(410)] [TestCase(400)] [TestCase(401)] [TestCase(403)]
        [TestCase(404)] [TestCase(422)] [TestCase(429)]
        public void RefusalsBeforeExecution_AreNotRun(long status)
        {
            Assert.AreEqual(KalivConfirmOutcome.NotRun, KalivConfirmResult.Classify(status));
            StringAssert.DoesNotContain("Ukendt", KalivConfirmResult.Message(status, true, "x"));
        }

        [TestCase(0)] [TestCase(-1)] [TestCase(409)] [TestCase(408)] [TestCase(500)] [TestCase(502)]
        [TestCase(503)] [TestCase(504)] [TestCase(200)]
        public void LostOrFailedAnswers_AreUnknown(long status)
        {
            Assert.AreEqual(KalivConfirmOutcome.Unknown, KalivConfirmResult.Classify(status));
            string approve = KalivConfirmResult.Message(status, true, "POST fejlede");
            StringAssert.StartsWith("Ukendt udfald", approve);
            StringAssert.Contains("kan være udført", approve);
            StringAssert.Contains("før du beder om den igen", approve);
            StringAssert.DoesNotContain("intet blev udført", approve.ToLowerInvariant());
        }

        [Test]
        public void UnreadableTwoHundred_IsUnknown()
        {
            Assert.AreEqual(KalivConfirmOutcome.Unknown,
                            KalivConfirmResult.Classify(KalivConfirmResult.UnreadableReply));
        }

        [Test]
        public void LostDenial_SaysNothingRunsWithoutApproval()
        {
            string m = KalivConfirmResult.Message(0, false, null);
            StringAssert.StartsWith("Ukendt", m);
            StringAssert.Contains("uden din godkendelse", m);
        }

        [Test]
        public void ExpiredIsDefinite_UsedIsUnknown()
        {
            StringAssert.Contains("udløbet", KalivConfirmResult.Message(410, true, null));
            string used = KalivConfirmResult.Message(409, true, null);
            StringAssert.Contains("allerede brugt", used);
            StringAssert.StartsWith("Ukendt udfald", used);
        }
    
        private static KalivToolTurn Reply(string json) =>
            KalivToolTurn.Parse(KalivJson.TryParseObject(json));

        [Test]
        public void EmptyOrShapelessReplies_AreNotAConfirmation()
        {
            Assert.IsFalse(KalivConfirmResult.IsValidReply(null, true));
            Assert.IsFalse(KalivConfirmResult.IsValidReply(Reply("{}"), true));
            Assert.IsFalse(KalivConfirmResult.IsValidReply(Reply("{}"), false));
            Assert.IsFalse(KalivConfirmResult.IsValidReply(Reply("{\"status\":\"executed\"}"), true),
                           "an approval must name the executed write");
            Assert.IsFalse(KalivConfirmResult.IsValidReply(Reply("{\"status\":\"answered\",\"executed_write\":\"note_append\"}"), true));
            Assert.IsFalse(KalivConfirmResult.IsValidReply(
                Reply("{\"status\":\"confirmation_required\",\"executed_write\":\"note_append\"}"), true),
                "a chained proposal needs its own confirmation id");
        }

        [Test]
        public void RepliesThatContradictTheDecision_AreNotAConfirmation()
        {
            Assert.IsFalse(KalivConfirmResult.IsValidReply(Reply("{\"status\":\"denied\"}"), true));
            Assert.IsFalse(KalivConfirmResult.IsValidReply(
                Reply("{\"status\":\"executed\",\"executed_write\":\"note_append\"}"), false));
        }

        [Test]
        public void TheWorkersRealShapes_AreAccepted()
        {
            Assert.IsTrue(KalivConfirmResult.IsValidReply(
                Reply("{\"status\":\"executed\",\"answer\":\"Gjort.\",\"executed_write\":\"note_append\"}"), true));
            Assert.IsTrue(KalivConfirmResult.IsValidReply(
                Reply("{\"status\":\"confirmation_required\",\"confirmation_id\":\"c2\",\"executed_write\":\"note_append\"}"), true));
            Assert.IsTrue(KalivConfirmResult.IsValidReply(
                Reply("{\"status\":\"denied\",\"answer\":\"Handlingen blev afvist.\",\"tool\":\"note_append\"}"), false));
        }
    }
}
