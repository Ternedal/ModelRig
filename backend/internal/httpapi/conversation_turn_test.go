package httpapi

import (
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"modelrig/internal/auth"
	"modelrig/internal/config"
	"modelrig/internal/conversations"
	"modelrig/internal/proxy"
	"modelrig/internal/store"
)

const (
	turnUserID  = "11111111-2222-4333-8444-555555555555"
	turnUserID2 = "11111111-2222-4333-8444-666666666666"
)

// turnRig is a backend with the conversation authority on, two paired devices,
// a fake local Ollama that records what reaches it, and a worker that must
// not be reached.
type turnRig struct {
	conv       *conversations.Store // closed before a restart, as a process exit would
	t          *testing.T
	dir        string
	devices    *store.Store
	h          http.Handler
	mu         sync.Mutex
	reply      func(w http.ResponseWriter)
	modelCalls atomic.Int64
	modelBody  []string
	modelHdrs  []http.Header
	workerHits atomic.Int64
	// worker, when set, answers worker requests (U1-S2b); nil means the
	// worker must not be reached and answers 418.
	worker     func(w http.ResponseWriter, req *http.Request)
	workerBody []string
}

func newTurnRig(t *testing.T) *turnRig {
	t.Helper()
	toolConfirmations = newToolConfirmRegistry(time.Now().Add(-time.Hour)) // no cards from another test
	t.Setenv(conversationsAPIFlag, "1")
	t.Setenv(conversationsDirEnv, "")
	t.Setenv(conversationsScopeEnv, "")
	t.Setenv(conversationsGrantAdmin, "")
	t.Setenv(consciousnessChatFlag, "0")
	t.Setenv(memory4ChatFlag, "0")
	t.Setenv(memory4ChatWriteFlag, "0")
	dir := t.TempDir()
	st, err := store.Open(filepath.Join(dir, "state.json"))
	if err != nil {
		t.Fatalf("store.Open: %v", err)
	}
	for _, d := range []store.Device{
		// O1: both hold the conversations grant (the default scope requires it).
		{ID: convWinID, Name: "Windows", TokenHash: auth.Hash(convWinToken), Grants: []string{store.ConversationsGrant}},
		{ID: convPhoneID, Name: "Pixel", TokenHash: auth.Hash(convPhoneToken), Grants: []string{store.ConversationsGrant}},
	} {
		d.CreatedAt, d.LastSeen = time.Now(), time.Now()
		if err := st.AddDevice(d); err != nil {
			t.Fatalf("AddDevice: %v", err)
		}
	}
	r := &turnRig{t: t, dir: dir, devices: st}
	r.reply = streamReply("Bornholm", " i juli.")
	r.restart()
	return r
}

func (r *turnRig) restart() {
	r.t.Helper()
	ollama := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		if req.URL.Path != "/api/chat" {
			http.NotFound(w, req)
			return
		}
		body := make([]byte, 0, 1024)
		buf := make([]byte, 4096)
		for {
			n, err := req.Body.Read(buf)
			body = append(body, buf[:n]...)
			if err != nil {
				break
			}
		}
		r.mu.Lock()
		r.modelBody = append(r.modelBody, string(body))
		r.modelHdrs = append(r.modelHdrs, req.Header.Clone())
		reply := r.reply
		r.mu.Unlock()
		r.modelCalls.Add(1)
		reply(w)
	}))
	r.t.Cleanup(ollama.Close)
	worker := workerWithNobodyChosen(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		r.workerHits.Add(1)
		r.mu.Lock()
		answer := r.worker
		if answer != nil {
			b, _ := io.ReadAll(req.Body)
			r.workerBody = append(r.workerBody, req.URL.Path+" "+string(b))
		}
		r.mu.Unlock()
		if answer == nil {
			w.WriteHeader(http.StatusTeapot)
			return
		}
		answer(w, req)
	}))
	r.t.Cleanup(worker.Close)
	cfg := config.Config{ClaimMax: 5, RequestTimeout: 2 * time.Second, DataPath: filepath.Join(r.dir, "state.json")}
	if r.conv != nil {
		_ = r.conv.Close()
	}
	conv, err := OpenConversationsFromEnv(cfg)
	if err != nil {
		r.t.Fatalf("OpenConversationsFromEnv: %v", err)
	}
	r.conv = conv
	r.t.Cleanup(func() { _ = conv.Close() })
	up := proxy.New(worker.URL, 2*time.Second)
	r.h = New(Deps{Cfg: cfg, Store: r.devices, Ollama: proxy.New(localModelProofFront(r.t, ollama.URL), 2*time.Second),
		Worker: up, WorkerSlow: up.WithTimeout(10 * time.Minute), Conversations: conv})
}

