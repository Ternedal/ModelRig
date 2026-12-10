using System;
using System.Collections.Generic;

namespace Kaliv.VR
{
    /// <summary>
    /// Which rig path a turn takes. The VR port of Android's TurnRouter.
    ///
    /// Android learned this the hard way: its send path and retry path computed these flags
    /// separately, the retry path had no tools branch, and a retried action turn silently
    /// became plain chat. Here, as there, both paths ask this one function.
    ///
    /// VR is rig-only — there is no cloud key on the headset — so the cloud columns of the
    /// Android table collapse: tools win when on, then document knowledge, then plain chat.
    /// </summary>
    public enum KalivTurnRoute
    {
        Chat,
        Rag,
        Tools,
    }

    public readonly struct KalivTurnPlan
    {
        public readonly KalivTurnRoute Route;

        /// <summary>A tools turn may also search documents, when knowledge is on.</summary>
        public readonly bool ToolsWithRag;

        public KalivTurnPlan(KalivTurnRoute route, bool toolsWithRag)
        {
            Route = route;
            ToolsWithRag = toolsWithRag;
        }

        public static KalivTurnPlan For(bool toolsMode, bool ragMode)
        {
            if (toolsMode) return new KalivTurnPlan(KalivTurnRoute.Tools, ragMode);
            if (ragMode) return new KalivTurnPlan(KalivTurnRoute.Rag, false);
            return new KalivTurnPlan(KalivTurnRoute.Chat, false);
        }
    }

    /// <summary>
    /// The status lines from the Kaliv design guide, section 07 — identical strings to
    /// Android's TurnStatus, so the same turn reads the same on both surfaces.
    /// </summary>
    public static class KalivTurnStatus
    {
        public const string Thinking = "Kaliv tænker …";
        public const string Rag = "Søger i din viden …";
        public const string Tools = "Kører værktøj …";
        public const string Listening = "Lytter …";
        public const string Hearing = "Kaliv lytter til dig …";

        public static string ForPlan(KalivTurnPlan plan) => plan.Route switch
        {
            KalivTurnRoute.Tools => Tools,
            KalivTurnRoute.Rag => Rag,
            _ => Thinking,
        };

        /// <summary>
        /// The rig's own phase, translated. Null means "keep the current status": an unknown
        /// phase from a newer worker must not blank the UI or force a guess. The client
        /// translates the server's words; it does not invent them.
        /// </summary>
        public static string ForPhase(string name) => name switch
        {
            "searching" => Rag,
            "generating" => Thinking,
            "tool_run" => Tools,
            _ => null,
        };
    }

    /// <summary>One retrieved excerpt: where it came from, how well it matched, what it said.</summary>
    public sealed class KalivUsedChunk
    {
        public string Source;
        public int? ChunkIndex;
        public double Score;
        public string Excerpt;
    }

    /// <summary>
    /// The outcome of a tools turn, as the rig reports it: an answer, or a proposal that has
    /// executed NOTHING and waits for a human.
    ///
    /// The confirmation id is opaque on purpose. The client never sends the arguments back,
    /// so it cannot change them between the card and the execution — the worker parked them.
    /// </summary>
    public sealed class KalivToolTurn
    {
        public const string StatusAnswered = "answered";
        public const string StatusConfirmationRequired = "confirmation_required";
        public const string StatusExecuted = "executed";
        public const string StatusDenied = "denied";

        public string Status = "";
        public string Answer = "";
        public string Tool;
        public string ConfirmationId;
        public string Summary;
        /// <summary>The tool's own risk class (read/write/desktop …), shown on the card.</summary>
        public string Risk;
        /// <summary>The finer question the human is asked: what the action actually does.</summary>
        public string Impact;
        public int ExpiresInSeconds;
        public string ExecutedWrite;
        public List<string> Sources = new List<string>();
        public List<KalivUsedChunk> Context = new List<KalivUsedChunk>();
        public string PersonName;

        public bool NeedsConfirmation =>
            Status == StatusConfirmationRequired && !string.IsNullOrEmpty(ConfirmationId);

