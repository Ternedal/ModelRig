package httpapi

import (
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"modelrig/internal/conversations"
)

// Regression tests for ChatGPT review 6405557594 on #2628 (P1.1, P2.2, P2.3,
// P2.4). P2.1 (voice both-or-none in one write) is in
// internal/conversations/append_pair_test.go.

// cutWorker answers on a real connection and then drops it without ending
// the chunked body: the proxy's read of the body fails after the given lines.
func cutWorker(contentType string, lines ...string) func(w http.ResponseWriter, req *http.Request) {
	return func(w http.ResponseWriter, _ *http.Request) {
		hj, ok := w.(http.Hijacker)
		if !ok {
			panic("no hijacker")
		}
		conn, buf, err := hj.Hijack()
		if err != nil {
			panic(err)
		}
		defer conn.Close()
		fmt.Fprintf(buf, "HTTP/1.1 200 OK\r\nContent-Type: %s\r\nTransfer-Encoding: chunked\r\n\r\n", contentType)
		for _, l := range lines {
			l += "\n"
			fmt.Fprintf(buf, "%x\r\n%s\r\n", len(l), l)
		}
		_ = buf.Flush() // and no terminating chunk: the body is cut
	}
}

// ---- P1.1: a recorded turn's card cannot be confirmed without the headers ----

func TestARecordedTurnsCardIsRefusedWithoutTheHeaders(t *testing.T) {
	for _, path := range []string{toolsPath, toolsStreamPath} {
		t.Run(path, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID), "/tools/chat/stream": parked(cardID),
				"/tools/confirm/chat": answered("ok")}))
			r.call("POST", path, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
			hits := r.workerHits.Load()
			for _, token := range []string{convWinToken, convPhoneToken} {
				rec := r.call("POST", toolsConfirm, token, confirmBody(cardID, "approve"), nil)
				if rec.Code != http.StatusConflict || !strings.Contains(rec.Body.String(), toolConfirmBoundToTurn) || r.workerHits.Load() != hits {
					t.Fatalf("unheadered confirm = %d %s (worker hits %d)", rec.Code, rec.Body.String(), r.workerHits.Load()-hits)
				}
			}
			// The turn's own confirmation still works.
			if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusOK {
				t.Fatalf("headered = %d %s", rec.Code, rec.Body.String())
			}
			// Used: refused both ways now.
			hits = r.workerHits.Load()
			if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), nil); rec.Code != http.StatusConflict || r.workerHits.Load() != hits {
				t.Fatalf("used card unheadered = %d", rec.Code)
			}
		})
	}
}

// The original device with its grant revoked cannot confirm without headers either.
func TestARevokedGrantCannotConfirmARecordedCardWithoutHeaders(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID), "/tools/confirm/chat": answered("ok")}))
	r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
	if _, _, _, err := r.devices.SetConversationsGrant(convWinID, false); err != nil {
		t.Fatal(err)
	}
	hits := r.workerHits.Load()
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), nil); rec.Code != http.StatusConflict || r.workerHits.Load() != hits {
		t.Fatalf("revoked unheadered = %d", rec.Code)
	}
}

// A card from a turn that never became complete (cut after the card) is held
// as retired: refused with and without headers.
func TestACardFromAnIncompleteTurnIsRefusedEverywhere(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(cutWorker("application/x-ndjson", `{"phase": "generating"}`, `{"result": `+parked(cardID)+`}`))
	r.call("POST", toolsStreamPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
	r.setWorker(toolWorker(map[string]string{"/tools/confirm/chat": answered("ok")}))
	hits := r.workerHits.Load()
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), nil); rec.Code != http.StatusConflict {
		t.Fatalf("unheadered = %d", rec.Code)
	}
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusConflict {
		t.Fatalf("headered = %d", rec.Code)
	}
	if r.workerHits.Load() != hits {
		t.Fatal("the worker was reached")
	}
	if h := r.history(); len(h) != 1 {
		t.Fatalf("history = %v", h)
	}
}

// The card is held before its bytes reach the client: a confirmation sent
// while the worker is still streaming the turn is refused.
func TestACardIsHeldBeforeTheTurnEnds(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	release := make(chan struct{})
	sent := make(chan struct{})
	r.setWorker(func(w http.ResponseWriter, req *http.Request) {
		if req.URL.Path != "/tools/chat/stream" {
			_, _ = w.Write([]byte(answered("ok")))
			return
		}
		w.Header().Set("Content-Type", "application/x-ndjson")
		_, _ = w.Write([]byte(`{"result": ` + parked(cardID) + "}\n"))
		w.(http.Flusher).Flush()
		close(sent)
		<-release
	})
	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		defer wg.Done()
		r.call("POST", toolsStreamPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
	}()
	<-sent
	deadline := time.Now().Add(5 * time.Second)
	for {
		toolConfirmations.mu.Lock()
		_, held := toolConfirmations.held[cardID]
		toolConfirmations.mu.Unlock()
		if held || time.Now().After(deadline) {
			break
		}
		time.Sleep(5 * time.Millisecond)
	}
	hits := r.workerHits.Load()
	rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), nil)
	close(release)
	wg.Wait()
	if rec.Code != http.StatusConflict || r.workerHits.Load() != hits {
		t.Fatalf("confirm during the turn = %d %s", rec.Code, rec.Body.String())
	}
}