func streamReply(parts ...string) func(w http.ResponseWriter) {
	return func(w http.ResponseWriter) {
		w.Header().Set("Content-Type", "application/x-ndjson")
		for _, p := range parts {
			_, _ = w.Write([]byte(`{"message":{"role":"assistant","content":` + strconv.Quote(p) + `},"done":false}` + "\n"))
		}
		_, _ = w.Write([]byte(`{"message":{"role":"assistant","content":""},"done":true}` + "\n"))
	}
}

func (r *turnRig) call(method, path, token, body string, hdr map[string]string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, path, strings.NewReader(body))
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	if body != "" {
		req.Header.Set("Content-Type", "application/json")
	}
	for k, v := range hdr {
		req.Header.Set(k, v)
	}
	rec := httptest.NewRecorder()
	r.h.ServeHTTP(rec, req)
	return rec
}

func (r *turnRig) turn(token, convID, clientID, body string) *httptest.ResponseRecorder {
	return r.call("POST", "/api/v1/chat", token, body, map[string]string{
		conversationTurnIDHeader: convID, conversationTurnMessageHeader: clientID,
	})
}

func (r *turnRig) create() {
	r.t.Helper()
	if rec := r.call("PUT", convBase+"/"+convTestID, convWinToken, `{"title":"Ferie"}`, nil); rec.Code != http.StatusCreated {
		r.t.Fatalf("create = %d %s", rec.Code, rec.Body.String())
	}
}

func (r *turnRig) history() []map[string]any {
	r.t.Helper()
	rec := r.call("GET", convBase+"/"+convTestID+"/messages", convWinToken, "", nil)
	cr := &convRig{t: r.t}
	return convMessages(r.t, cr.expect(rec, http.StatusOK))
}

func chatBody(history ...string) string {
	// history alternates user/assistant and ends with the user's turn
	var b strings.Builder
	b.WriteString(`{"model":"qwen","stream":true,"messages":[`)
	for i, text := range history {
		role := "user"
		if i%2 == 1 {
			role = "assistant"
		}
		if i > 0 {
			b.WriteString(",")
		}
		b.WriteString(`{"role":"` + role + `","content":` + strconv.Quote(text) + `}`)
	}
	b.WriteString(`]}`)
	return b.String()
}

// The journey of O2: Windows runs a turn, the rig records both messages, the
// phone reads them, and a restart keeps them. What reaches the model is the
// client's body byte for byte, without the recording headers.
func TestRecordedTurnStoresBothMessagesAndChangesNothingUpstream(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	body := chatBody("Hvor skal vi hen?")
	rec := r.turn(convWinToken, convTestID, turnUserID, body)
	if rec.Code != http.StatusOK {
		t.Fatalf("turn = %d %s", rec.Code, rec.Body.String())
	}
	if got := rec.Header().Get(conversationTurnUserSeqHeader); got != "1" {
		t.Fatalf("user seq header = %q", got)
	}
	if !strings.Contains(rec.Body.String(), "Bornholm") || !strings.HasSuffix(rec.Body.String(), "\"done\":true}\n") {
		t.Fatalf("client did not get the model's stream unchanged: %q", rec.Body.String())
	}
	if len(r.modelBody) != 1 || r.modelBody[0] != body {
		t.Fatalf("model body changed:\n got %q\nwant %q", r.modelBody, body)
	}
	for _, h := range []string{conversationTurnIDHeader, conversationTurnMessageHeader} {
		if v := r.modelHdrs[0].Get(h); v != "" {
			t.Fatalf("%s reached the model: %q", h, v)
		}
	}
	r.restart()
	got := r.history()
	if len(got) != 2 {
		t.Fatalf("history = %v", got)
	}
	u, a := got[0], got[1]
	if u["seq"].(float64) != 1 || u["role"] != "user" || u["content"] != "Hvor skal vi hen?" ||
		u["client_message_id"] != turnUserID || u["device_id"] != convWinID {
		t.Fatalf("user message = %v", u)
	}
	if a["seq"].(float64) != 2 || a["role"] != "assistant" || a["content"] != "Bornholm i juli." ||
		a["client_message_id"] != conversationReplyClientID(turnUserID) || a["device_id"] != convWinID {
		t.Fatalf("assistant message = %v", a)
	}
	if r.workerHits.Load() != 0 {
		t.Fatalf("worker reached %d times", r.workerHits.Load())
	}
}