        public static KalivToolTurn Parse(Dictionary<string, object> o)
        {
            var turn = new KalivToolTurn
            {
                Status = KalivJson.Str(o, "status"),
                Answer = KalivJson.Str(o, "answer"),
                Tool = NullIfBlank(KalivJson.Str(o, "tool")),
                ConfirmationId = NullIfBlank(KalivJson.Str(o, "confirmation_id")),
                Summary = NullIfBlank(KalivJson.Str(o, "summary")),
                Risk = NullIfBlank(KalivJson.Str(o, "risk")),
                Impact = NullIfBlank(KalivJson.Str(o, "impact")),
                ExpiresInSeconds = KalivJson.Int(o, "expires_in_seconds"),
                ExecutedWrite = NullIfBlank(KalivJson.Str(o, "executed_write")),
                PersonName = NullIfBlank(KalivJson.Str(KalivJson.Obj(o, "person"), "display_name")),
            };

            var sources = KalivJson.Arr(o, "sources");
            if (sources != null)
                foreach (var s in sources)
                    if (s is string name && name.Length > 0) turn.Sources.Add(name);

            var context = KalivJson.Arr(o, "context");
            if (context != null)
            {
                foreach (var item in context)
                {
                    var c = item as Dictionary<string, object>;
                    string src = KalivJson.Str(c, "source");
                    if (src.Length == 0) continue;   // fail closed per excerpt, as Android does
                    turn.Context.Add(new KalivUsedChunk
                    {
                        Source = src,
                        ChunkIndex = KalivJson.IsNull(c, "chunk_index") ? (int?)null : KalivJson.Int(c, "chunk_index"),
                        Score = KalivJson.Num(c, "score"),
                        Excerpt = KalivJson.Str(c, "excerpt"),
                    });
                }
            }
            return turn;
        }

        // org.json's optString returns "null" for an explicit JSON null in some paths;
        // Android filters it by hand (`it != "null"`). Do the same so both agree.
        private static string NullIfBlank(string s) =>
            string.IsNullOrWhiteSpace(s) || s == "null" ? null : s;
    }

    /// <summary>
    /// How a tool-stream line reads. The tools stream is NOT the chat contract: it has no
    /// deltas, only phases and one `result` line — and, like every other stream, an EOF
    /// without that result line is a failure rather than an empty success.
    /// </summary>
    public static class KalivToolStream
    {
        public enum LineKind { Ignored, Phase, Result, Failure }

        public static LineKind Parse(string line, out string phaseOrError, out KalivToolTurn result)
        {
            phaseOrError = null;
            result = null;
            var o = KalivJson.TryParseObject((line ?? "").Trim());
            if (o == null) return LineKind.Ignored;

            string err = KalivJson.Str(o, "error");
            if (err.Length > 0) { phaseOrError = err; return LineKind.Failure; }

            var r = KalivJson.Obj(o, "result");
            if (r != null) { result = KalivToolTurn.Parse(r); return LineKind.Result; }

            string phase = KalivJson.Str(o, "phase");
            if (phase.Length > 0) { phaseOrError = phase; return LineKind.Phase; }
            return LineKind.Ignored;
        }

        public const string Truncated =
            "værktøjsturen blev afbrudt undervejs — forbindelsen lukkede før riggen var færdig; prøv igen";
    }

    /// <summary>What a failed tools/confirm request tells the user about the action.</summary>
    public enum KalivConfirmOutcome
    {
        /// <summary>The rig refused before running anything (expired, used, disabled, bad request, auth).</summary>
        NotRun,
        /// <summary>
        /// The request may have reached the rig and the action may have run: transport loss,
        /// timeout, a 5xx, a gateway error or an unreadable 2xx.
        /// </summary>
        Unknown,
    }