// The cards are held on disk, written before a card reaches the client: after
// a restart a recorded turn's card is still refused without the headers and
// still confirmable with them. No file: no earlier cards, so a legacy card is
// the existing forward at once (the activation probe's case). A file that
// cannot be read: unknown cards are refused for toolConfirmTTL. A full
// registry: unknown cards are refused for toolConfirmTTL.
func TestHeldCardsSurviveARestart(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID), "/tools/confirm/chat": answered("ok")}))
	r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
	file := toolCardsFile(filepath.Join(r.dir, "conversations"))
	if _, err := os.Stat(file); err != nil {
		t.Fatalf("no card file: %v", err)
	}
	// The process restarts: a new store, a new registry.
	r.restart()
	toolConfirmations = newToolConfirmRegistry(time.Now().Add(-time.Hour))
	hits := r.workerHits.Load()
	if rec := r.call("POST", toolsConfirm, convPhoneToken, confirmBody(cardID, "approve"), nil); rec.Code != http.StatusConflict || r.workerHits.Load() != hits {
		t.Fatalf("after restart, unheadered = %d", rec.Code)
	}
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusOK {
		t.Fatalf("after restart, headered = %d %s", rec.Code, rec.Body.String())
	}
	if h := r.history(); len(h) != 2 {
		t.Fatalf("history = %v", h)
	}
}

func TestNoCardFileMeansLegacyCardsAreForwardedAtOnce(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/confirm/chat": answered("ok")}))
	toolConfirmations = newToolConfirmRegistry(time.Now()) // just started
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), nil); rec.Code != http.StatusOK || r.workerHits.Load() != 1 {
		t.Fatalf("legacy card = %d %s", rec.Code, rec.Body.String())
	}
}

func TestAnUnreadableCardFileFencesUnknownCardsAcrossRestarts(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/confirm/chat": answered("ok")}))
	file := toolCardsFile(filepath.Join(r.dir, "conversations"))
	if err := os.WriteFile(file, []byte("{not json"), 0o600); err != nil {
		t.Fatal(err)
	}
	toolConfirmations = newToolConfirmRegistry(time.Time{})
	rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), nil)
	if rec.Code != http.StatusServiceUnavailable || !strings.Contains(rec.Body.String(), toolConfirmUnverifiable) || r.workerHits.Load() != 0 {
		t.Fatalf("unreadable file = %d %s", rec.Code, rec.Body.String())
	}
	// The fence was written over the bad file: a second restart keeps it.
	toolConfirmations = newToolConfirmRegistry(time.Time{})
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), nil); rec.Code != http.StatusServiceUnavailable || r.workerHits.Load() != 0 {
		t.Fatalf("after a second restart = %d", rec.Code)
	}
	// After the fence a legacy card is forwarded.
	toolConfirmations.mu.Lock()
	toolConfirmations.fenceUntil = time.Now().Add(-time.Second)
	toolConfirmations.mu.Unlock()
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), nil); rec.Code != http.StatusOK {
		t.Fatalf("after the fence = %d", rec.Code)
	}
}

// A full registry cannot hold a new card, so the card is never exposed; with
// nothing exposed there is nothing a restart could forget.
func TestAFullRegistryNeverExposesACard(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	reg := toolConfirmations
	now := time.Now()
	reg.load(toolCardsFile(filepath.Join(r.dir, "conversations")), r.conv, 10*time.Minute, now)
	for i := 0; i < toolConfirmMax; i++ {
		reg.held[fmt.Sprintf("00000000-0000-4000-8000-%012d", i)] = &toolCard{retired: true, expires: now.Add(time.Minute)}
	}
	for _, path := range []string{toolsPath, toolsStreamPath} {
		r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID), "/tools/chat/stream": parked(cardID)}))
		rec := r.call("POST", path, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
		if strings.Contains(rec.Body.String(), cardID) {
			t.Fatalf("%s: the card reached the client: %s", path, rec.Body.String())
		}
	}
	// A legacy card is not fenced by a full registry.
	r.setWorker(toolWorker(map[string]string{"/tools/confirm/chat": answered("ok")}))
	hits := r.workerHits.Load()
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID2, "approve"), nil); rec.Code != http.StatusOK || r.workerHits.Load() != hits+1 {
		t.Fatalf("legacy while full = %d", rec.Code)
	}
}

// P2.2 rev. 2: once a card of a turn was chosen, the turn is not run again
// while its chain is under way, also after a restart; the chain goes on.
func TestARetryCannotStartASecondBranchAfterACardWasChosen(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	cardA2 := "0b6c4d1e-7f3a-4c2b-9d8e-1a2b3c4d5e71"
	r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID), "/tools/confirm/chat": parked(cardA2)}))
	r.call("POST", toolsPath, convWinToken, toolBody("to noter"), turnHeaders(convTestID, turnUserID))
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusOK {
		t.Fatalf("A = %d", rec.Code)
	}
	for _, restart := range []bool{false, true} {
		if restart {
			r.restart()
			toolConfirmations = newToolConfirmRegistry(time.Time{})
		}
		r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID2), "/tools/chat/stream": parked(cardID2)}))
		hits := r.workerHits.Load()
		for _, path := range []string{toolsPath, toolsStreamPath} {
			rec := r.call("POST", path, convWinToken, toolBody("to noter"), turnHeaders(convTestID, turnUserID))
			if rec.Code != http.StatusConflict || !strings.Contains(rec.Body.String(), toolConfirmChainActive) {
				t.Fatalf("restart=%v %s retry = %d %s", restart, path, rec.Code, rec.Body.String())
			}
		}
		if r.workerHits.Load() != hits {
			t.Fatalf("restart=%v: the retry reached the worker", restart)
		}
	}
	r.setWorker(toolWorker(map[string]string{"/tools/confirm/chat": `{"status":"executed","answer":"Begge noter er skrevet."}`}))
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardA2, "approve"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusOK {
		t.Fatalf("A2 = %d %s", rec.Code, rec.Body.String())
	}
	if h := r.history(); len(h) != 2 || h[1]["content"] != "Begge noter er skrevet." {
		t.Fatalf("history = %v", h)
	}
}