// Recording reads nothing back into the prompt: a second turn sends exactly
// what the client sent, not the stored history (#2248 untouched).
func TestRecordedTurnNeverAddsStoredHistoryToTheModelRequest(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	if rec := r.turn(convWinToken, convTestID, turnUserID, chatBody("Første")); rec.Code != http.StatusOK {
		t.Fatalf("turn 1 = %d", rec.Code)
	}
	second := chatBody("Kun den aktuelle besked")
	if rec := r.turn(convPhoneToken, convTestID, turnUserID2, second); rec.Code != http.StatusOK {
		t.Fatalf("turn 2 = %d", rec.Code)
	}
	if r.modelBody[1] != second || strings.Contains(r.modelBody[1], "Første") || strings.Contains(r.modelBody[1], "Bornholm") {
		t.Fatalf("second model body carries stored history: %q", r.modelBody[1])
	}
	if h := r.history(); len(h) != 4 || h[2]["device_id"] != convPhoneID {
		t.Fatalf("history = %v", h)
	}
}

func TestChatWithoutRecordingHeadersIsUnchanged(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	body := chatBody("Hej")
	rec := r.call("POST", "/api/v1/chat", convWinToken, body, nil)
	if rec.Code != http.StatusOK || rec.Header().Get(conversationTurnUserSeqHeader) != "" {
		t.Fatalf("plain chat = %d %v", rec.Code, rec.Header())
	}
	if r.modelBody[0] != body {
		t.Fatalf("plain chat body changed: %q", r.modelBody[0])
	}
	if h := r.history(); len(h) != 0 {
		t.Fatalf("a turn without headers was recorded: %v", h)
	}
}