    /// <summary>
    /// Classify a tools/confirm failure (ChatGPT P2.8 on #2403, reviews 6144653805, 6145692819).
    ///
    /// The worker pops a confirmation on first use, so a second request can never run the same
    /// write twice. That does NOT tell the client what the first request did: the connection can
    /// drop after the rig executed the write, the write can fail halfway (503), or the model
    /// turn after it can fail (5xx). In every such case the honest answer is "unknown", and the
    /// client must not present it as "nothing happened" nor retry by itself.
    ///
    /// 409 is unknown too. The worker answers 409 both for a used confirmation and for a tool
    /// switched off before it ran, with no typed reason; "used" can mean an earlier request
    /// carrying the same id already ran the action. Only 410 (expired: checked before
    /// execution, and an id that had run would answer 409, not 410) and request/auth refusals
    /// the rig gives before reaching the gate (400, 401, 403, 404, 405, 413, 415, 422, 429) are
    /// definitive. Everything else, including status 0 (no HTTP answer), is Unknown.
    /// </summary>
    public static class KalivConfirmResult
    {
        public static KalivConfirmOutcome Classify(long httpStatus)
        {
            switch (httpStatus)
            {
                case 400: case 401: case 403: case 404: case 405:
                case 410: case 413: case 415: case 422: case 429:
                    return KalivConfirmOutcome.NotRun;
                default:
                    return KalivConfirmOutcome.Unknown;
            }
        }

        /// <summary>The line shown to the user. Never offers or performs a retry.</summary>
        public static string Message(long httpStatus, bool approve, string detail)
        {
            if (httpStatus == 410) return "Forslaget er udløbet — intet blev udført. Bed Kaliv igen.";
            if (Classify(httpStatus) == KalivConfirmOutcome.NotRun)
                return "Riggen afviste bekræftelsen — intet blev udført. " + (detail ?? "");
            if (httpStatus == 409)
                return "Ukendt udfald: riggen kender ikke bekræftelsen længere (allerede brugt eller blokeret). " +
                       "Handlingen kan være udført. Tjek resultatet, før du beder om den igen.";
            return approve
                ? "Ukendt udfald: svaret fra riggen gik tabt eller kunne ikke læses, efter din godkendelse blev sendt. " +
                  "Handlingen kan være udført. Tjek resultatet, før du beder om den igen."
                : "Ukendt om afvisningen nåede riggen. Intet udføres uden din godkendelse, " +
                  "og forslaget udløber af sig selv.";
        }

        /// <summary>
        /// Whether a 2xx reply is a real answer to THIS decision, in the shape the worker sends
        /// (tools_confirm_chat). Approve: "executed" or a chained "confirmation_required" with a
        /// new id, both naming the executed write. Deny: "denied". Anything else — {} included,
        /// or an answer that contradicts the decision — is not a confirmation and is treated as
        /// an unknown outcome.
        /// </summary>
        public static bool IsValidReply(KalivToolTurn turn, bool approve)
        {
            if (turn == null) return false;
            if (!approve) return turn.Status == KalivToolTurn.StatusDenied;
            if (string.IsNullOrEmpty(turn.ExecutedWrite)) return false;
            return turn.Status == KalivToolTurn.StatusExecuted || turn.NeedsConfirmation;
        }

        /// <summary>
        /// The same verdict for a 2xx body the client cannot read: the rig answered, so the
        /// action may well have run.
        /// </summary>
        public const long UnreadableReply = -1;
    }

    /// <summary>
    /// Rich-text safety for the two views that use Unity markup (transcript, confirmation card).
    /// Unity's Text has no escape for markup: a zero-width space after every '<' keeps rig text
    /// (an answer, a tool, a person name) from being read as a tag, while it reads the same.
    /// </summary>
    public static class KalivRichText
    {
        public static string Escape(string s) =>
            string.IsNullOrEmpty(s) ? "" : s.Replace("<", "<\u200B");

        /// <summary>The speaker line of a transcript message; the rig's person name is escaped.</summary>
        public static string Speaker(bool user, string person) =>
            user ? "DIG" : string.IsNullOrEmpty(person) ? "KALIV" : "KALIV · " + Escape(person.ToUpperInvariant());
    }

    /// <summary>
    /// The confirmation card's text, split into pages that each fit the card (ChatGPT P2 on
    /// #2403, review 6146830432). A summary is never cut off: every word is on some page, and
    /// approval stays locked until the LAST page has been shown — a consequence written on the
    /// last line can not be approved unread. Wrapping is deliberately conservative (fewer
    /// characters per line than the box holds); the panel additionally refuses approval if a
    /// page still does not fit when rendered.
    /// </summary>
    public sealed class KalivConfirmPages
    {
        /// <summary>Characters per line: the 740 px box holds ~80 at 18 pt; 60 leaves margin.</summary>
        public const int LineChars = 60;
        /// <summary>Summary lines per page under the tool/impact header: the box holds ~9.</summary>
        public const int PageLines = 6;

