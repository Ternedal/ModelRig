package httpapi

import (
	"net/http"
	"strconv"
	"strings"
	"testing"
)

// U1-S2b-3: voice turns are recorded after the turn: the transcript as the
// user message, then the reply.

const (
	voicePath       = "/api/v1/voice/converse"
	voiceStreamPath = "/api/v1/voice/converse/stream"
)

func voiceBody() string {
	return `{"audio_base64":"UklGRiQAAABXQVZF","language":"da","history":[{"role":"user","content":"før"}]}`
}

func voiceBuffered(transcript, reply string) string {
	return `{"transcript":` + strconv.Quote(transcript) + `,"reply":` + strconv.Quote(reply) +
		`,"model":"qwen","via_cloud":false,"language":"da","total_s":1.2,"audio_base64":"UklGRg=="}`
}

func voiceLines(transcript, reply string) []string {
	return []string{
		`{"type": "transcript", "text": ` + strconv.Quote(transcript) + `}`,
		`{"type": "chunk", "index": 0, "text": "Hej.", "audio_base64": "UklGRg==", "synth_s": 0.1, "ttfa_s": 1.0, "utterance_id": null}`,
		`{"type": "done", "reply": ` + strconv.Quote(reply) + `, "model": "qwen", "via_cloud": false, "language": "da", "time_to_first_audio_s": 1.0, "total_s": 2.0}`,
	}
}

func voiceWorker(status int, body string, lines []string) func(w http.ResponseWriter, req *http.Request) {
	return func(w http.ResponseWriter, req *http.Request) {
		if req.URL.Path == "/voice/converse/stream" {
			w.Header().Set("Content-Type", "application/x-ndjson")
			w.WriteHeader(status)
			for _, l := range lines {
				_, _ = w.Write([]byte(l + "\n"))
			}
			return
		}
		if req.URL.Path != "/voice/converse/upload" {
			http.NotFound(w, req)
			return
		}
		w.WriteHeader(status)
		_, _ = w.Write([]byte(body))
	}
}

func TestRecordedVoiceTurnStoresTranscriptAndReplyOnBothRoutes(t *testing.T) {
	for _, path := range []string{voicePath, voiceStreamPath} {
		t.Run(path, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(voiceWorker(200, voiceBuffered("Hvad er klokken?", "Klokken er 14."),
				voiceLines("Hvad er klokken?", "Klokken er 14.")))
			body := voiceBody()
			rec := r.call("POST", path, convWinToken, body, turnHeaders(convTestID, turnUserID))
			if rec.Code != http.StatusOK {
				t.Fatalf("voice = %d %s", rec.Code, rec.Body.String())
			}
			r.mu.Lock()
			sent := append([]string(nil), r.workerBody...)
			r.mu.Unlock()
			want := "/voice/converse/upload "
			if path == voiceStreamPath {
				want = "/voice/converse/stream "
			}
			if len(sent) != 1 || sent[0] != want+body {
				t.Fatalf("worker got %q, want the body unchanged", sent)
			}
			h := r.history()
			if len(h) != 2 || h[0]["role"] != "user" || h[0]["content"] != "Hvad er klokken?" ||
				h[0]["client_message_id"] != turnUserID || h[1]["content"] != "Klokken er 14." ||
				h[1]["client_message_id"] != conversationReplyClientID(turnUserID) {
				t.Fatalf("history = %v", h)
			}
		})
	}
}

// U4-P4a: who answered comes through to the app byte for byte, and is not part of what is kept.
func TestRecordedVoiceTurnPassesOnWhoAnswered(t *testing.T) {
	who := `, "person": {"person_id": "p-1", "display_name": "S\u00f8s \u00c5", "person_revision": "person-r0003", "personality_revision": "personality-r0001"}}`
	lines := voiceLines("Hvem er du?", "Det er mig.")
	lines[2] = strings.TrimSuffix(lines[2], "}") + who
	buffered := strings.TrimSuffix(strings.TrimSpace(voiceBuffered("Hvem er du?", "Det er mig.")), "}") + who
	for path, want := range map[string]string{voicePath: buffered, voiceStreamPath: strings.Join(lines, "\n") + "\n"} {
		r := newTurnRig(t)
		r.create()
		r.setWorker(voiceWorker(200, buffered, lines))
		rec := r.call("POST", path, convWinToken, voiceBody(), turnHeaders(convTestID, turnUserID))
		if rec.Code != http.StatusOK || rec.Body.String() != want {
			t.Fatalf("%s = %d %s", path, rec.Code, rec.Body.String())
		}
		if h := r.history(); len(h) != 2 || h[0]["content"] != "Hvem er du?" || h[1]["content"] != "Det er mig." {
			t.Fatalf("%s: history = %v", path, h)
		}
	}
}