func TestStreamFalseReplyIsRecorded(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	r.reply = func(w http.ResponseWriter) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"model":"qwen","message":{"role":"assistant","content":"Hele svaret"},"done":true}`))
	}
	if rec := r.turn(convWinToken, convTestID, turnUserID, chatBody("Hej")); rec.Code != http.StatusOK {
		t.Fatalf("turn = %d", rec.Code)
	}
	if h := r.history(); len(h) != 2 || h[1]["content"] != "Hele svaret" {
		t.Fatalf("history = %v", h)
	}
}

// A completed turn is not run twice: the model is not called again and the
// client is told to read the history.
func TestRetryOfACompletedTurnIsRefusedWithoutAModelCall(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	body := chatBody("Hej")
	r.turn(convWinToken, convTestID, turnUserID, body)
	rec := r.turn(convPhoneToken, convTestID, turnUserID, body)
	out := (&convRig{t: t}).expect(rec, http.StatusConflict)
	if out["reason"] != conversationTurnTurnAlreadyRec || out["user_seq"].(float64) != 1 || out["assistant_seq"].(float64) != 2 {
		t.Fatalf("retry = %v", out)
	}
	if r.modelCalls.Load() != 1 || len(r.history()) != 2 {
		t.Fatalf("model calls %d, history %v", r.modelCalls.Load(), r.history())
	}
}

// A turn whose reply was lost (model error, cut-off stream) leaves the user
// message unanswered; the retry runs the model again and records one reply.
func TestRetryAfterALostReplyRecordsExactlyOneReply(t *testing.T) {
	for name, broken := range map[string]func(w http.ResponseWriter){
		"model error": func(w http.ResponseWriter) { http.Error(w, "boom", http.StatusInternalServerError) },
		"no final frame": func(w http.ResponseWriter) {
			_, _ = w.Write([]byte(`{"message":{"role":"assistant","content":"halv"},"done":false}` + "\n"))
		},
		"error frame": func(w http.ResponseWriter) {
			_, _ = w.Write([]byte(`{"message":{"role":"assistant","content":"halv"},"done":false}` + "\n" + `{"error":"out of memory","done":true}` + "\n"))
		},
		"not ndjson": func(w http.ResponseWriter) { _, _ = w.Write([]byte("<html>proxy error</html>")) },
		"after final": func(w http.ResponseWriter) {
			streamReply("a")(w)
			_, _ = w.Write([]byte(`{"message":{"role":"assistant","content":"b"},"done":true}` + "\n"))
		},
		"wrong role": func(w http.ResponseWriter) {
			_, _ = w.Write([]byte(`{"message":{"role":"user","content":"x"},"done":true}` + "\n"))
		},
		"empty reply":  streamReply(" "),
		"error status": func(w http.ResponseWriter) { w.WriteHeader(http.StatusBadGateway); streamReply("ser gyldig ud")(w) },
	} {
		t.Run(name, func(t *testing.T) {
			r := newTurnRig(t)
			r.create()
			body := chatBody("Hej")
			r.reply = broken
			r.turn(convWinToken, convTestID, turnUserID, body)
			if h := r.history(); len(h) != 1 || h[0]["role"] != "user" {
				t.Fatalf("after a lost reply: %v", h)
			}
			r.reply = streamReply("Nu virker det")
			if rec := r.turn(convWinToken, convTestID, turnUserID, body); rec.Code != http.StatusOK {
				t.Fatalf("retry = %d %s", rec.Code, rec.Body.String())
			}
			if got := rec2seq(r.history()); got != "1:user,2:assistant" {
				t.Fatalf("history after retry = %s", got)
			}
			if r.modelCalls.Load() != 2 {
				t.Fatalf("model calls = %d", r.modelCalls.Load())
			}
		})
	}
}

func rec2seq(h []map[string]any) string {
	var parts []string
	for _, m := range h {
		parts = append(parts, strconv.Itoa(int(m["seq"].(float64)))+":"+m["role"].(string))
	}
	return strings.Join(parts, ",")
}

// Every refusal happens before any model call and records nothing.
func TestRecordedTurnFailsClosedBeforeTheModel(t *testing.T) {
	cases := []struct {
		name   string
		setup  func(r *turnRig)
		token  string
		hdr    map[string]string
		body   string
		status int
	}{
		{"unknown conversation", nil, convWinToken, nil, chatBody("x"), http.StatusNotFound},
		{"only conversation header", func(r *turnRig) { r.create() }, convWinToken,
			map[string]string{conversationTurnIDHeader: convTestID}, chatBody("x"), http.StatusBadRequest},
		{"only message header", func(r *turnRig) { r.create() }, convWinToken,
			map[string]string{conversationTurnMessageHeader: turnUserID}, chatBody("x"), http.StatusBadRequest},
		{"uppercase id", func(r *turnRig) { r.create() }, convWinToken,
			map[string]string{conversationTurnIDHeader: strings.ToUpper(convTestID), conversationTurnMessageHeader: turnUserID}, chatBody("x"), http.StatusBadRequest},
		{"duplicate messages key", func(r *turnRig) { r.create() }, convWinToken, nil,
			`{"model":"qwen","messages":[{"role":"user","content":"a"}],"messages":[{"role":"user","content":"b"}]}`, http.StatusBadRequest},
		{"messages in another case", func(r *turnRig) { r.create() }, convWinToken, nil,
			`{"model":"qwen","Messages":[{"role":"user","content":"a"}],"messages":[{"role":"user","content":"b"}]}`, http.StatusBadRequest},
		{"duplicate content key", func(r *turnRig) { r.create() }, convWinToken, nil,
			`{"model":"qwen","messages":[{"role":"user","content":"a","content":"b"}]}`, http.StatusBadRequest},
		{"content in another case", func(r *turnRig) { r.create() }, convWinToken, nil,
			`{"model":"qwen","messages":[{"role":"user","content":"a","Content":"b"}]}`, http.StatusBadRequest},
		{"role in another case", func(r *turnRig) { r.create() }, convWinToken, nil,
			`{"model":"qwen","messages":[{"Role":"assistant","role":"user","content":"a"}]}`, http.StatusBadRequest},
		{"final message is the assistant's", func(r *turnRig) { r.create() }, convWinToken, nil,
			chatBody("a", "b"), http.StatusBadRequest},
		{"content is not a string", func(r *turnRig) { r.create() }, convWinToken, nil,
			`{"model":"qwen","messages":[{"role":"user","content":["a"]}]}`, http.StatusBadRequest},
		{"blank content", func(r *turnRig) { r.create() }, convWinToken, nil, chatBody("   "), http.StatusBadRequest},
		{"trailing data", func(r *turnRig) { r.create() }, convWinToken, nil, chatBody("a") + `{}`, http.StatusBadRequest},
		{"same id, other text", func(r *turnRig) {
			r.create()
			r.turn(convWinToken, convTestID, turnUserID, chatBody("først"))
			r.modelCalls.Store(0)
		}, convWinToken, nil, chatBody("noget andet"), http.StatusConflict},
		{"same id, other text, unanswered", func(r *turnRig) {
			r.create()
			r.reply = func(w http.ResponseWriter) { http.Error(w, "boom", http.StatusInternalServerError) }
			r.turn(convWinToken, convTestID, turnUserID, chatBody("først"))
			r.reply = streamReply("må ikke ske")
			r.modelCalls.Store(0)
		}, convWinToken, nil, chatBody("noget andet"), http.StatusConflict},
		{"deleted conversation", func(r *turnRig) {
			r.create()
			r.call("DELETE", convBase+"/"+convTestID, convWinToken, "", nil)
		}, convWinToken, nil, chatBody("x"), http.StatusGone},
		{"no token", func(r *turnRig) { r.create() }, "", nil, chatBody("x"), http.StatusUnauthorized},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			r := newTurnRig(t)
			if c.setup != nil {
				c.setup(r)
			}
			before := 0
			switch c.name {
			case "same id, other text":
				before = 2
			case "same id, other text, unanswered":
				before = 1
			}
			hdr := c.hdr
			if hdr == nil {
				hdr = map[string]string{conversationTurnIDHeader: convTestID, conversationTurnMessageHeader: turnUserID}
			}
			rec := r.call("POST", "/api/v1/chat", c.token, c.body, hdr)
			if rec.Code != c.status {
				t.Fatalf("status %d, want %d: %s", rec.Code, c.status, rec.Body.String())
			}
			if n := r.modelCalls.Load(); n != 0 {
				t.Fatalf("model called %d times on a refused turn", n)
			}
			if c.status != http.StatusNotFound && c.status != http.StatusGone {
				if h := r.history(); len(h) != before {
					t.Fatalf("a refused turn changed the history: %v", h)
				}
			}
		})
	}
}

func TestRepeatedRecordingHeaderIsRefused(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	req := httptest.NewRequest("POST", "/api/v1/chat", strings.NewReader(chatBody("x")))
	req.Header.Set("Authorization", "Bearer "+convWinToken)
	req.Header.Add(conversationTurnIDHeader, convTestID)
	req.Header.Add(conversationTurnIDHeader, convTestID)
	req.Header.Set(conversationTurnMessageHeader, turnUserID)
	rec := httptest.NewRecorder()
	r.h.ServeHTTP(rec, req)
	if rec.Code != http.StatusBadRequest || r.modelCalls.Load() != 0 {
		t.Fatalf("repeated header = %d, model calls %d", rec.Code, r.modelCalls.Load())
	}
}

// With the switch off there is no store: asking to record fails closed
// instead of running an unrecorded turn.
func TestRecordingWithoutTheAuthorityRefusesTheTurn(t *testing.T) {
	r := newTurnRig(t)
	r.h = New(Deps{Cfg: config.Config{ClaimMax: 5, RequestTimeout: time.Second}, Store: r.devices,
		Ollama: proxy.New("http://127.0.0.1:1", time.Second)})
	rec := r.turn(convWinToken, convTestID, turnUserID, chatBody("x"))
	if rec.Code != http.StatusServiceUnavailable || !strings.Contains(rec.Body.String(), "nothing was sent") {
		t.Fatalf("no store = %d %s", rec.Code, rec.Body.String())
	}
}

func TestReplyClientIDIsStableValidAndNotTheUsersOwn(t *testing.T) {
	a := conversationReplyClientID(turnUserID)
	if a != conversationReplyClientID(turnUserID) || a == turnUserID || a == conversationReplyClientID(turnUserID2) {
		t.Fatalf("derived ids: %s", a)
	}
	if !conversations.ValidID(a) || !regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-8[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`).MatchString(a) {
		t.Fatalf("not a version-8 UUID: %s", a)
	}
}