// P2.4 rev. 2: malformed UTF-8 in a recorded request is refused before
// anything is written or sent; a voice chunk must have the worker's shape.
func TestMalformedUTF8AndBadChunksAreNotRecorded(t *testing.T) {
	bad := "\xff" // one byte that is not UTF-8
	for _, c := range []struct{ path, body string }{
		{"/api/v1/chat", `{"model":"m","messages":[{"role":"user","content":"a` + bad + `"}]}`},
		{ragPath, `{"query":"a` + bad + `"}`},
		{toolsPath, `{"message":"a` + bad + `"}`},
		{voicePath, `{"audio_base64":"UklG` + bad + `"}`},
	} {
		r := newTurnRig(t)
		r.create()
		r.setWorker(toolWorker(map[string]string{}))
		body := c.body
		rec := r.call("POST", c.path, convWinToken, body, turnHeaders(convTestID, turnUserID))
		if rec.Code != http.StatusBadRequest || r.workerHits.Load() != 0 || r.modelCalls.Load() != 0 {
			t.Fatalf("%s = %d hits=%d", c.path, rec.Code, r.workerHits.Load())
		}
		if h := r.history(); len(h) != 0 {
			t.Fatalf("%s history = %v", c.path, h)
		}
	}
	tr := `{"type": "transcript", "text": "q"}`
	done := `{"type": "done", "reply": "svar"}`
	for name, chunk := range map[string]string{
		"no fields":       `{"type": "chunk"}`,
		"null text":       `{"type": "chunk", "index": 0, "text": null, "audio_base64": ""}`,
		"string index":    `{"type": "chunk", "index": "0", "text": "a", "audio_base64": ""}`,
		"fraction index":  `{"type": "chunk", "index": 0.5, "text": "a", "audio_base64": ""}`,
		"no audio":        `{"type": "chunk", "index": 0, "text": "a"}`,
		"Text variant":    `{"type": "chunk", "index": 0, "text": "a", "Text": "b", "audio_base64": ""}`,
		"bad utf8 inside": "{\"type\": \"chunk\", \"index\": 0, \"text\": \"a" + string([]byte{0xff}) + "\", \"audio_base64\": \"\"}",
	} {
		t.Run(name, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(rawWorker(tr, chunk, done))
			r.call("POST", voiceStreamPath, convWinToken, voiceBody(), turnHeaders(convTestID, turnUserID))
			if h := r.history(); len(h) != 0 {
				t.Fatalf("recorded: %v", h)
			}
		})
	}
	// The real worker's chunk, as voiceLines sends it, is still recorded.
	r := newTurnRig(t)
	r.create()
	r.setWorker(voiceWorker(200, "", voiceLines("q", "svar")))
	r.call("POST", voiceStreamPath, convWinToken, voiceBody(), turnHeaders(convTestID, turnUserID))
	if h := r.history(); len(h) != 2 {
		t.Fatalf("a real chunk: history = %v", h)
	}
}

// A card that cannot be held durably never reaches the client.
func TestACardThatCannotBeHeldDoesNotReachTheClient(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	file := toolCardsFile(filepath.Join(r.dir, "conversations"))
	if err := os.MkdirAll(filepath.Join(file, "blocks-the-rename"), 0o700); err != nil {
		t.Fatal(err)
	}
	r.setWorker(toolWorker(map[string]string{"/tools/chat/stream": parked(cardID)}))
	rec := r.call("POST", toolsStreamPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
	if strings.Contains(rec.Body.String(), cardID) {
		t.Fatalf("the card reached the client: %s", rec.Body.String())
	}
	if h := r.history(); len(h) != 1 {
		t.Fatalf("history = %v", h)
	}
}

func TestAnUnheadedConfirmationWithAnAmbiguousBodyIsRefused(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/confirm/chat": answered("ok")}))
	for _, body := range []string{
		`{"confirmation_id":"` + cardID + `","confirmation_id":"` + cardID2 + `"}`,
		`{"Confirmation_Id":"` + cardID + `"}`,
		`{"confirmation_id":"` + cardID + `"} {}`,
	} {
		if rec := r.call("POST", toolsConfirm, convWinToken, body, nil); rec.Code != http.StatusBadRequest {
			t.Fatalf("%s = %d", body, rec.Code)
		}
	}
	if r.workerHits.Load() != 0 {
		t.Fatal("the worker was reached")
	}
}

// ---- P2.2: one chain of cards per turn ----

func TestOnlyOneChainOfCardsPerTurnReachesTheWorker(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	// The turn parks on card A; its retry parks on card B.
	r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID)}))
	r.call("POST", toolsPath, convWinToken, toolBody("to noter"), turnHeaders(convTestID, turnUserID))
	r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID2)}))
	r.call("POST", toolsPath, convWinToken, toolBody("to noter"), turnHeaders(convTestID, turnUserID))
	// A is approved and chains to A2.
	cardA2 := "0b6c4d1e-7f3a-4c2b-9d8e-1a2b3c4d5e71"
	r.setWorker(toolWorker(map[string]string{"/tools/confirm/chat": parked(cardA2)}))
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusOK {
		t.Fatalf("A = %d", rec.Code)
	}
	// B is refused before the worker, both ways.
	hits := r.workerHits.Load()
	for _, hdr := range []map[string]string{turnHeaders(convTestID, turnUserID), nil} {
		if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID2, "approve"), hdr); rec.Code != http.StatusConflict {
			t.Fatalf("B = %d %s", rec.Code, rec.Body.String())
		}
	}
	if r.workerHits.Load() != hits {
		t.Fatal("B reached the worker")
	}
	// The chosen chain goes on.
	r.setWorker(toolWorker(map[string]string{"/tools/confirm/chat": `{"status":"executed","answer":"Begge noter er skrevet."}`}))
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardA2, "approve"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusOK {
		t.Fatalf("A2 = %d %s", rec.Code, rec.Body.String())
	}
	if h := r.history(); len(h) != 2 || h[1]["content"] != "Begge noter er skrevet." {
		t.Fatalf("history = %v", h)
	}
}

// ---- P2.3: a body cut on a real connection is never complete ----

