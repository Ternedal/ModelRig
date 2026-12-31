package httpapi

import (
	"bytes"
	"context"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"modelrig/internal/auth"
	"modelrig/internal/proxy"
	"modelrig/internal/store"
)

const (
	memory4AccessSecret = "KALIV MEMORY DATA: testprojekt Solsikke"
	memory4AccessChat   = `{"model":"qwen","messages":[{"role":"user","content":"Hvad hedder mit testprojekt?"}],"stream":false}`
)

// memory4AccessRig is the real route table (authMW included) in front of a fake
// worker and model that record what reached them.
type memory4AccessRig struct {
	st        *store.Store
	h         http.Handler
	mu        sync.Mutex
	reads     int
	prepares  int
	writes    int // committed
	models    []string
	onContext func()
	onProof   func() // the chat path asks Ollama whether the model is local
	onModel   func()
	onPrepare func()
	onCommit  func()
	commit    http.HandlerFunc // instead of the ordinary answer to a commit
	settle    http.HandlerFunc
	settles   int

	contextFails bool
	tickets      *atomic.Int32 // set: a ticket of its own for each turn
}

func newMemory4AccessRig(t *testing.T, grants ...string) *memory4AccessRig {
	t.Helper()
	t.Setenv(memory4ChatFlag, "1")
	t.Setenv(memory4ChatWriteFlag, "1")
	rig := &memory4AccessRig{}
	worker := workerWithNobodyChosen(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		sent, _ := io.ReadAll(r.Body)
		r.Body = io.NopCloser(bytes.NewReader(sent))
		run := func(count *int, hook func()) {
			rig.mu.Lock()
			*count++
			rig.mu.Unlock()
			if hook != nil {
				hook()
			}
		}
		switch r.URL.Path {
		case memory4ContextPath:
			run(&rig.reads, rig.onContext)
			if rig.contextFails {
				writeErr(w, http.StatusServiceUnavailable, "no")
				return
			}
			writeJSON(w, http.StatusOK, memory4ReceiptResponse(memory4AccessSecret, "local", 1, 1, []string{"m1"}))
		case memory4PrepareTurnPath:
			run(&rig.prepares, rig.onPrepare)
			ticket := "ticket-1"
			if rig.tickets != nil {
				ticket = fmt.Sprintf("ticket-%d", rig.tickets.Add(1))
			}
			writeJSON(w, http.StatusOK, map[string]any{"schema": memory4PreparedTurnSchema, "candidate_count": 1, "ticket": ticket})
		case memory4PrepareChangePath:
			manageSays(http.StatusOK, manageTicket)(w, r)
		case memory4CommitChangePath:
			manageSays(http.StatusOK, manageForgot)(w, r)
		case memory4CommitPreparedPath:
			run(&rig.writes, rig.onCommit)
			if rig.commit != nil {
				rig.commit(w, r)
				return
			}
			writeJSON(w, http.StatusOK, memory4ValidTurnWriteReceipt())
		case memory4SettlePreparedPath:
			run(&rig.settles, nil)
			rig.settle(w, r)
		default:
			t.Errorf("worker path %q", r.URL.Path)
		}
	}))
	t.Cleanup(worker.Close)
	model := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		if r.URL.Path == "/api/chat" {
			rig.mu.Lock()
			rig.models = append(rig.models, string(body))
			rig.mu.Unlock()
			if rig.onModel != nil {
				rig.onModel()
			}
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"message":{"role":"assistant","content":"Hej"},"done":true}`))
	}))
	t.Cleanup(model.Close)
	direct := memory4DirectServer(t, worker.URL, model.URL)
	proved, err := url.Parse(direct.Ollama.BaseURL)
	if err != nil {
		t.Fatal(err)
	}
	forward := httputil.NewSingleHostReverseProxy(proved)
	front := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/chat" && rig.onProof != nil {
			rig.onProof()
		}
		forward.ServeHTTP(w, r)
	}))
	t.Cleanup(front.Close)
	direct.Ollama = proxy.New(front.URL, 5*time.Second)
	rig.st = memory4TestStore(t, grants...)
	direct.Deps.Store = rig.st
	rig.h = New(direct.Deps)
	return rig
}

func (rig *memory4AccessRig) send(ctx context.Context) *httptest.ResponseRecorder {
	req := httptest.NewRequest(http.MethodPost, "/api/v1/chat", strings.NewReader(memory4AccessChat)).WithContext(ctx)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+memory4TestToken)
	rec := httptest.NewRecorder()
	rig.h.ServeHTTP(rec, req)
	return rec
}

func (rig *memory4AccessRig) chat(t *testing.T) {
	t.Helper()
	rec := rig.send(context.Background())
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), "Hej") {
		t.Fatalf("the chat itself must work: %d %s", rec.Code, rec.Body.String())
	}
	if strings.Contains(rec.Body.String(), "memory") {
		t.Fatalf("the answer mentions memory: %s", rec.Body.String())
	}
	if len(rig.models) != 1 {
		t.Fatalf("model calls: %d", len(rig.models))
	}
}

func TestMemory4GrantedDeviceReadsAndWrites(t *testing.T) {
	rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
	rig.chat(t)
	if rig.reads != 1 || rig.prepares != 1 || rig.writes != 1 || !strings.Contains(rig.models[0], "Solsikke") {
		t.Fatalf("reads=%d writes=%d model=%s", rig.reads, rig.writes, rig.models[0])
	}
}

// Default deny: no other grant opens memory, and the model gets the exact original request.
func TestMemory4UngrantedDeviceGetsTheOrdinaryChat(t *testing.T) {
	for _, grants := range [][]string{nil, {store.ConversationsGrant, "agent4:read"}, {"personal_memory ", "Personal_Memory"}} {
		rig := newMemory4AccessRig(t, grants...)
		rig.chat(t)
		if rig.reads != 0 || rig.prepares != 0 || rig.writes != 0 {
			t.Fatalf("%v: reads=%d writes=%d", grants, rig.reads, rig.writes)
		}
		if strings.TrimSpace(rig.models[0]) != memory4AccessChat {
			t.Fatalf("%v: the request was changed: %s", grants, rig.models[0])
		}
	}
}

// The grant is read when it is used: whatever ends it during the turn ends memory's part in it.
func TestMemory4AccessEndsDuringATurn(t *testing.T) {
	ends := map[string]func(*testing.T, *store.Store){
		"revoked": func(t *testing.T, st *store.Store) {
			if _, _, changed, err := st.SetPersonalMemoryGrant("memory4-device", false); err != nil || !changed {
				t.Errorf("revoke: %v %v", changed, err)
			}
		},
		"revoked and given again": func(t *testing.T, st *store.Store) {
			for _, on := range []bool{false, true} {
				if _, _, changed, err := st.SetPersonalMemoryGrant("memory4-device", on); err != nil || !changed {
					t.Errorf("%v: %v %v", on, changed, err)
				}
			}
		},
		"unpaired": func(t *testing.T, st *store.Store) {
			if ok, err := st.DeleteDevice("memory4-device"); err != nil || !ok {
				t.Errorf("unpair: %v %v", ok, err)
			}
		},
		"token rotated": func(t *testing.T, st *store.Store) {
			if _, ok, err := st.RotateToken("memory4-device", auth.Hash("another")); err != nil || !ok {
				t.Errorf("rotate: %v %v", ok, err)
			}
		},
	}
	// One step each: what the model may have seen, and how far the write may have come.
	steps := map[string]struct {
		at       func(*memory4AccessRig, func())
		told     bool // the worker was given the finished turn
		attached bool
	}{
		"while the context is fetched": {at: func(rig *memory4AccessRig, f func()) { rig.onContext = f }},
		"while the context fails": {at: func(rig *memory4AccessRig, f func()) {
			rig.onContext, rig.contextFails = f, true
		}},
		"while the model is proved local": {at: func(rig *memory4AccessRig, f func()) { rig.onProof = f }},
		"while the model answers":         {at: func(rig *memory4AccessRig, f func()) { rig.onModel = f }, attached: true},
		"while the turn is read for memories": {
			at: func(rig *memory4AccessRig, f func()) { rig.onPrepare = f }, attached: true, told: true,
		},
	}
	for name, end := range ends {
		for when, step := range steps {
			t.Run(name+" "+when, func(t *testing.T) {
				rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
				var once sync.Once
				step.at(rig, func() { once.Do(func() { end(t, rig.st) }) })
				rig.chat(t)
				if got := strings.Contains(rig.models[0], "Solsikke"); got != step.attached || rig.reads != 1 {
					t.Fatalf("attached=%v reads=%d model=%s", got, rig.reads, rig.models[0])
				}
				if !step.attached && strings.TrimSpace(rig.models[0]) != memory4AccessChat {
					t.Fatalf("not the original request: %s", rig.models[0])
				}
				if rig.writes != 0 || (rig.prepares == 1) != step.told {
					t.Fatalf("prepares=%d writes=%d", rig.prepares, rig.writes)
				}
				if name == "revoked and given again" { // the next turn is under the new grant
					rig.contextFails = false
					if rig.send(context.Background()); rig.writes != 1 || !strings.Contains(rig.models[1], "Solsikke") {
						t.Fatalf("the next turn: writes=%d model=%s", rig.writes, rig.models[1])
					}
				}
			})
		}
	}
}

// Without a revocation a failed context is still the honest error it was.
func TestMemory4FailedContextIsAnErrorForAGrantedDevice(t *testing.T) {
	rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
	rig.contextFails = true
	if rec := rig.send(context.Background()); rec.Code != http.StatusServiceUnavailable || len(rig.models) != 0 {
		t.Fatalf("%d models=%d", rec.Code, len(rig.models))
	}
}

// The write's boundary: ending the access waits for a commit under way, also when the
// client has gone, so nothing is stored after a revocation has returned.
func TestMemory4RevocationWaitsForACommitUnderWay(t *testing.T) {
	for _, clientLeaves := range []bool{false, true} {
		rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
		ctx, cancel := context.WithCancel(context.Background())
		defer cancel()
		revoked := make(chan struct{})
		rig.onCommit = func() {
			if clientLeaves {
				cancel()
			}
			go func() {
				if _, _, _, err := rig.st.SetPersonalMemoryGrant("memory4-device", false); err != nil {
					t.Errorf("revoke: %v", err)
				}
				close(revoked)
			}()
			select {
			case <-revoked:
				t.Errorf("client leaves=%v: revoked while the turn was being stored", clientLeaves)
			case <-time.After(150 * time.Millisecond):
			}
		}
		rig.send(ctx)
		select {
		case <-revoked:
		case <-time.After(5 * time.Second):
			t.Fatal("the revocation never came through")
		}
		if rig.writes != 1 {
			t.Fatalf("writes=%d", rig.writes)
		}
		rig.onCommit = nil
		rig.send(context.Background())
		if rig.writes != 1 || rig.reads != 1 {
			t.Fatalf("after the revocation: reads=%d writes=%d", rig.reads, rig.writes)
		}
	}
}

// P2.1b on 9d65fa21: that the backend stopped waiting for a commit proves nothing about it.
// Only the worker's own word that the commit is over lets a revocation succeed.
func TestMemory4RevocationNeedsTheWorkersWordAfterAnUnknownCommit(t *testing.T) {
	old := []time.Duration{memory4CommitTimeout, memory4SettleTimeout, memory4SettlePause}
	memory4CommitTimeout, memory4SettleTimeout, memory4SettlePause = 50*time.Millisecond, 50*time.Millisecond, 5*time.Millisecond
	t.Cleanup(func() { memory4CommitTimeout, memory4SettleTimeout, memory4SettlePause = old[0], old[1], old[2] })
	drop := func(w http.ResponseWriter, _ *http.Request) {
		conn, _, err := w.(http.Hijacker).Hijack()
		if err == nil {
			_ = conn.Close()
		}
	}
	const settled = `{"schema":"kaliv-memory-settled-turn/v1","ticket":"ticket-1"}`
	answer := func(code int, body string) http.HandlerFunc {
		return func(w http.ResponseWriter, _ *http.Request) {
			w.WriteHeader(code)
			_, _ = io.WriteString(w, body)
		}
	}
	hang := func(_ http.ResponseWriter, r *http.Request) { <-r.Context().Done() }
	commits := map[string]http.HandlerFunc{
		"no answer in time": hang, "the connection breaks": drop, "refused": answer(503, "{}"), "redirected": answer(307, ""),
	}
	noWord := map[string]http.HandlerFunc{
		"no answer in time": hang, "the connection breaks": drop, "refused": answer(503, settled),
		"no such route": answer(404, "{}"), "another ticket": answer(200, strings.Replace(settled, "ticket-1", "ticket-2", 1)),
		"another schema": answer(200, strings.Replace(settled, "v1", "v2", 1)), "nothing": answer(200, "{}"),
	}
	for how, commit := range commits {
		for word, notYet := range noWord {
			if how != word && how != "no answer in time" && word != "no answer in time" {
				continue // each once is enough
			}
			t.Run(how+", then "+word, func(t *testing.T) {
				rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
				over := make(chan struct{})
				rig.commit = commit
				rig.settle = func(w http.ResponseWriter, r *http.Request) {
					select {
					case <-over:
						_, _ = io.WriteString(w, settled)
					default:
						notYet(w, r)
					}
				}
				rig.send(context.Background()) // the chat itself is not held up
				revoked := make(chan error, 1)
				go func() { _, _, _, err := rig.st.SetPersonalMemoryGrant("memory4-device", false); revoked <- err }()
				select {
				case err := <-revoked:
					t.Fatalf("answered (%v) while the commit may still be stored", err)
				case <-time.After(250 * time.Millisecond):
				}
				if rig.st.Devices()[0].HasGrant(store.PersonalMemoryGrant) {
					t.Fatal("the grant itself is gone at once")
				}
				close(over)
				select {
				case err := <-revoked:
					if err != nil {
						t.Fatal(err)
					}
				case <-time.After(10 * time.Second):
					t.Fatal("the revocation never came through")
				}
				rig.mu.Lock()
				defer rig.mu.Unlock()
				if rig.writes != 1 || rig.settles < 2 {
					t.Fatalf("writes=%d settles=%d", rig.writes, rig.settles)
				}
			})
		}
	}
}

// What the person ending the access is told while a write is not known to have ended.
func TestMemory4UnpairingAnswersHonestly(t *testing.T) {
	st := memory4TestStore(t, store.PersonalMemoryGrant)
	var ended func()
	st.WhilePersonalMemoryGranted(memory4TestDevice(), "ticket-1", func(e func()) { ended = e })
	was := store.MemoryUseWait
	store.MemoryUseWait = 30 * time.Millisecond
	t.Cleanup(func() { store.MemoryUseWait = was })
	s := &server{Deps: Deps{Store: st}}
	rec := httptest.NewRecorder()
	s.handleTokenRotate(rec, memory4Request("{}"))
	if rec.Code != http.StatusServiceUnavailable || !strings.Contains(rec.Body.String(), "not rotated") || strings.Contains(rec.Body.String(), `"token"`) {
		t.Fatalf("rotate: %d %s", rec.Code, rec.Body)
	}
	unpair := func() *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodDelete, "/", nil)
		req.SetPathValue("id", "memory4-device")
		rec := httptest.NewRecorder()
		s.handleDeviceRevoke(rec, req)
		return rec
	}
	for range 2 {
		if rec := unpair(); rec.Code != http.StatusServiceUnavailable || !strings.Contains(rec.Body.String(), "is unpaired, but") {
			t.Fatalf("unpair: %d %s", rec.Code, rec.Body)
		}
	}
	ended()
	if rec := unpair(); rec.Code != http.StatusNotFound {
		t.Fatalf("settled: %d %s", rec.Code, rec.Body)
	}
}

// A backend that restarted during a commit still asks the worker before a device is let go.
func TestMemory4UnpairingAsksAboutWritesFromBeforeARestart(t *testing.T) {
	path := filepath.Join(t.TempDir(), "state.json")
	before, err := store.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	if err := before.AddDevice(store.Device{ID: "d", TokenHash: "h", Grants: []string{store.PersonalMemoryGrant}}); err != nil {
		t.Fatal(err)
	}
	before.WhilePersonalMemoryGranted(store.Device{ID: "d", TokenHash: "h"}, "ticket-1", func(func()) {}) // and the process ends here
	st, err := store.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	var asked atomic.Value
	worker := workerWithNobodyChosen(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		asked.Store(r.URL.Path + " " + string(body))
		writeJSON(w, http.StatusOK, map[string]string{"schema": memory4SettledTurnSchema, "ticket": "ticket-1"})
	}))
	defer worker.Close()
	req := httptest.NewRequest(http.MethodDelete, "/", nil)
	req.SetPathValue("id", "d")
	rec := httptest.NewRecorder()
	(&server{Deps: Deps{Store: st, Worker: proxy.New(worker.URL, time.Second)}}).handleDeviceRevoke(rec, req)
	if got, _ := asked.Load().(string); rec.Code != http.StatusOK || got != memory4SettlePreparedPath+` {"ticket":"ticket-1"}` {
		t.Fatalf("%d %s, asked %q", rec.Code, rec.Body, got)
	}
}

func TestMemory4AccessFailsClosed(t *testing.T) {
	st := memory4TestStore(t, store.PersonalMemoryGrant)
	bare := httptest.NewRequest(http.MethodPost, "/api/v1/chat", nil)
	if (&server{Deps: Deps{Store: st}}).memory4Allowed(bare) {
		t.Fatal("no authenticated device")
	}
	if (&server{}).memory4Allowed(memory4Request("{}")) {
		t.Fatal("no device store")
	}
	if !(&server{Deps: Deps{Store: st}}).memory4Allowed(memory4Request("{}")) {
		t.Fatal("control: the granted device")
	}
}