// A reply that cannot be recorded is logged by kind only: never the
// conversation id from the request headers, nor the text.
func TestUnrecordedReplyLogsNoRequestDataOrText(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	var buf strings.Builder
	log.SetOutput(&buf)
	t.Cleanup(func() { log.SetOutput(os.Stderr) })
	r.reply = func(w http.ResponseWriter) {
		// The conversation is deleted while the model answers.
		r.call("DELETE", convBase+"/"+convTestID, convPhoneToken, "", nil)
		streamReply("Hemmeligt svar")(w)
	}
	if rec := r.turn(convWinToken, convTestID, turnUserID, chatBody("Hemmelig tekst")); rec.Code != http.StatusOK {
		t.Fatalf("turn = %d", rec.Code)
	}
	// Only this slice's own line; the access log's request paths are not its doing.
	var out string
	for _, line := range strings.Split(buf.String(), "\n") {
		if strings.Contains(line, "conversation turn:") {
			out += line + "\n"
		}
	}
	if !strings.Contains(out, "reply not recorded (deleted)") {
		t.Fatalf("log = %q", out)
	}
	for _, leak := range []string{convTestID, turnUserID, "Hemmelig"} {
		if strings.Contains(out, leak) {
			t.Fatalf("log carries %q: %q", leak, out)
		}
	}
}

