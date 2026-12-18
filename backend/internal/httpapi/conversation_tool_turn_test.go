package httpapi

import (
	"encoding/json"
	"net/http"
	"strconv"
	"strings"
	"testing"
	"time"
)

// U1-S2b-2: tool turns are recorded on the rig; a turn parked on a card is
// finished by the confirmation that names it.

const (
	toolsPath       = "/api/v1/tools/chat"
	toolsStreamPath = "/api/v1/tools/chat/stream"
	toolsConfirm    = "/api/v1/tools/confirm"
	cardID          = "0b6c4d1e-7f3a-4c2b-9d8e-1a2b3c4d5e6f"
	cardID2         = "0b6c4d1e-7f3a-4c2b-9d8e-1a2b3c4d5e70"
	jobA            = "0123456789abcdef0123456789abcdef"
)

// The rig's start window (toolConfirmTTL) is over in these tests unless a test
// opens a new registry itself; each test starts with no cards held.
func init() { toolConfirmations = newToolConfirmRegistry(time.Now().Add(-time.Hour)) }

func toolBody(msg string) string {
	return `{"message":` + strconv.Quote(msg) + `,"history":[{"role":"user","content":"før"},{"role":"assistant","content":"svar før"}]}`
}

func confirmBody(id, decision string) string {
	return `{"confirmation_id":"` + id + `","decision":"` + decision + `"}`
}

func turnHeaders(convID, clientID string) map[string]string {
	return map[string]string{conversationTurnIDHeader: convID, conversationTurnMessageHeader: clientID}
}

func answered(answer string, media ...string) string {
	m := []map[string]string{}
	for _, j := range media {
		m = append(m, map[string]string{"job_id": j, "kind": "image", "state": "queued"})
	}
	b, _ := json.Marshal(map[string]any{"status": "answered", "answer": answer, "tools_used": []string{"time_now"},
		"media_jobs": m, "client_actions": []any{}})
	return string(b)
}

func parked(id string) string {
	return `{"status":"confirmation_required","confirmation_id":"` + id + `","tool":"note_append","risk":"write"}`
}

// toolWorker answers each worker path with a fixed body; JSON for the
// request/response routes, phase lines and one result line for the stream.
func toolWorker(paths map[string]string) func(w http.ResponseWriter, req *http.Request) {
	return func(w http.ResponseWriter, req *http.Request) {
		body, ok := paths[req.URL.Path]
		if !ok {
			http.NotFound(w, req)
			return
		}
		if req.URL.Path == "/tools/chat/stream" {
			w.Header().Set("Content-Type", "application/x-ndjson")
			_, _ = w.Write([]byte(`{"phase": "generating"}` + "\n" + `{"phase": "tool_run"}` + "\n" + `{"phase": "generating"}` + "\n"))
			_, _ = w.Write([]byte(`{"result": ` + body + "}\n"))
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(body))
	}
}

func TestRecordedToolTurnStoresMessageAndAnswerOnBothRoutes(t *testing.T) {
	for _, path := range []string{toolsPath, toolsStreamPath} {
		t.Run(path, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(toolWorker(map[string]string{
				"/tools/chat": answered("Klokken er 14.", jobA), "/tools/chat/stream": answered("Klokken er 14.", jobA),
			}))
			body := toolBody("Hvad er klokken?")
			rec := r.call("POST", path, convWinToken, body, turnHeaders(convTestID, turnUserID))
			if rec.Code != http.StatusOK || rec.Header().Get(conversationTurnUserSeqHeader) != "1" {
				t.Fatalf("turn = %d %v %s", rec.Code, rec.Header(), rec.Body.String())
			}
			r.mu.Lock()
			sent := append([]string(nil), r.workerBody...)
			r.mu.Unlock()
			wantPath := strings.TrimPrefix(path, "/api/v1")
			if len(sent) != 1 || sent[0] != wantPath+" "+body {
				t.Fatalf("worker got %q, want the body unchanged", sent)
			}
			h := r.history()
			if len(h) != 2 || h[0]["content"] != "Hvad er klokken?" || h[1]["content"] != "Klokken er 14." ||
				h[1]["client_message_id"] != conversationReplyClientID(turnUserID) {
				t.Fatalf("history = %v", h)
			}
			jobs, _ := h[1]["media_jobs"].([]any)
			if len(jobs) != 1 || jobs[0].(map[string]any)["job_id"] != jobA || jobs[0].(map[string]any)["kind"] != "image" {
				t.Fatalf("media = %v", h[1]["media_jobs"])
			}
		})
	}
}

