package httpapi

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"

	"modelrig/internal/auth"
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
	writes    int
	models    []string
	onContext func()
	onModel   func()
}

func newMemory4AccessRig(t *testing.T, grants ...string) *memory4AccessRig {
	t.Helper()
	t.Setenv(memory4ChatFlag, "1")
	t.Setenv(memory4ChatWriteFlag, "1")
	rig := &memory4AccessRig{}
	worker := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.Copy(io.Discard, r.Body)
		rig.mu.Lock()
		switch r.URL.Path {
		case memory4ContextPath:
			rig.reads++
		case memory4CompletedTurnWritePath:
			rig.writes++
		}
		rig.mu.Unlock()
		if r.URL.Path != memory4ContextPath {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		if rig.onContext != nil {
			rig.onContext()
		}
		writeJSON(w, http.StatusOK, memory4ReceiptResponse(memory4AccessSecret, "local", 1, 1, []string{"m1"}))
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
	rig.st = memory4TestStore(t, grants...)
	direct.Deps.Store = rig.st
	rig.h = New(direct.Deps)
	return rig
}

func (rig *memory4AccessRig) chat(t *testing.T) {
	t.Helper()
	req := httptest.NewRequest(http.MethodPost, "/api/v1/chat", strings.NewReader(memory4AccessChat))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+memory4TestToken)
	rec := httptest.NewRecorder()
	rig.h.ServeHTTP(rec, req)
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
	if rig.reads != 1 || rig.writes != 1 || !strings.Contains(rig.models[0], "Solsikke") {
		t.Fatalf("reads=%d writes=%d model=%s", rig.reads, rig.writes, rig.models[0])
	}
}

// Default deny: no other grant opens memory, and the model gets the exact original request.
func TestMemory4UngrantedDeviceGetsTheOrdinaryChat(t *testing.T) {
	for _, grants := range [][]string{nil, {store.ConversationsGrant, "agent4:read"}, {"personal_memory ", "Personal_Memory"}} {
		rig := newMemory4AccessRig(t, grants...)
		rig.chat(t)
		if rig.reads != 0 || rig.writes != 0 {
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
	for name, end := range ends {
		t.Run(name+" while the context is fetched", func(t *testing.T) {
			rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
			rig.onContext = func() { end(t, rig.st) }
			rig.chat(t)
			if rig.reads != 1 || strings.Contains(rig.models[0], "Solsikke") || rig.writes != 0 {
				t.Fatalf("reads=%d writes=%d model=%s", rig.reads, rig.writes, rig.models[0])
			}
		})
		t.Run(name+" while the model answers", func(t *testing.T) {
			rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
			rig.onModel = func() { end(t, rig.st) }
			rig.chat(t)
			if rig.writes != 0 {
				t.Fatalf("a turn was stored for a device without access: %d", rig.writes)
			}
		})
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