// blockFirstReply makes the first model call wait until release is closed;
// later calls answer at once.
func blockFirstReply(r *turnRig, started chan<- struct{}, release chan struct{}) {
	// A failing test must not leave the model handler waiting: the fake
	// server's Close would wait for it forever.
	var once sync.Once
	r.t.Cleanup(func() { once.Do(func() { defer func() { _ = recover() }(); close(release) }) })
	var calls atomic.Int64
	r.reply = func(w http.ResponseWriter) {
		if calls.Add(1) == 1 {
			close(started)
			<-release
			streamReply("første forsøg")(w)
			return
		}
		streamReply("et andet svar")(w)
	}
}

func runTurnAsync(r *turnRig, clientID, body string) <-chan *httptest.ResponseRecorder {
	done := make(chan *httptest.ResponseRecorder, 1)
	go func() { done <- r.turn(convWinToken, convTestID, clientID, body) }()
	return done
}

// An overlapping retry of a new turn is refused before the model while the
// first attempt runs; only the first attempt's reply exists anywhere.
func TestOverlappingAttemptsOfANewTurnRunTheModelOnce(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	started, release := make(chan struct{}), make(chan struct{})
	blockFirstReply(r, started, release)
	body := chatBody("Hej")
	first := runTurnAsync(r, turnUserID, body)
	<-started
	second := r.turn(convPhoneToken, convTestID, turnUserID, body)
	out := (&convRig{t: t}).expect(second, http.StatusConflict)
	if out["reason"] != conversationTurnInProgress || r.modelCalls.Load() != 1 {
		t.Fatalf("overlapping attempt = %v, model calls %d", out, r.modelCalls.Load())
	}
	close(release)
	if rec := <-first; rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), "første forsøg") {
		t.Fatalf("first attempt = %d %q", rec.Code, rec.Body.String())
	}
	h := r.history()
	if rec2seq(h) != "1:user,2:assistant" || h[1]["content"] != "første forsøg" {
		t.Fatalf("history = %v", h)
	}
	if rec := r.turn(convPhoneToken, convTestID, turnUserID, body); rec.Code != http.StatusConflict ||
		!strings.Contains(rec.Body.String(), conversationTurnTurnAlreadyRec) || r.modelCalls.Load() != 1 {
		t.Fatalf("later retry = %d %s, model calls %d", rec.Code, rec.Body.String(), r.modelCalls.Load())
	}
}