func TestToolTurnWithoutHeadersIsUnchanged(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/chat": answered("svar"), "/tools/confirm/chat": answered("ok")}))
	if rec := r.call("POST", toolsPath, convWinToken, toolBody("q"), nil); rec.Code != http.StatusOK {
		t.Fatalf("plain = %d", rec.Code)
	}
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), nil); rec.Code != http.StatusOK {
		t.Fatalf("plain confirm = %d", rec.Code)
	}
	if h := r.history(); len(h) != 0 {
		t.Fatalf("history = %v", h)
	}
}

// A media-only answer (the worker's fixed "on its way" text is still text, but
// a turn can end with references alone) is recorded with its references.
func TestToolTurnMediaWithoutTextIsRecorded(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/chat": answered("", jobA)}))
	r.call("POST", toolsPath, convWinToken, toolBody("tegn"), turnHeaders(convTestID, turnUserID))
	h := r.history()
	if len(h) != 2 || h[1]["content"] != "" {
		t.Fatalf("history = %v", h)
	}
}

// The card: the turn is parked, nothing is recorded; the confirmation that
// names the turn records the answer, once.
func TestParkedToolTurnIsFinishedByItsConfirmation(t *testing.T) {
	for _, decision := range []string{"approve", "deny"} {
		t.Run(decision, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			final := `{"status":"executed","answer":"Noten er skrevet.","executed_write":"note_append"}`
			if decision == "deny" {
				final = `{"status":"denied","answer":"Handlingen blev afvist.","tool":"note_append","client_actions":[]}`
			}
			r.setWorker(toolWorker(map[string]string{"/tools/chat/stream": parked(cardID), "/tools/confirm/chat": final}))
			r.call("POST", toolsStreamPath, convWinToken, toolBody("skriv en note"), turnHeaders(convTestID, turnUserID))
			if h := r.history(); len(h) != 1 {
				t.Fatalf("parked history = %v", h)
			}
			rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, decision), turnHeaders(convTestID, turnUserID))
			if rec.Code != http.StatusOK {
				t.Fatalf("confirm = %d %s", rec.Code, rec.Body.String())
			}
			h := r.history()
			want := "Noten er skrevet."
			if decision == "deny" {
				want = "Handlingen blev afvist."
			}
			if len(h) != 2 || h[1]["content"] != want || h[1]["client_message_id"] != conversationReplyClientID(turnUserID) {
				t.Fatalf("history = %v", h)
			}
			// The card is used: a second confirmation is refused before the worker.
			hits := r.workerHits.Load()
			rec = r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, decision), turnHeaders(convTestID, turnUserID))
			if rec.Code != http.StatusConflict || !strings.Contains(rec.Body.String(), toolConfirmNotBound) || r.workerHits.Load() != hits {
				t.Fatalf("second confirm = %d %s", rec.Code, rec.Body.String())
			}
		})
	}
}

// An approved write may propose another write: the new card is bound to the
// same turn and finishes it.
func TestAChainedCardStaysBoundToTheTurn(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID), "/tools/confirm/chat": parked(cardID2)}))
	r.call("POST", toolsPath, convWinToken, toolBody("to noter"), turnHeaders(convTestID, turnUserID))
	r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID))
	if h := r.history(); len(h) != 1 {
		t.Fatalf("history after first card = %v", h)
	}
	r.setWorker(toolWorker(map[string]string{"/tools/confirm/chat": `{"status":"executed","answer":"Begge noter er skrevet."}`}))
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID2, "approve"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusOK {
		t.Fatalf("second card = %d %s", rec.Code, rec.Body.String())
	}
	if h := r.history(); len(h) != 2 || h[1]["content"] != "Begge noter er skrevet." {
		t.Fatalf("history = %v", h)
	}
}