func TestABodyCutAfterItsEndMarkerIsNotRecorded(t *testing.T) {
	cases := map[string]struct {
		path   string
		body   string
		worker func(w http.ResponseWriter, req *http.Request)
	}{
		"rag after done": {ragPath, ragBody("q"), cutWorker("application/x-ndjson",
			`{"phase": "generating"}`, `{"message":{"role":"assistant","content":"svar"},"done":true}`)},
		"rag before done": {ragPath, ragBody("q"), cutWorker("application/x-ndjson",
			`{"message":{"role":"assistant","content":"sv"},"done":false}`)},
		"tools stream after result": {toolsStreamPath, toolBody("q"), cutWorker("application/x-ndjson",
			`{"result": `+answered("svar")+`}`)},
		"tools json": {toolsPath, toolBody("q"), cutWorker("application/json", answered("svar"))},
		"voice stream after done": {voiceStreamPath, voiceBody(), cutWorker("application/x-ndjson",
			`{"type": "transcript", "text": "q"}`, `{"type": "done", "reply": "svar"}`)},
		"voice buffered": {voicePath, voiceBody(), cutWorker("application/json", voiceBuffered("q", "svar"))},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(c.worker)
			r.call("POST", c.path, convWinToken, c.body, turnHeaders(convTestID, turnUserID))
			h := r.history()
			for _, m := range h {
				if m["role"] == "assistant" {
					t.Fatalf("a cut body was recorded: %v", h)
				}
			}
		})
	}
}

// ---- P2.4: exact keys and types ----

func TestCaseVariantsNullsAndLooseShapesAreNotRecorded(t *testing.T) {
	cases := map[string]struct {
		path  string
		body  string
		lines []string
	}{
		"voice error with Type done": {voiceStreamPath, voiceBody(), []string{`{"type": "transcript", "text": "q"}`,
			`{"type": "error", "Type": "done", "status": 502, "reply": "Svar"}`}},
		"voice Reply variant": {voiceStreamPath, voiceBody(), []string{`{"type": "transcript", "text": "q"}`,
			`{"type": "done", "reply": "a", "Reply": "b"}`}},
		"voice null reply":       {voiceStreamPath, voiceBody(), []string{`{"type": "transcript", "text": "q"}`, `{"type": "done", "reply": null}`}},
		"tools Status variant":   {toolsStreamPath, toolBody("q"), []string{`{"result": {"status":"denied","Status":"answered","answer":"svar"}}`}},
		"tools Result variant":   {toolsStreamPath, toolBody("q"), []string{`{"Result": ` + answered("svar") + `}`}},
		"tools null answer":      {toolsStreamPath, toolBody("q"), []string{`{"result": {"status":"answered","answer":null,"media_jobs":[{"job_id":"` + jobA + `","kind":"image"}]}}`}},
		"tools null phase":       {toolsStreamPath, toolBody("q"), []string{`{"phase": null}`, `{"result": ` + answered("svar") + `}`}},
		"rag Done variant":       {ragPath, ragBody("q"), []string{`{"message":{"role":"assistant","content":"svar"},"done":false,"Done":true}`}},
		"rag Error variant":      {ragPath, ragBody("q"), []string{`{"message":{"role":"assistant","content":"svar"},"done":true,"Error":"x"}`}},
		"rag null done":          {ragPath, ragBody("q"), []string{`{"message":{"role":"assistant","content":"svar"},"done":null}`}},
		"rag null phase":         {ragPath, ragBody("q"), []string{`{"phase": null}`, `{"message":{"role":"assistant","content":"svar"},"done":true}`}},
		"rag null sources":       {ragPath, ragBody("q"), []string{`{"sources": null}`, `{"message":{"role":"assistant","content":"svar"},"done":true}`}},
		"rag null role":          {ragPath, ragBody("q"), []string{`{"message":{"role":null,"content":"svar"},"done":true}`}},
		"rag roleless extra key": {ragPath, ragBody("q"), []string{`{"message":{"content":"svar"},"done":true,"model":"q"}`}},
		"rag roleless not done":  {ragPath, ragBody("q"), []string{`{"message":{"content":"sv"},"done":false}`, `{"message":{"content":"ar"},"done":true}`}},
		"rag roleless after a frame": {ragPath, ragBody("q"), []string{`{"message":{"role":"assistant","content":"sv"},"done":false}`,
			`{"message":{"content":"ar"},"done":true}`}},
		"rag roleless message extra key": {ragPath, ragBody("q"), []string{`{"message":{"content":"svar","images":[]},"done":true}`}},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(rawWorker(c.lines...))
			r.call("POST", c.path, convWinToken, c.body, turnHeaders(convTestID, turnUserID))
			for _, m := range r.history() {
				if m["role"] == "assistant" {
					t.Fatalf("recorded: %v", r.history())
				}
			}
		})
	}
}

// The strict chat frame applies to /api/v1/chat too: a case variant of
// "done" cannot end a turn there either.
func TestChatFramesAreReadByExactKeys(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.mu.Lock()
	r.reply = func(w http.ResponseWriter) {
		w.Header().Set("Content-Type", "application/x-ndjson")
		_, _ = w.Write([]byte(`{"message":{"role":"assistant","content":"svar"},"done":false,"Done":true}` + "\n"))
	}
	r.mu.Unlock()
	r.turn(convWinToken, convTestID, turnUserID, chatBody("q"))
	if h := r.history(); len(h) != 1 {
		t.Fatalf("history = %v", h)
	}
}

// ---- rev. 3 (review 6407022576) ----

// fakeCardClock replaces the registry's clock for one test.
func fakeCardClock(t *testing.T, start time.Time) *time.Time {
	t.Helper()
	now := start
	var mu sync.Mutex
	prev := toolCardNow
	toolCardNow = func() time.Time { mu.Lock(); defer mu.Unlock(); return now }
	t.Cleanup(func() { toolCardNow = prev })
	return &now
}

