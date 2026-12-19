package httpapi

import (
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
)

// U1-S2b: a document-chat turn (/api/v1/rag/chat) is recorded on the rig like
// a chat turn: the question before the worker is reached, the answer only when
// the worker's stream ended complete.

const ragPath = "/api/v1/rag/chat"

func (r *turnRig) ragTurn(token, convID, clientID, body string) *httptest.ResponseRecorder {
	return r.call("POST", ragPath, token, body, map[string]string{
		conversationTurnIDHeader: convID, conversationTurnMessageHeader: clientID,
	})
}

func ragBody(q string) string {
	return `{"query":` + strconv.Quote(q) + `,"top_k":4}`
}

// ragStream answers as the worker's /rag/chat does: phase, sources, phase,
// then Ollama's own chat frames.
func ragStream(parts ...string) func(w http.ResponseWriter, req *http.Request) {
	return func(w http.ResponseWriter, req *http.Request) {
		if req.URL.Path != "/rag/chat" {
			http.NotFound(w, req)
			return
		}
		w.Header().Set("Content-Type", "application/x-ndjson")
		_, _ = w.Write([]byte(`{"phase": "searching"}` + "\n"))
		_, _ = w.Write([]byte(`{"sources": [{"source": "ferie.txt", "score": 0.8, "chunks": 2}]}` + "\n"))
		_, _ = w.Write([]byte(`{"phase": "generating"}` + "\n"))
		for _, p := range parts {
			_, _ = w.Write([]byte(`{"model":"qwen","message":{"role":"assistant","content":` + strconv.Quote(p) + `},"done":false}` + "\n"))
		}
		_, _ = w.Write([]byte(`{"model":"qwen","message":{"role":"assistant","content":""},"done":true,"done_reason":"stop"}` + "\n"))
	}
}

func rawWorker(lines ...string) func(w http.ResponseWriter, req *http.Request) {
	return func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/x-ndjson")
		for _, l := range lines {
			_, _ = w.Write([]byte(l + "\n"))
		}
	}
}

func (r *turnRig) setWorker(f func(w http.ResponseWriter, req *http.Request)) {
	r.mu.Lock()
	r.worker = f
	r.mu.Unlock()
}

func TestRecordedRagTurnStoresQuestionAndAnswerAndForwardsTheBodyUnchanged(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(ragStream("Ifølge noterne", " er det Bornholm."))
	body := ragBody("Hvor skal vi hen?")
	rec := r.ragTurn(convWinToken, convTestID, turnUserID, body)
	if rec.Code != http.StatusOK {
		t.Fatalf("rag turn = %d %s", rec.Code, rec.Body.String())
	}
	// The client gets the worker's stream byte for byte, phase lines included.
	if !strings.Contains(rec.Body.String(), `{"phase": "searching"}`) || !strings.Contains(rec.Body.String(), `"sources"`) {
		t.Fatalf("stream was changed: %s", rec.Body.String())
	}
	if got := rec.Header().Get(conversationTurnUserSeqHeader); got != "1" {
		t.Fatalf("user seq header = %q", got)
	}
	r.mu.Lock()
	sent := append([]string(nil), r.workerBody...)
	r.mu.Unlock()
	if len(sent) != 1 || sent[0] != "/rag/chat "+body {
		t.Fatalf("worker got %q, want the client's body unchanged", sent)
	}
	h := r.history()
	if len(h) != 2 || h[0]["role"] != "user" || h[0]["content"] != "Hvor skal vi hen?" ||
		h[1]["role"] != "assistant" || h[1]["content"] != "Ifølge noterne er det Bornholm." {
		t.Fatalf("history = %v", h)
	}
	if h[1]["client_message_id"] != conversationReplyClientID(turnUserID) {
		t.Fatalf("reply id = %v", h[1]["client_message_id"])
	}
	if r.modelCalls.Load() != 0 {
		t.Fatal("a document turn must not reach the chat model path")
	}
}

func TestRagWithoutRecordingHeadersIsTheUnchangedForward(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(ragStream("svar"))
	rec := r.call("POST", ragPath, convWinToken, ragBody("q"), nil)
	if rec.Code != http.StatusOK || rec.Header().Get(conversationTurnUserSeqHeader) != "" {
		t.Fatalf("plain rag = %d %v", rec.Code, rec.Header())
	}
	if h := r.history(); len(h) != 0 {
		t.Fatalf("an unrecorded turn wrote history: %v", h)
	}
}

