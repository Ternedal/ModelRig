using NUnit.Framework;

namespace Kaliv.VR.Tests
{
    /// <summary>
    /// Read-after-write for the RAG source toggle (ChatGPT P2 on #2403): only the rig's own
    /// boolean for the asked-about source is a confirmation; a 2xx without it is not.
    /// </summary>
    public sealed class KalivRigAckTests
    {
        [Test]
        public void ConfirmedState_IsTheRigs()
        {
            Assert.IsTrue(ModelRigVrClient.TryParseEnabledAck("{\"source\":\"notes\",\"enabled\":true}", "notes", out bool on));
            Assert.IsTrue(on);
        }

        [Test]
        public void OppositeReturnedState_IsShownAsTheRigReportsIt()
        {
            // Asked to enable; the rig says it is still off. The rig wins.
            Assert.IsTrue(ModelRigVrClient.TryParseEnabledAck("{\"source\":\"notes\",\"enabled\":false}", "notes", out bool on));
            Assert.IsFalse(on);
        }

        [TestCase("{\"source\":\"notes\"}")]                     // missing field
        [TestCase("{\"source\":\"notes\",\"enabled\":null}")]     // null
        [TestCase("{\"source\":\"notes\",\"enabled\":\"true\"}")] // string, not a boolean
        [TestCase("{\"source\":\"notes\",\"enabled\":1}")]        // number
        [TestCase("{\"ok\":true}")]                               // a 2xx that says nothing
        [TestCase("not json")]
        [TestCase("")]
        public void MissingOrMalformed_IsNoConfirmation(string reply)
        {
            Assert.IsFalse(ModelRigVrClient.TryParseEnabledAck(reply, "notes", out _));
        }

        [Test]
        public void AckForAnotherSource_IsNoConfirmation()
        {
            Assert.IsFalse(ModelRigVrClient.TryParseEnabledAck("{\"source\":\"other\",\"enabled\":true}", "notes", out _));
        }

        // The reply must NAME the source it confirms (ChatGPT follow-up 6122465903).
        [TestCase("{\"enabled\":true}")]                     // source missing
        [TestCase("{\"source\":null,\"enabled\":true}")]    // source null
        [TestCase("{\"source\":\"\",\"enabled\":true}")]   // source empty
        [TestCase("{\"source\":7,\"enabled\":true}")]       // source not a string
        [TestCase("{\"source\":\"Notes\",\"enabled\":true}")] // case differs: not exact
        public void SourceNotExactlyNamed_IsNoConfirmation(string reply)
        {
            Assert.IsFalse(ModelRigVrClient.TryParseEnabledAck(reply, "notes", out _));
        }

        [Test]
        public void EmptyRequestedSource_IsNeverConfirmed()
        {
            Assert.IsFalse(ModelRigVrClient.TryParseEnabledAck("{\"source\":\"\",\"enabled\":true}", "", out _));
        }
    }
}