// P1.1 rev. 3: a card file that parses but is not a whole, valid v1 file is
// treated as unreadable: fenced across restarts; a valid empty v1 file and no
// file are not.
func TestASemanticallyMalformedCardFileFences(t *testing.T) {
	future := time.Now().Add(time.Minute).UTC().Format(time.RFC3339Nano)
	rec := func(fields string) string {
		return `{"v":1,"fence_until":"0001-01-01T00:00:00Z","retry_fence_until":"0001-01-01T00:00:00Z","cards":[` + fields + `],"chains":[]}`
	}
	good := `{"id":"` + cardID + `","conversation_id":"` + convTestID + `","client_message_id":"` + turnUserID +
		`","device_id":"` + convWinID + `","expires":"` + future + `","retired":false}`
	bad := map[string]string{
		"v only":             `{"v":1}`,
		"cards null":         `{"v":1,"fence_until":"0001-01-01T00:00:00Z","retry_fence_until":"0001-01-01T00:00:00Z","cards":null,"chains":[]}`,
		"chains missing":     `{"v":1,"fence_until":"0001-01-01T00:00:00Z","retry_fence_until":"0001-01-01T00:00:00Z","cards":[]}`,
		"extra field":        `{"v":1,"fence_until":"0001-01-01T00:00:00Z","retry_fence_until":"0001-01-01T00:00:00Z","cards":[],"chains":[],"x":1}`,
		"v as string":        `{"v":"1","fence_until":"0001-01-01T00:00:00Z","retry_fence_until":"0001-01-01T00:00:00Z","cards":[],"chains":[]}`,
		"fence null":         `{"v":1,"fence_until":null,"retry_fence_until":"0001-01-01T00:00:00Z","cards":[],"chains":[]}`,
		"retired missing":    rec(strings.Replace(good, `,"retired":false`, ``, 1)),
		"expires null":       rec(strings.Replace(good, `"expires":"`+future+`"`, `"expires":null`, 1)),
		"ID case variant":    rec(strings.Replace(good, `"id":`, `"ID":`, 1)),
		"duplicate id":       rec(good + "," + good),
		"bound without turn": rec(strings.Replace(good, `"conversation_id":"`+convTestID+`"`, `"conversation_id":""`, 1)),
		"expiry far future":  rec(strings.Replace(good, future, "2999-01-01T00:00:00Z", 1)),
		"card expiry zero":   rec(strings.Replace(good, future, "0001-01-01T00:00:00Z", 1)),
		"chain expiry zero": `{"v":1,"fence_until":"0001-01-01T00:00:00Z","retry_fence_until":"0001-01-01T00:00:00Z","cards":[],"chains":[{"conversation_id":"` +
			convTestID + `","client_message_id":"` + turnUserID + `","expires":"0001-01-01T00:00:00Z"}]}`,
		"retry fence missing":  `{"v":1,"fence_until":"0001-01-01T00:00:00Z","cards":[],"chains":[]}`,
		"chain without fields": `{"v":1,"fence_until":"0001-01-01T00:00:00Z","retry_fence_until":"0001-01-01T00:00:00Z","cards":[],"chains":[{}]}`,
	}
	for name, content := range bad {
		t.Run(name, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			r.setWorker(toolWorker(map[string]string{"/tools/confirm/chat": answered("ok")}))
			file := toolCardsFile(filepath.Join(r.dir, "conversations"))
			if err := os.WriteFile(file, []byte(content), 0o600); err != nil {
				t.Fatal(err)
			}
			for restart := 0; restart < 2; restart++ {
				toolConfirmations = newToolConfirmRegistry(time.Time{})
				for _, tok := range []string{convWinToken, convPhoneToken} {
					rec := r.call("POST", toolsConfirm, tok, confirmBody(cardID, "approve"), nil)
					if rec.Code != http.StatusServiceUnavailable || r.workerHits.Load() != 0 {
						t.Fatalf("restart %d: %d %s", restart, rec.Code, rec.Body.String())
					}
				}
			}
		})
	}
	t.Run("valid empty v1 is not fenced", func(t *testing.T) {
		r := newTurnRig(t)
		r.create()
		r.setWorker(toolWorker(map[string]string{"/tools/confirm/chat": answered("ok")}))
		file := toolCardsFile(filepath.Join(r.dir, "conversations"))
		if err := os.WriteFile(file, []byte(`{"v":1,"fence_until":"0001-01-01T00:00:00Z","retry_fence_until":"0001-01-01T00:00:00Z","cards":[],"chains":[]}`), 0o600); err != nil {
			t.Fatal(err)
		}
		toolConfirmations = newToolConfirmRegistry(time.Time{})
		if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), nil); rec.Code != http.StatusOK {
			t.Fatalf("valid empty = %d", rec.Code)
		}
	})
	t.Run("a file the rig wrote reloads", func(t *testing.T) {
		r := newTurnRig(t)
		r.create()
		r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID), "/tools/confirm/chat": answered("ok")}))
		r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
		toolConfirmations = newToolConfirmRegistry(time.Time{})
		if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusOK {
			t.Fatalf("own file = %d %s", rec.Code, rec.Body.String())
		}
	})
}

// P2.2 rev. 3: a chosen confirmation that takes longer than a card's life
// keeps the turn blocked while it is under way and after its next card
// arrives, also after a restart; the chain then finishes. A chain left
// unused, or a confirmation that ended without an answer, is blocked for one
// card life more and is then retryable.
func TestASlowContinuationKeepsTheTurnBlocked(t *testing.T) {
	// 3 minutes: longer than a card's life. 13 minutes: longer than the whole
	// in-flight bound too -- the next card's lineage still renews the block.
	for _, took := range []time.Duration{3 * time.Minute, 13 * time.Minute} {
		t.Run(took.String(), func(t *testing.T) { slowContinuation(t, took) })
	}
}

