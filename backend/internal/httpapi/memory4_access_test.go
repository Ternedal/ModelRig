package httpapi

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"strings"
	"sync"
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

	contextFails bool
}

func newMemory4AccessRig(t *testing.T, grants ...string) *memory4AccessRig {
	t.Helper()
	t.Setenv(memory4ChatFlag, "1")
	t.Setenv(memory4ChatWriteFlag, "1")
	rig := &memory4AccessRig{}
	worker := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.Copy(io.Discard, r.Body)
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
			writeJSON(w, http.StatusOK, map[string]any{"schema": memory4PreparedTurnSchema, "candidate_count": 1, "ticket": "ticket-1"})
		case memory4CommitPreparedPath:
			run(&rig.writes, rig.onCommit)
			writeJSON(w, http.StatusOK, memory4ValidTurnWriteReceipt())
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