// The same for a turn whose earlier attempt lost its reply: the retries
// overlap, the model runs once more, and one reply is recorded.
func TestOverlappingRetriesOfAnUnansweredTurnRunTheModelOnce(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	body := chatBody("Hej")
	r.reply = func(w http.ResponseWriter) { http.Error(w, "boom", http.StatusInternalServerError) }
	r.turn(convWinToken, convTestID, turnUserID, body)
	started, release := make(chan struct{}), make(chan struct{})
	blockFirstReply(r, started, release)
	first := runTurnAsync(r, turnUserID, body)
	<-started
	second := r.turn(convPhoneToken, convTestID, turnUserID, body)
	if second.Code != http.StatusConflict || !strings.Contains(second.Body.String(), conversationTurnInProgress) {
		t.Fatalf("overlapping retry = %d %s", second.Code, second.Body.String())
	}
	if r.modelCalls.Load() != 2 {
		t.Fatalf("model calls = %d, want 2 (the failed attempt and one retry)", r.modelCalls.Load())
	}
	close(release)
	if rec := <-first; rec.Code != http.StatusOK {
		t.Fatalf("retry = %d", rec.Code)
	}
	if h := r.history(); rec2seq(h) != "1:user,2:assistant" || h[1]["content"] != "første forsøg" {
		t.Fatalf("history = %v", h)
	}
}

// The claim is per turn, not per conversation: another turn in the same
// conversation runs while one is waiting on the model.
func TestAnotherTurnInTheSameConversationIsNotHeldBack(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	started, release := make(chan struct{}), make(chan struct{})
	blockFirstReply(r, started, release)
	first := runTurnAsync(r, turnUserID, chatBody("Først"))
	<-started
	if rec := r.turn(convPhoneToken, convTestID, turnUserID2, chatBody("Imens")); rec.Code != http.StatusOK {
		t.Fatalf("other turn = %d %s", rec.Code, rec.Body.String())
	}
	close(release)
	<-first
	if got := rec2seq(r.history()); got != "1:user,2:user,3:assistant,4:assistant" {
		t.Fatalf("history = %s", got)
	}
}

// holdFirstAt holds the first attempt that reaches step until release is
// closed, and reports when it got there.
func holdFirstAt(t *testing.T, step string, reached chan<- struct{}, release chan struct{}) {
	var once, closeOnce sync.Once
	conversationTurnStage = func(s string) {
		if s != step {
			return
		}
		held := false
		once.Do(func() { held = true })
		if held {
			close(reached)
			<-release
		}
	}
	t.Cleanup(func() {
		closeOnce.Do(func() { defer func() { _ = recover() }(); close(release) })
		conversationTurnStage = nil
	})
}

// The claim is taken before the lookup: an attempt held right before its
// lookup already blocks an overlapping one, so no stale lookup can start a
// second model call, wherever after the hook a misplaced claim would go.
func TestClaimCoversTheLookup(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	reached, release := make(chan struct{}), make(chan struct{})
	holdFirstAt(t, "before-lookup", reached, release)
	body := chatBody("Hej")
	first := runTurnAsync(r, turnUserID, body)
	<-reached
	second := r.turn(convPhoneToken, convTestID, turnUserID, body)
	if second.Code != http.StatusConflict || !strings.Contains(second.Body.String(), conversationTurnInProgress) || r.modelCalls.Load() != 0 {
		t.Fatalf("attempt before the first one's lookup = %d %s, model calls %d", second.Code, second.Body.String(), r.modelCalls.Load())
	}
	close(release)
	if rec := <-first; rec.Code != http.StatusOK {
		t.Fatalf("first = %d", rec.Code)
	}
	if got := rec2seq(r.history()); got != "1:user,2:assistant" || r.modelCalls.Load() != 1 {
		t.Fatalf("history %s, model calls %d", got, r.modelCalls.Load())
	}
}