func TestVoiceWithoutHeadersIsUnchanged(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(voiceWorker(200, voiceBuffered("q", "a"), voiceLines("q", "a")))
	for _, path := range []string{voicePath, voiceStreamPath} {
		if rec := r.call("POST", path, convWinToken, voiceBody(), nil); rec.Code != http.StatusOK {
			t.Fatalf("%s = %d", path, rec.Code)
		}
	}
	if h := r.history(); len(h) != 0 {
		t.Fatalf("history = %v", h)
	}
}

// A turn that did not end complete records nothing: neither the transcript
// nor the reply.
func TestIncompleteVoiceTurnsRecordNothing(t *testing.T) {
	tr := `{"type": "transcript", "text": "hej"}`
	done := `{"type": "done", "reply": "svar"}`
	cases := map[string]struct {
		path   string
		status int
		body   string
		lines  []string
	}{
		"error line":           {voiceStreamPath, 200, "", []string{tr, `{"type": "error", "status": 502, "detail": "LLM error"}`}},
		"error after done":     {voiceStreamPath, 200, "", []string{tr, done, `{"type": "error", "status": 500}`}},
		"no done":              {voiceStreamPath, 200, "", []string{tr, `{"type": "chunk", "index": 0}`}},
		"no transcript":        {voiceStreamPath, 200, "", []string{done}},
		"chunk before text":    {voiceStreamPath, 200, "", []string{`{"type": "chunk"}`, tr, done}},
		"two transcripts":      {voiceStreamPath, 200, "", []string{tr, tr, done}},
		"unknown type":         {voiceStreamPath, 200, "", []string{tr, `{"type": "note"}`, done}},
		"no type":              {voiceStreamPath, 200, "", []string{tr, `{"text": "x"}`, done}},
		"duplicate key":        {voiceStreamPath, 200, "", []string{tr, `{"type": "done", "reply": "a", "reply": "b"}`}},
		"blank reply":          {voiceStreamPath, 200, "", []string{tr, `{"type": "done", "reply": " "}`}},
		"blank transcript":     {voiceStreamPath, 200, "", []string{`{"type": "transcript", "text": "  "}`, done}},
		"chunk after done":     {voiceStreamPath, 200, "", []string{tr, done, `{"type": "chunk", "index": 1}`}},
		"buffered dup key":     {voicePath, 200, `{"transcript":"a","transcript":"b","reply":"svar"}`, nil},
		"reply not a string":   {voiceStreamPath, 200, "", []string{tr, `{"type": "done", "reply": 3}`}},
		"stream 502":           {voiceStreamPath, 502, "", []string{tr, done}},
		"buffered 503":         {voicePath, 503, voiceBuffered("hej", "svar"), nil},
		"buffered no reply":    {voicePath, 200, `{"transcript":"hej"}`, nil},
		"buffered not json":    {voicePath, 200, `hej`, nil},
		"buffered trailing":    {voicePath, 200, voiceBuffered("hej", "svar") + ` {}`, nil},
		"buffered blank reply": {voicePath, 200, voiceBuffered("hej", ""), nil},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(voiceWorker(c.status, c.body, c.lines))
			r.call("POST", c.path, convWinToken, voiceBody(), turnHeaders(convTestID, turnUserID))
			if h := r.history(); len(h) != 0 {
				t.Fatalf("history = %v, want nothing", h)
			}
		})
	}
}