// The worker's "nothing relevant" answer is one Ollama-shaped frame without a
// role. It is a complete answer and is recorded.
func TestRagNoMatchAnswerIsRecorded(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(rawWorker(
		`{"phase": "searching"}`,
		`{"sources": []}`,
		`{"message": {"content": "Jeg kan ikke finde noget relevant."}, "done": true}`,
	))
	if rec := r.ragTurn(convWinToken, convTestID, turnUserID, ragBody("q")); rec.Code != http.StatusOK {
		t.Fatalf("rag = %d", rec.Code)
	}
	h := r.history()
	if len(h) != 2 || h[1]["content"] != "Jeg kan ikke finde noget relevant." {
		t.Fatalf("history = %v", h)
	}
}

// Anything that is not a complete answer leaves the question unanswered: an
// error line, a cut-off stream, an unknown line, a frame after the end, a
// non-2xx status, an empty answer.
func TestRagIncompleteAnswersAreNotRecorded(t *testing.T) {
	cases := map[string]func(w http.ResponseWriter, req *http.Request){
		"error line": rawWorker(`{"phase": "searching"}`, `{"error": "embedding failed"}`),
		"error after content": rawWorker(`{"phase": "generating"}`,
			`{"message":{"role":"assistant","content":"halv"},"done":false}`, `{"error": "ollama died"}`),
		"cut off": rawWorker(`{"phase": "generating"}`, `{"message":{"role":"assistant","content":"halv"},"done":false}`),
		"unknown line": rawWorker(`{"phase": "generating"}`, `{"note": "x"}`,
			`{"message":{"role":"assistant","content":"svar"},"done":true}`),
		"phase with extra key": rawWorker(`{"phase": "generating", "message": {"role":"assistant","content":"x"}}`,
			`{"message":{"role":"assistant","content":"svar"},"done":true}`),
		"duplicate phase key": rawWorker(`{"phase": "a", "phase": "b"}`,
			`{"message":{"role":"assistant","content":"svar"},"done":true}`),
		"sources not an array": rawWorker(`{"sources": "x"}`,
			`{"message":{"role":"assistant","content":"svar"},"done":true}`),
		"frame after done": rawWorker(`{"message":{"role":"assistant","content":"svar"},"done":true}`, `{"phase": "generating"}`),
		"other role":       rawWorker(`{"message":{"role":"user","content":"svar"},"done":true}`),
		"empty answer":     rawWorker(`{"phase": "generating"}`, `{"message":{"role":"assistant","content":"  "},"done":true}`),
		"status 502": func(w http.ResponseWriter, _ *http.Request) {
			w.WriteHeader(http.StatusBadGateway)
			_, _ = w.Write([]byte(`{"message":{"role":"assistant","content":"svar"},"done":true}` + "\n"))
		},
	}
	for name, worker := range cases {
		t.Run(name, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(worker)
			r.ragTurn(convWinToken, convTestID, turnUserID, ragBody("q"))
			h := r.history()
			if len(h) != 1 || h[0]["role"] != "user" {
				t.Fatalf("history = %v, want the question alone", h)
			}
		})
	}
}

// Fail closed before the worker: a bad body, a missing grant, a bad header.
func TestRecordedRagTurnFailsClosedBeforeTheWorker(t *testing.T) {
	cases := map[string]struct {
		body string
		hdr  map[string]string
	}{
		"no query":           {body: `{"top_k":4}`},
		"query not a string": {body: `{"query":3}`},
		"blank query":        {body: `{"query":"  "}`},
		"duplicate query":    {body: `{"query":"a","query":"b"}`},
		"case-folded query":  {body: `{"Query":"a"}`},
		"trailing data":      {body: `{"query":"a"} {}`},
		"not an object":      {body: `["query"]`},
		"bad conv id":        {body: ragBody("q"), hdr: map[string]string{conversationTurnIDHeader: "nope", conversationTurnMessageHeader: turnUserID}},
		"one header only":    {body: ragBody("q"), hdr: map[string]string{conversationTurnMessageHeader: turnUserID}},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(ragStream("svar"))
			hdr := c.hdr
			if hdr == nil {
				hdr = map[string]string{conversationTurnIDHeader: convTestID, conversationTurnMessageHeader: turnUserID}
			}
			rec := r.call("POST", ragPath, convWinToken, c.body, hdr)
			if rec.Code < 400 {
				t.Fatalf("status = %d, want a refusal", rec.Code)
			}
			if r.workerHits.Load() != 0 {
				t.Fatal("the worker was reached")
			}
			if h := r.history(); len(h) != 0 {
				t.Fatalf("history = %v", h)
			}
		})
	}
}