func slowContinuation(t *testing.T, took time.Duration) {
	r := newTurnRig(t)
	r.create()
	clock := fakeCardClock(t, time.Now())
	cardA2 := "0b6c4d1e-7f3a-4c2b-9d8e-1a2b3c4d5e71"
	var during bool
	r.setWorker(func(w http.ResponseWriter, req *http.Request) {
		switch req.URL.Path {
		case "/tools/chat":
			_, _ = w.Write([]byte(parked(cardID)))
		case "/tools/confirm/chat":
			// The approved write and the model loop take 3 minutes: longer than
			// a card's life. While it runs, the turn is blocked.
			*clock = clock.Add(took)
			during = took > 10*time.Minute || toolConfirmations.turnBlocked(toolTurnKey{store: r.conv, convID: convTestID, clientID: turnUserID}, true, *clock)
			_, _ = w.Write([]byte(parked(cardA2)))
		default:
			_, _ = w.Write([]byte(parked(cardID2)))
		}
	})
	r.call("POST", toolsPath, convWinToken, toolBody("to noter"), turnHeaders(convTestID, turnUserID))
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusOK {
		t.Fatalf("A = %d %s", rec.Code, rec.Body.String())
	}
	if !during {
		t.Fatal("the turn was not blocked while its confirmation was under way")
	}
	for _, restart := range []bool{false, true} {
		if restart {
			r.restart()
			toolConfirmations = newToolConfirmRegistry(time.Time{})
		}
		hits := r.workerHits.Load()
		for _, path := range []string{toolsPath, toolsStreamPath} {
			if rec := r.call("POST", path, convWinToken, toolBody("to noter"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusConflict {
				t.Fatalf("restart=%v %s = %d %s", restart, path, rec.Code, rec.Body.String())
			}
		}
		if r.workerHits.Load() != hits {
			t.Fatal("a retry reached the worker")
		}
	}
	r.setWorker(toolWorker(map[string]string{"/tools/confirm/chat": `{"status":"executed","answer":"Begge noter er skrevet."}`}))
	if rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardA2, "approve"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusOK {
		t.Fatalf("A2 = %d %s", rec.Code, rec.Body.String())
	}
	if h := r.history(); len(h) != 2 {
		t.Fatalf("history = %v", h)
	}
}

func TestAnAbandonedOrUncertainChainIsRetryableAfterItsBound(t *testing.T) {
	// An unused next card: the call ended and the worker is done; one card's
	// life. A cut confirmation: the worker may still run the approved write;
	// the in-flight deadline (the slow client's 10 minutes and a card's life)
	// stays (P2.2 on #2628, rev. 4).
	for _, c := range []struct {
		how            string
		stillBlockedAt time.Duration
		freeAt         time.Duration
	}{
		{"unused next card", 0, toolConfirmTTL + time.Second},
		{"cut confirmation", toolConfirmTTL + time.Minute, 10*time.Minute + toolConfirmTTL + time.Second},
	} {
		t.Run(c.how, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			clock := fakeCardClock(t, time.Now())
			start := *clock
			confirmWorker := toolWorker(map[string]string{"/tools/confirm/chat": parked("0b6c4d1e-7f3a-4c2b-9d8e-1a2b3c4d5e71")})
			if c.how == "cut confirmation" {
				confirmWorker = cutWorker("application/json", answered("ok"))
			}
			r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID)}))
			r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
			r.setWorker(confirmWorker)
			r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID))
			r.setWorker(toolWorker(map[string]string{"/tools/chat": answered("svar")}))
			*clock = start.Add(c.stillBlockedAt)
			if rec := r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusConflict {
				t.Fatalf("at %v = %d", c.stillBlockedAt, rec.Code)
			}
			*clock = start.Add(c.freeAt)
			if rec := r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusOK {
				t.Fatalf("at %v = %d %s", c.freeAt, rec.Code, rec.Body.String())
			}
		})
	}
}

// An unreadable card file loses the chains: an unanswered tool turn is not run
// again for as long as a confirmation of it could still be running; a new turn
// is; after the bound, the old one is too.
func TestLostChainsFenceRetriesForAWholeConfirmation(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	clock := fakeCardClock(t, time.Now())
	start := *clock
	r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID)}))
	r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
	file := toolCardsFile(filepath.Join(r.dir, "conversations"))
	if err := os.WriteFile(file, []byte(`{"v":1}`), 0o600); err != nil {
		t.Fatal(err)
	}
	toolConfirmations = newToolConfirmRegistry(time.Time{})
	r.setWorker(toolWorker(map[string]string{"/tools/chat": answered("svar")}))
	for _, at := range []time.Duration{0, toolConfirmTTL + time.Minute, 9 * time.Minute} {
		*clock = start.Add(at)
		if at == 9*time.Minute {
			// A restart within the bound keeps it: the fence is in the file.
			toolConfirmations = newToolConfirmRegistry(time.Time{})
		}
		if rec := r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusConflict {
			t.Fatalf("at %v = %d", at, rec.Code)
		}
	}
	if rec := r.call("POST", toolsPath, convWinToken, toolBody("ny"), turnHeaders(convTestID, turnUserID2)); rec.Code != http.StatusOK {
		t.Fatalf("a new turn = %d", rec.Code)
	}
	*clock = start.Add(10*time.Minute + toolConfirmTTL + time.Second)
	if rec := r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusOK {
		t.Fatalf("after the bound = %d %s", rec.Code, rec.Body.String())
	}
}