func TestRecordedVoiceTurnFailsClosedBeforeTheWorker(t *testing.T) {
	cases := map[string]struct {
		body string
		hdr  map[string]string
	}{
		"no audio":          {body: `{"language":"da"}`},
		"audio not string":  {body: `{"audio_base64":3}`},
		"empty audio":       {body: `{"audio_base64":""}`},
		"duplicate audio":   {body: `{"audio_base64":"a","audio_base64":"b"}`},
		"case-folded audio": {body: `{"Audio_Base64":"a"}`},
		"trailing":          {body: `{"audio_base64":"a"} x`},
		"unknown convo":     {body: voiceBody(), hdr: turnHeaders("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", turnUserID)},
		"bad header":        {body: voiceBody(), hdr: turnHeaders("nope", turnUserID)},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(voiceWorker(200, voiceBuffered("q", "a"), voiceLines("q", "a")))
			hdr := c.hdr
			if hdr == nil {
				hdr = turnHeaders(convTestID, turnUserID)
			}
			rec := r.call("POST", voicePath, convWinToken, c.body, hdr)
			if rec.Code < 400 || r.workerHits.Load() != 0 {
				t.Fatalf("status = %d hits=%d", rec.Code, r.workerHits.Load())
			}
		})
	}
	r := newTurnRig(t)
	r.create()
	r.setWorker(voiceWorker(200, voiceBuffered("q", "a"), voiceLines("q", "a")))
	if _, _, _, err := r.devices.SetConversationsGrant(convWinID, false); err != nil {
		t.Fatal(err)
	}
	rec := r.call("POST", voiceStreamPath, convWinToken, voiceBody(), turnHeaders(convTestID, turnUserID))
	if rec.Code != http.StatusForbidden || r.workerHits.Load() != 0 {
		t.Fatalf("ungranted = %d", rec.Code)
	}
}

func TestVoiceRetryOfAnAnsweredTurnIsRefusedWithoutAWorkerCall(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(voiceWorker(200, voiceBuffered("q", "a"), voiceLines("q", "a")))
	r.call("POST", voicePath, convWinToken, voiceBody(), turnHeaders(convTestID, turnUserID))
	rec := r.call("POST", voiceStreamPath, convWinToken, voiceBody(), turnHeaders(convTestID, turnUserID))
	if rec.Code != http.StatusConflict || !strings.Contains(rec.Body.String(), conversationTurnTurnAlreadyRec) || r.workerHits.Load() != 1 {
		t.Fatalf("retry = %d hits=%d", rec.Code, r.workerHits.Load())
	}
}

// A user message recorded by an earlier attempt that got no reply: a retry
// that hears the same words records the reply; one that hears other words
// records nothing.
func TestVoiceRetryAfterALostReply(t *testing.T) {
	for _, heard := range []string{"q", "noget andet"} {
		t.Run(heard, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.mu.Lock()
			r.reply = func(w http.ResponseWriter) { w.WriteHeader(http.StatusBadGateway) }
			r.mu.Unlock()
			// The user message comes from a chat turn whose model call failed.
			r.turn(convWinToken, convTestID, turnUserID, chatBody("q"))
			if h := r.history(); len(h) != 1 {
				t.Fatalf("setup history = %v", h)
			}
			r.setWorker(voiceWorker(200, voiceBuffered(heard, "svar"), nil))
			r.call("POST", voicePath, convWinToken, voiceBody(), turnHeaders(convTestID, turnUserID))
			h := r.history()
			if heard == "q" && (len(h) != 2 || h[1]["content"] != "svar") {
				t.Fatalf("same words: history = %v", h)
			}
			if heard != "q" && len(h) != 1 {
				t.Fatalf("other words: history = %v", h)
			}
		})
	}
}

func TestOverlappingVoiceAttemptIsRefused(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	claim := conversationTurnClaimKey(r.conv, convTestID, turnUserID)
	if !conversationTurnsInFlight.claim(claim) {
		t.Fatal("claim")
	}
	defer conversationTurnsInFlight.release(claim)
	r.setWorker(voiceWorker(200, voiceBuffered("q", "a"), nil))
	rec := r.call("POST", voicePath, convWinToken, voiceBody(), turnHeaders(convTestID, turnUserID))
	if rec.Code != http.StatusConflict || r.workerHits.Load() != 0 {
		t.Fatalf("overlap = %d", rec.Code)
	}
}