func TestRecordedRagTurnWithoutTheGrantIsRefusedBeforeTheWorker(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(ragStream("svar"))
	if _, _, _, err := r.devices.SetConversationsGrant(convPhoneID, false); err != nil {
		t.Fatal(err)
	}
	rec := r.ragTurn(convPhoneToken, convTestID, turnUserID, ragBody("q"))
	if rec.Code != http.StatusForbidden || !strings.Contains(rec.Body.String(), "conversations_grant_required") {
		t.Fatalf("status = %d %s", rec.Code, rec.Body.String())
	}
	if r.workerHits.Load() != 0 {
		t.Fatal("the worker was reached")
	}
}

func TestRagRetryOfACompletedTurnIsRefusedWithoutAWorkerCall(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(ragStream("svar"))
	if rec := r.ragTurn(convWinToken, convTestID, turnUserID, ragBody("q")); rec.Code != http.StatusOK {
		t.Fatalf("first = %d", rec.Code)
	}
	rec := r.ragTurn(convWinToken, convTestID, turnUserID, ragBody("q"))
	if rec.Code != http.StatusConflict || !strings.Contains(rec.Body.String(), conversationTurnTurnAlreadyRec) {
		t.Fatalf("retry = %d %s", rec.Code, rec.Body.String())
	}
	if r.workerHits.Load() != 1 {
		t.Fatalf("worker calls = %d", r.workerHits.Load())
	}
	// Same client id, different question: an idempotency conflict, no call.
	if rec := r.ragTurn(convWinToken, convTestID, turnUserID, ragBody("andet")); rec.Code != http.StatusConflict {
		t.Fatalf("changed retry = %d", rec.Code)
	}
	if r.workerHits.Load() != 1 {
		t.Fatal("a changed retry reached the worker")
	}
}

// A chat turn and a document turn share one id space: the same client id may
// not be replayed across the two routes with another question.
func TestAChatTurnIDCannotBeReusedForADocumentTurn(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	if rec := r.turn(convWinToken, convTestID, turnUserID, chatBody("Hvor skal vi hen?")); rec.Code != http.StatusOK {
		t.Fatalf("chat = %d", rec.Code)
	}
	r.setWorker(ragStream("svar"))
	if rec := r.ragTurn(convWinToken, convTestID, turnUserID, ragBody("Hvor skal vi hen?")); rec.Code != http.StatusConflict {
		t.Fatalf("rag with a used id = %d", rec.Code)
	}
	if r.workerHits.Load() != 0 {
		t.Fatal("the worker was reached")
	}
}

// The document stream's allowances stay on that route: on /api/v1/chat a
// phase or sources line, or a frame without a role, is not a complete reply.
func TestChatTurnDoesNotTakeTheDocumentStreamsAllowances(t *testing.T) {
	cases := map[string][]string{
		"phase line":   {`{"phase": "generating"}`, `{"message":{"role":"assistant","content":"svar"},"done":true}`},
		"sources line": {`{"sources": []}`, `{"message":{"role":"assistant","content":"svar"},"done":true}`},
		"no role":      {`{"message":{"content":"svar"},"done":true}`},
	}
	for name, lines := range cases {
		t.Run(name, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.mu.Lock()
			r.reply = func(w http.ResponseWriter) {
				w.Header().Set("Content-Type", "application/x-ndjson")
				for _, l := range lines {
					_, _ = w.Write([]byte(l + "\n"))
				}
			}
			r.mu.Unlock()
			r.turn(convWinToken, convTestID, turnUserID, chatBody("q"))
			if h := r.history(); len(h) != 1 {
				t.Fatalf("history = %v, want the question alone", h)
			}
		})
	}
}