// What the registry writes loads again, at its limits: a chain it cannot hold
// is not started (refused before the worker), and a full file reloads.
func TestTheRegistryOnlyWritesWhatItCanLoad(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID), "/tools/confirm/chat": answered("ok")}))
	r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
	reg := toolConfirmations
	now := toolCardNow()
	reg.mu.Lock()
	for i := 0; i < toolConfirmMax; i++ {
		reg.chains[toolTurnKey{store: r.conv, convID: fmt.Sprintf("10000000-0000-4000-8000-%012d", i), clientID: turnUserID}] = now.Add(5 * time.Minute)
	}
	if err := reg.persistLocked(); err != nil {
		reg.mu.Unlock()
		t.Fatalf("a full chain map must be writable: %v", err)
	}
	reg.mu.Unlock()
	hits := r.workerHits.Load()
	rec := r.call("POST", toolsConfirm, convWinToken, confirmBody(cardID, "approve"), turnHeaders(convTestID, turnUserID))
	if rec.Code != http.StatusServiceUnavailable || !strings.Contains(rec.Body.String(), toolConfirmCapacity) || r.workerHits.Load() != hits {
		t.Fatalf("chain over capacity = %d %s", rec.Code, rec.Body.String())
	}
	// The file the registry wrote at its limit loads without a fence.
	toolConfirmations = newToolConfirmRegistry(time.Time{})
	toolConfirmations.load(toolCardsFile(filepath.Join(r.dir, "conversations")), r.conv, 10*time.Minute, toolCardNow())
	if toolCardNow().Before(toolConfirmations.fenceUntil) || len(toolConfirmations.chains) != toolConfirmMax {
		t.Fatalf("reload: fence %v, chains %d", toolConfirmations.fenceUntil, len(toolConfirmations.chains))
	}
}

// While a fence stands, a recorded unanswered tool turn is not run again (its
// chain may be lost); a new turn is.
func TestAFenceBlocksRetriesOfUnansweredTurns(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{"/tools/chat": parked(cardID)}))
	r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID))
	file := toolCardsFile(filepath.Join(r.dir, "conversations"))
	if err := os.WriteFile(file, []byte(`{"v":1}`), 0o600); err != nil {
		t.Fatal(err)
	}
	toolConfirmations = newToolConfirmRegistry(time.Time{})
	r.setWorker(toolWorker(map[string]string{"/tools/chat": answered("svar")}))
	hits := r.workerHits.Load()
	if rec := r.call("POST", toolsPath, convWinToken, toolBody("skriv"), turnHeaders(convTestID, turnUserID)); rec.Code != http.StatusConflict || r.workerHits.Load() != hits {
		t.Fatalf("retry under a fence = %d", rec.Code)
	}
	if rec := r.call("POST", toolsPath, convWinToken, toolBody("ny"), turnHeaders(convTestID, turnUserID2)); rec.Code != http.StatusOK {
		t.Fatalf("a new turn under a fence = %d %s", rec.Code, rec.Body.String())
	}
}

// P2.4 coverage: malformed UTF-8 on the stream and confirm routes too.
func TestMalformedUTF8OnStreamAndConfirm(t *testing.T) {
	bad := "\xff"
	r := newTurnRig(t)
	r.create()
	r.setWorker(toolWorker(map[string]string{}))
	for _, c := range []struct{ path, body string }{
		{toolsStreamPath, `{"message":"a` + bad + `"}`},
		{voiceStreamPath, `{"audio_base64":"UklG` + bad + `"}`},
		{toolsConfirm, `{"confirmation_id":"` + cardID + `","decision":"a` + bad + `"}`},
	} {
		for _, hdr := range []map[string]string{turnHeaders(convTestID, turnUserID), nil} {
			if c.path != toolsConfirm && hdr == nil {
				continue
			}
			if rec := r.call("POST", c.path, convWinToken, c.body, hdr); rec.Code != http.StatusBadRequest {
				t.Fatalf("%s headers=%v = %d", c.path, hdr != nil, rec.Code)
			}
		}
	}
	if r.workerHits.Load() != 0 {
		t.Fatal("the worker was reached")
	}
}

// Rev. 5 (review 6409280756 on #2628): every way into the chain map keeps it
// within what the file can hold, and a failed write takes back what it added.

func chainKey(conv *conversations.Store, i int) toolTurnKey {
	return toolTurnKey{store: conv, convID: fmt.Sprintf("10000000-0000-4000-8000-%012d", i), clientID: turnUserID}
}

// A late settlement of a chain that was pruned does not push the map past its
// limit, and does not displace another turn's active chain.
func TestALateSettlementNeverOverfillsTheChains(t *testing.T) {
	dir := t.TempDir()
	conv := &conversations.Store{}
	reg := newToolConfirmRegistry(time.Time{})
	reg.path = toolCardsFile(dir)
	now := time.Date(2026, 12, 18, 12, 0, 0, 0, time.UTC)
	turn := toolTurnKey{store: conv, convID: convTestID, clientID: turnUserID}
	if !reg.bind(cardID, turn, "dev", false, now) {
		t.Fatal("bind")
	}
	if ok, why := reg.take(cardID, turn, "dev", time.Minute, now); !ok {
		t.Fatalf("take: %s", why)
	}
	// Its reservation expires and is pruned; other turns fill every slot.
	later := now.Add(time.Minute + toolConfirmTTL + time.Second)
	reg.mu.Lock()
	reg.pruneLocked(later)
	others := map[toolTurnKey]time.Time{}
	for i := 0; i < toolConfirmMax; i++ {
		others[chainKey(conv, i)] = later.Add(5 * time.Minute)
		reg.chains[chainKey(conv, i)] = later.Add(5 * time.Minute)
	}
	if err := reg.persistLocked(); err != nil {
		reg.mu.Unlock()
		t.Fatal(err)
	}
	reg.mu.Unlock()
	reg.settleChain(turn, false, later)
	reg.mu.Lock()
	defer reg.mu.Unlock()
	if len(reg.chains) != toolConfirmMax {
		t.Fatalf("chains = %d", len(reg.chains))
	}
	for k, until := range others {
		if got, ok := reg.chains[k]; !ok || !got.Equal(until) {
			t.Fatalf("another turn's chain changed: %v %v", got, ok)
		}
	}
	// What is in memory can still be written and loads again.
	if err := reg.persistLocked(); err != nil {
		t.Fatalf("persist after the late settlement: %v", err)
	}
	// With room, a late uncertain end still blocks its turn for a card's life.
	delete(reg.chains, chainKey(conv, 0))
	reg.mu.Unlock()
	reg.settleChain(turn, false, later)
	reg.mu.Lock()
	if until, ok := reg.chains[turn]; !ok || !until.Equal(later.Add(toolConfirmTTL)) {
		t.Fatalf("late chain with room = %v %v", until, ok)
	}
}