// Fail closed before the worker: the card must be this turn's, from this
// device, in this conversation and store, and not expired.
func TestAConfirmationThatDoesNotNameItsTurnIsRefusedBeforeTheWorker(t *testing.T) {
	cases := map[string]struct {
		token, conv, client, body string
	}{
		"unknown card":      {convWinToken, convTestID, turnUserID, confirmBody(cardID2, "approve")},
		"other device":      {convPhoneToken, convTestID, turnUserID, confirmBody(cardID, "approve")},
		"other user msg":    {convWinToken, convTestID, turnUserID2, confirmBody(cardID, "approve")},
		"other convo":       {convWinToken, "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", turnUserID, confirmBody(cardID, "approve")},
		"bad card id":       {convWinToken, convTestID, turnUserID, confirmBody("not-a-uuid", "approve")},
		"duplicate card id": {convWinToken, convTestID, turnUserID, `{"confirmation_id":"` + cardID + `","confirmation_id":"` + cardID2 + `","decision":"approve"}`},
		"case-folded key":   {convWinToken, convTestID, turnUserID, `{"Confirmation_ID":"` + cardID + `","decision":"approve"}`},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID), "/tools/confirm/chat": answered("ok")}))
			r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
			hits := r.workerHits.Load()
			rec := r.call("POST", toolsConfirm, c.token, c.body, turnHeaders(c.conv, c.client))
			if rec.Code < 400 {
				t.Fatalf("status = %d, want a refusal", rec.Code)
			}
			if r.workerHits.Load() != hits {
				t.Fatal("the worker was reached")
			}
			if h := r.history(); len(h) != 1 {
				t.Fatalf("history = %v", h)
			}
			// The right confirmation still works afterwards: a refusal does not use the card.
			if name != "unknown card" && name != "bad card id" {
				if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusOK {
					t.Fatalf("right confirm after a refusal = %d %s", rec.Code, rec.Body.String())
				}
			}
		})
	}
}

func TestAnExpiredBindingIsRefused(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID), "/tools/confirm/chat": answered("ok")}))
	r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
	toolConfirmations.mu.Lock()
	toolConfirmations.held[cardID].expires = time.Now().Add(-time.Second)
	toolConfirmations.mu.Unlock()
	hits := r.workerHits.Load()
	rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID))
	if rec.Code != http.StatusConflict || r.workerHits.Load() != hits {
		t.Fatalf("expired = %d hits=%d", rec.Code, r.workerHits.Load()-hits)
	}
}

func TestAConfirmationWithoutTheGrantIsRefused(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID), "/tools/confirm/chat": answered("ok")}))
	r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
	if _, _, _, err := r.devices.SetConversationsGrant(convWinID, false); err != nil {
		t.Fatal(err)
	}
	hits := r.workerHits.Load()
	rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID))
	if rec.Code != http.StatusForbidden || r.workerHits.Load() != hits {
		t.Fatalf("ungranted confirm = %d", rec.Code)
	}
}

// Not a complete answer: nothing is recorded and no card is bound.
func TestIncompleteToolAnswersAreNotRecorded(t *testing.T) {
	stream := func(lines ...string) func(w http.ResponseWriter, req *http.Request) {
		return func(w http.ResponseWriter, _ *http.Request) {
			w.Header().Set("Content-Type", "application/x-ndjson")
			for _, l := range lines {
				_, _ = w.Write([]byte(l + "\n"))
			}
		}
	}
	plain := func(status int, body string) func(w http.ResponseWriter, req *http.Request) {
		return func(w http.ResponseWriter, _ *http.Request) {
			w.WriteHeader(status)
			_, _ = w.Write([]byte(body))
		}
	}
	cases := map[string]struct {
		path   string
		worker func(w http.ResponseWriter, req *http.Request)
	}{
		"error line":          {toolsStreamPath, stream(`{"phase": "generating"}`, `{"error": "ollama", "status": 502}`)},
		"no result":           {toolsStreamPath, stream(`{"phase": "generating"}`)},
		"line after result":   {toolsStreamPath, stream(`{"result": `+answered("svar")+`}`, `{"phase": "generating"}`)},
		"phase extra key":     {toolsStreamPath, stream(`{"phase": "x", "error": "boom"}`, `{"result": `+answered("svar")+`}`)},
		"error alone":         {toolsStreamPath, stream(`{"error": "boom"}`, `{"result": `+answered("svar")+`}`)},
		"phase not a string":  {toolsStreamPath, stream(`{"phase": 1}`, `{"result": `+answered("svar")+`}`)},
		"two results":         {toolsStreamPath, stream(`{"result": `+answered("a")+`}`, `{"result": `+answered("b")+`}`)},
		"unknown status":      {toolsPath, plain(200, `{"status":"queued","answer":"svar"}`)},
		"no status":           {toolsPath, plain(200, `{"answer":"svar"}`)},
		"blank answer":        {toolsPath, plain(200, `{"status":"answered","answer":"  "}`)},
		"502":                 {toolsPath, plain(502, answered("svar"))},
		"not JSON":            {toolsPath, plain(200, `svar`)},
		"trailing data":       {toolsPath, plain(200, answered("svar")+` {}`)},
		"duplicate status":    {toolsPath, plain(200, `{"status":"denied","status":"answered","answer":"svar"}`)},
		"bad card id":         {toolsPath, plain(200, `{"status":"confirmation_required","confirmation_id":"x"}`)},
		"media without kind":  {toolsPath, plain(200, `{"status":"answered","answer":"svar","media_jobs":[{"job_id":"`+jobA+`"}]}`)},
		"media not an array":  {toolsPath, plain(200, `{"status":"answered","answer":"svar","media_jobs":{}}`)},
		"answer not a string": {toolsPath, plain(200, `{"status":"answered","answer":3}`)},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(c.worker)
			r.call("POST", c.path, convWinToken, toolBody("q"), turnHeaders(convTestID, turnUserID))
			if h := r.history(); len(h) != 1 {
				t.Fatalf("history = %v, want the message alone", h)
			}
			toolConfirmations.mu.Lock()
			_, bound := toolConfirmations.held["x"]
			toolConfirmations.mu.Unlock()
			if bound {
				t.Fatal("a bad card id was bound")
			}
		})
	}
}