        private readonly List<List<string>> _pages = new List<List<string>>();
        private int _seenUpTo;

        public int Count => _pages.Count;
        public int Current { get; private set; }

        /// <summary>True once every page has been shown at least once.</summary>
        public bool AllSeen => _seenUpTo >= _pages.Count - 1;

        /// <summary>
        /// Every page has been shown AND every one of them fitted when rendered. An overflow
        /// recorded for ANY page blocks approval for this confirmation for good — a later page
        /// that fits does not undo it (ChatGPT P2.1, review 6147107543).
        /// </summary>
        public bool CanApprove => AllSeen && !Overflowed && _fitted.Count == _pages.Count;

        /// <summary>A page did not fit when rendered. Permanent for this confirmation.</summary>
        public bool Overflowed { get; private set; }

        private readonly HashSet<int> _fitted = new HashSet<int>();

        /// <summary>Record how the CURRENT page rendered.</summary>
        public void RecordRender(bool fits)
        {
            if (fits) _fitted.Add(Current);
            else Overflowed = true;
        }

        public IReadOnlyList<string> Lines => _pages[Current];

        public KalivConfirmPages(string summary, int lineChars = LineChars, int pageLines = PageLines)
        {
            var lines = Wrap(summary ?? "", Math.Max(8, lineChars));
            int per = Math.Max(1, pageLines);
            for (int i = 0; i < lines.Count; i += per)
                _pages.Add(lines.GetRange(i, Math.Min(per, lines.Count - i)));
            if (_pages.Count == 0) _pages.Add(new List<string> { "" });
            Current = 0;
            _seenUpTo = 0;
        }

        public bool Next()
        {
            if (Current >= _pages.Count - 1) return false;
            Current++;
            if (Current > _seenUpTo) _seenUpTo = Current;
            return true;
        }

        public bool Prev()
        {
            if (Current <= 0) return false;
            Current--;
            return true;
        }

        /// <summary>Word wrap; explicit newlines kept; a word longer than a line is split.</summary>
        public static List<string> Wrap(string text, int width)
        {
            var result = new List<string>();
            foreach (var para in text.Replace("\r\n", "\n").Replace('\r', '\n').Split('\n'))
            {
                var line = new System.Text.StringBuilder();
                foreach (var raw in para.Split(' '))
                {
                    string word = raw;
                    while (word.Length > width)
                    {
                        if (line.Length > 0) { result.Add(line.ToString()); line.Length = 0; }
                        result.Add(word.Substring(0, width));
                        word = word.Substring(width);
                    }
                    if (word.Length == 0) continue;
                    if (line.Length > 0 && line.Length + 1 + word.Length > width) { result.Add(line.ToString()); line.Length = 0; }
                    if (line.Length > 0) line.Append(' ');
                    line.Append(word);
                }
                result.Add(line.ToString());
            }
            while (result.Count > 1 && result[result.Count - 1].Length == 0) result.RemoveAt(result.Count - 1);
            return result;
        }
    }

    /// <summary>
    /// The ONE rule for whether GODKEND may be pressed and an approval sent (ChatGPT P2.2,
    /// review 6147107543): a card is open, not busy, not expired, and its pages were all shown
    /// and all fitted. The button state, page navigation, busy changes, the expiry tick and the
    /// app's own guard all ask this — none can re-enable an expired or unread approval.
    /// </summary>
    public sealed class KalivConfirmGate
    {
        public KalivConfirmPages Pages { get; private set; }
        public bool Busy { get; set; }

        /// <summary>Absolute deadline in the caller's clock; 0 = no expiry.</summary>
        public double Deadline { get; private set; }

        public bool Open => Pages != null;

        public void Show(KalivConfirmPages pages, double deadline)
        {
            Pages = pages;
            Deadline = deadline;
            Busy = false;
        }

        public void Close() { Pages = null; Deadline = 0; Busy = false; }

        public bool Expired(double now) => Deadline > 0 && now >= Deadline;

        public bool CanApprove(double now) => Open && !Busy && !Expired(now) && Pages.CanApprove;

        /// <summary>AFVIS: any open card that is not busy may be refused, expired or not.</summary>
        public bool CanDeny => Open && !Busy;
    }
}