// A continuation bind whose write fails leaves no chain behind (the card stays
// refused); one that had a chain gets it back unchanged.
func TestAFailedBindTakesBackItsChain(t *testing.T) {
	dir := t.TempDir()
	conv := &conversations.Store{}
	reg := newToolConfirmRegistry(time.Time{})
	reg.path = toolCardsFile(dir)
	now := time.Date(2026, 12, 18, 12, 0, 0, 0, time.UTC)
	turn := toolTurnKey{store: conv, convID: convTestID, clientID: turnUserID}
	held := toolTurnKey{store: conv, convID: convTestID, clientID: "cccccccc-0000-4000-8000-000000000009"}
	reg.chains[held] = now.Add(4 * time.Minute)
	if err := os.MkdirAll(filepath.Join(reg.path, "blocks-the-rename"), 0o700); err != nil {
		t.Fatal(err)
	}
	if reg.bind(cardID, turn, "dev", true, now) {
		t.Fatal("a bind that could not be written succeeded")
	}
	if _, ok := reg.chains[turn]; ok {
		t.Fatal("the failed bind left its chain")
	}
	if v := reg.held[cardID]; v == nil || !v.retired {
		t.Fatalf("card after a failed bind = %+v", v)
	}
	if reg.bind(cardID2, held, "dev", true, now.Add(time.Minute)) {
		t.Fatal("second bind succeeded")
	}
	if until := reg.chains[held]; !until.Equal(now.Add(4 * time.Minute)) {
		t.Fatalf("an existing chain changed: %v", until)
	}
}

// At its limits -- every card and chain slot used, and a retry fence -- the
// file the registry writes loads whole; one byte over the size limit is not
// written, and such a file is not read.
func TestTheCardFileAtItsLimits(t *testing.T) {
	dir := t.TempDir()
	conv := &conversations.Store{}
	now := time.Date(2026, 12, 18, 12, 0, 0, 0, time.UTC)
	toolCardNow = func() time.Time { return now }
	defer func() { toolCardNow = time.Now }()
	reg := newToolConfirmRegistry(time.Time{})
	reg.path = toolCardsFile(dir)
	reg.retryFenceUntil = now.Add(12 * time.Minute)
	for i := 0; i < toolConfirmMax; i++ {
		id := fmt.Sprintf("0b6c4d1e-7f3a-4c2b-9d8e-%012x", i)
		reg.held[id] = &toolCard{turn: toolTurnKey{store: conv, convID: convTestID, clientID: turnUserID}, deviceID: "dev", expires: now.Add(time.Minute)}
		reg.chains[chainKey(conv, i)] = now.Add(5 * time.Minute)
	}
	reg.mu.Lock()
	err := reg.persistLocked()
	reg.mu.Unlock()
	if err != nil {
		t.Fatalf("a full file must be writable: %v", err)
	}
	back := newToolConfirmRegistry(time.Time{})
	back.load(reg.path, conv, 10*time.Minute, now)
	if now.Before(back.fenceUntil) || len(back.held) != toolConfirmMax || len(back.chains) != toolConfirmMax || !back.retryFenceUntil.Equal(reg.retryFenceUntil) {
		t.Fatalf("reload: fence %v, cards %d, chains %d, retry %v", back.fenceUntil, len(back.held), len(back.chains), back.retryFenceUntil)
	}
	raw, err := os.ReadFile(reg.path)
	if err != nil {
		t.Fatal(err)
	}
	// Writer: a limit one byte under what it would write refuses, and leaves
	// the file as it was.
	saved := toolCardFileMaxBytes
	defer func() { toolCardFileMaxBytes = saved }()
	toolCardFileMaxBytes = len(raw) - 1
	reg.mu.Lock()
	err = reg.persistLocked()
	reg.mu.Unlock()
	if err == nil {
		t.Fatal("a file over the size limit was written")
	}
	if after, _ := os.ReadFile(reg.path); string(after) != string(raw) {
		t.Fatal("the refused write changed the file")
	}
	// Reader: the same file over the limit is not read; the registry fences.
	if _, err := readBounded(reg.path, len(raw)-1); err == nil {
		t.Fatal("readBounded read past its limit")
	}
	if got, err := readBounded(reg.path, len(raw)); err != nil || len(got) != len(raw) {
		t.Fatalf("readBounded at the limit: %d %v", len(got), err)
	}
	over := newToolConfirmRegistry(time.Time{})
	over.load(reg.path, conv, 10*time.Minute, now)
	if !now.Before(over.fenceUntil) || len(over.held) != 0 || len(over.chains) != 0 {
		t.Fatalf("an oversized file was read: fence %v, cards %d", over.fenceUntil, len(over.held))
	}
}

// The card file is read only up to its limit: an endless file is refused
// without being read to its end.
func TestTheCardFileReadIsBounded(t *testing.T) {
	if _, err := os.Stat("/dev/zero"); err != nil {
		t.Skip("no endless file on this platform")
	}
	done := make(chan error, 1)
	go func() {
		_, err := readBounded("/dev/zero", 1<<20)
		done <- err
	}()
	select {
	case err := <-done:
		if err == nil {
			t.Fatal("an endless file was read as a card file")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("the read did not stop at its limit")
	}
}