func TestRecordedToolTurnFailsClosedBeforeTheWorker(t *testing.T) {
	cases := map[string]string{
		"no message":         `{"history":[]}`,
		"message not string": `{"message":3}`,
		"blank":              `{"message":" "}`,
		"duplicate":          `{"message":"a","message":"b"}`,
		"case-folded":        `{"Message":"a"}`,
		"trailing":           `{"message":"a"} x`,
	}
	for name, body := range cases {
		t.Run(name, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(toolWorker(map[string]string{"/tools/chat": answered("svar")}))
			rec := r.call("POST", toolsPath, convWinToken, body, turnHeaders(convTestID, turnUserID))
			if rec.Code != http.StatusBadRequest || r.workerHits.Load() != 0 {
				t.Fatalf("status = %d hits=%d", rec.Code, r.workerHits.Load())
			}
		})
	}
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/chat": answered("svar")}))
	if _, _, _, err := r.devices.SetConversationsGrant(convWinID, false); err != nil {
		t.Fatal(err)
	}
	if rec := r.call("POST", toolsPath, convWinToken, toolBody("q"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusForbidden || r.workerHits.Load() != 0 {
		t.Fatalf("ungranted = %d", rec.Code)
	}
}

// A card for a turn that was answered meanwhile (a retry of the turn ran and
// recorded a reply) is refused before the worker: the write is not executed
// for a turn the history already closed.
func TestAConfirmationForAnAnsweredTurnIsRefused(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID)}))
	r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
	r.setWorker(toolWorker(map[string]string{"/tools/chat": answered("svar"), "/tools/confirm/chat": answered("ok")}))
	r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
	hits := r.workerHits.Load()
	rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID))
	if rec.Code != http.StatusConflict || !strings.Contains(rec.Body.String(), conversationTurnTurnAlreadyRec) || r.workerHits.Load() != hits {
		t.Fatalf("confirm on an answered turn = %d %s", rec.Code, rec.Body.String())
	}
}

// In "bound" tool-actor mode the turn still carries its actor grant and the
// client's body unchanged.
func TestRecordedToolTurnKeepsTheActorGrantInBoundMode(t *testing.T) {
	t.Setenv(toolActorModeEnv, "bound")
	t.Setenv(toolActorSecretEnv, strings.Repeat("k", 48))
	r := newTurnRig(t)
	r.create()
	var grant string
	r.setWorker(func(w http.ResponseWriter, req *http.Request) {
		grant = req.Header.Get(toolActorGrantHeader)
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(answered("svar")))
	})
	rec := r.call("POST", toolsPath, convWinToken, toolBody("q"), turnHeaders(convTestID, turnUserID))
	if rec.Code != http.StatusOK || grant == "" {
		t.Fatalf("bound = %d grant=%q %s", rec.Code, grant, rec.Body.String())
	}
	if h := r.history(); len(h) != 2 {
		t.Fatalf("history = %v", h)
	}
}