// The claim lasts past the reply append: an attempt held after its append
// still blocks an overlapping one (turn_in_progress, not already_recorded),
// so a claim released anywhere before that point is caught.
func TestClaimCoversTheReplyAppend(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	reached, release := make(chan struct{}), make(chan struct{})
	holdFirstAt(t, "after-reply-append", reached, release)
	body := chatBody("Hej")
	first := runTurnAsync(r, turnUserID, body)
	<-reached
	second := r.turn(convPhoneToken, convTestID, turnUserID, body)
	if second.Code != http.StatusConflict || !strings.Contains(second.Body.String(), conversationTurnInProgress) || r.modelCalls.Load() != 1 {
		t.Fatalf("attempt after the first one's append = %d %s, model calls %d", second.Code, second.Body.String(), r.modelCalls.Load())
	}
	close(release)
	<-first
	if got := rec2seq(r.history()); got != "1:user,2:assistant" || r.modelCalls.Load() != 1 {
		t.Fatalf("history %s, model calls %d", got, r.modelCalls.Load())
	}
}

// Close during a model call (ChatGPT P2.2b on #2603): the store stays owned
// until the turn is over. While Close waits, new turns are refused before the
// model, a second Open of the directory is refused, and the turn in progress
// still records its reply; only then is the directory free.
func TestCloseWaitsForTheTurnInProgress(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	started, release := make(chan struct{}), make(chan struct{})
	blockFirstReply(r, started, release)
	first := runTurnAsync(r, turnUserID, chatBody("Hej"))
	<-started

	closed := make(chan error, 1)
	go func() { closed <- r.conv.Close() }()
	// Wait until Close has begun: a new turn is then refused before the model.
	deadline := time.Now().Add(5 * time.Second)
	for i := 0; ; i++ {
		id := fmt.Sprintf("22222222-2222-4222-8222-%012d", i) // a new turn each time
		rec := r.turn(convPhoneToken, convTestID, id, chatBody("Imens"))
		if rec.Code == http.StatusServiceUnavailable {
			break
		}
		if rec.Code != http.StatusOK || time.Now().After(deadline) {
			t.Fatalf("turn while closing = %d %s", rec.Code, rec.Body.String())
		}
		time.Sleep(time.Millisecond) // Close had not begun yet; that turn ran normally
	}
	callsWhileClosing := r.modelCalls.Load()

	dir := filepath.Join(r.dir, "conversations")
	if _, err := conversations.Open(dir); !errors.Is(err, conversations.ErrStoreInUse) {
		t.Fatalf("Open while a turn is in progress = %v", err)
	}
	select {
	case err := <-closed:
		t.Fatalf("Close returned during the model call: %v", err)
	default:
	}

	close(release)
	if rec := <-first; rec.Code != http.StatusOK {
		t.Fatalf("turn in progress = %d", rec.Code)
	}
	if err := <-closed; err != nil {
		t.Fatalf("Close = %v", err)
	}
	if r.modelCalls.Load() != callsWhileClosing {
		t.Fatalf("a turn refused while closing reached the model")
	}
	reopened, err := conversations.Open(dir)
	if err != nil {
		t.Fatalf("Open after Close = %v", err)
	}
	t.Cleanup(func() { _ = reopened.Close() })
	m, ok, err := reopened.MessageByClientID(convTestID, conversationReplyClientID(turnUserID))
	if err != nil || !ok || m.Content != "første forsøg" {
		t.Fatalf("the reply of the turn in progress was not recorded: %v %v %v", m, ok, err)
	}
}
