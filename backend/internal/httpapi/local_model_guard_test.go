package httpapi

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"strings"
	"sync"
	"testing"
	"time"

	"modelrig/internal/proxy"
)

// localModelProofFront stands in front of a test's fake Ollama: it answers the
// #2545 proof (/api/tags, /api/show) with the given models as local gguf, and
// passes every other request through unchanged.
func localModelProofFront(t *testing.T, upstream string, models ...string) string {
	t.Helper()
	if len(models) == 0 {
		models = []string{"qwen", "x", "cloud-model"}
	}
	target, err := url.Parse(upstream)
	if err != nil {
		t.Fatalf("parse upstream: %v", err)
	}
	if h := target.Hostname(); h != "127.0.0.1" && h != "localhost" && h != "::1" {
		return upstream // a test that is about a non-loopback upstream keeps it
	}
	rp := httputil.NewSingleHostReverseProxy(target)
	front := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/tags":
			var list []map[string]any
			for _, m := range models {
				list = append(list, map[string]any{"name": canonicalModelName(m), "size": 1,
					"details": map[string]any{"format": "gguf"}})
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"models": list})
		case "/api/show":
			_ = json.NewEncoder(w).Encode(map[string]any{"details": map[string]any{"format": "gguf"},
				"modelfile": "FROM local"})
		default:
			rp.ServeHTTP(w, r)
		}
	}))
	t.Cleanup(front.Close)
	return front.URL
}

type fakeDaemon struct {
	mu     sync.Mutex
	tags   any
	show   any
	status int
	chats  []string
}

func (f *fakeDaemon) server(t *testing.T) *httptest.Server {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		f.mu.Lock()
		defer f.mu.Unlock()
		switch r.URL.Path {
		case "/api/tags":
			if f.status != 0 {
				w.WriteHeader(f.status)
				return
			}
			_ = json.NewEncoder(w).Encode(f.tags)
		case "/api/show":
			_ = json.NewEncoder(w).Encode(f.show)
		case "/api/chat":
			b, _ := io.ReadAll(r.Body)
			f.chats = append(f.chats, string(b))
			_, _ = w.Write([]byte(`{"message":{"content":"ok"},"done":true}`))
		}
	}))
	t.Cleanup(srv.Close)
	return srv
}

func localTags(names ...string) map[string]any {
	var list []any
	for _, n := range names {
		list = append(list, map[string]any{"name": n, "size": 123, "details": map[string]any{"format": "gguf"}})
	}
	return map[string]any{"models": list}
}

var localShow = map[string]any{"details": map[string]any{"format": "gguf"}, "modelfile": "FROM x"}

func chatThrough(t *testing.T, d *fakeDaemon, body string) (int, string) {
	t.Helper()
	srv := d.server(t)
	s := &server{Deps: Deps{Ollama: proxy.New(srv.URL, 2*time.Second)}}
	rec := httptest.NewRecorder()
	req := httptest.NewRequest(http.MethodPost, "/api/v1/chat", strings.NewReader(body))
	s.handleChat(rec, req)
	return rec.Code, rec.Body.String()
}

const historyBody = `{"model":%q,"messages":[{"role":"user","content":"SECRET-HISTORY"},{"role":"user","content":"now"}]}`

func body(model string) string { return strings.Replace(historyBody, "%q", `"`+model+`"`, 1) }

func TestLocalModelGuardForwardsAProvenLocalModel(t *testing.T) {
	d := &fakeDaemon{tags: localTags("qwen3:14b"), show: localShow}
	code, _ := chatThrough(t, d, body("qwen3:14b"))
	if code != 200 || len(d.chats) != 1 || !strings.Contains(d.chats[0], "SECRET-HISTORY") {
		t.Fatalf("a proven local model must get the chat unchanged: code=%d chats=%v", code, d.chats)
	}
}

func TestLocalModelGuardRefusesAndSendsNothing(t *testing.T) {
	cloudShow := map[string]any{"details": map[string]any{"format": "gguf"}} // measured: no remote_*, no modelfile
	cases := []struct {
		name, model string
		d           *fakeDaemon
		reason      string
	}{
		{"cloud tag", "gpt-oss:120b-cloud", &fakeDaemon{tags: localTags("gpt-oss:120b-cloud"), show: localShow}, localModelCloudTagged},
		{"name:cloud", "kimi:cloud", &fakeDaemon{tags: localTags("kimi:cloud"), show: localShow}, localModelCloudTagged},
		{"case-varied cloud tag", "Kimi-K2:Thinking-CLOUD", &fakeDaemon{tags: localTags("Kimi-K2:Thinking-CLOUD"), show: localShow}, localModelCloudTagged},
		{"not installed", "qwen3:14b", &fakeDaemon{tags: localTags("other:1b"), show: localShow}, localModelNotInstalled},
		{"show without modelfile (cloud as measured)", "deep:671b", &fakeDaemon{tags: localTags("deep:671b"), show: cloudShow}, localModelNotLocal},
		{"remote field in show", "m:1", &fakeDaemon{tags: localTags("m:1"), show: map[string]any{"details": map[string]any{"format": "gguf"}, "modelfile": "x", "remote_host": "https://ollama.com"}}, localModelNotLocal},
		{"remote field in tags", "m:1", &fakeDaemon{tags: map[string]any{"models": []any{map[string]any{"name": "m:1", "size": 1, "details": map[string]any{"format": "gguf"}, "remote_model": "m"}}}, show: localShow}, localModelNotLocal},
		{"zero size", "m:1", &fakeDaemon{tags: map[string]any{"models": []any{map[string]any{"name": "m:1", "size": 0, "details": map[string]any{"format": "gguf"}}}}, show: localShow}, localModelNotLocal},
		{"not gguf", "m:1", &fakeDaemon{tags: map[string]any{"models": []any{map[string]any{"name": "m:1", "size": 5, "details": map[string]any{"format": "safetensors"}}}}, show: localShow}, localModelNotLocal},
		{"malformed tags", "m:1", &fakeDaemon{tags: []any{"x"}, show: localShow}, localModelUnverified},
		{"tags error", "m:1", &fakeDaemon{status: 500}, localModelUnverified},
		{"empty model", "", &fakeDaemon{tags: localTags(":latest"), show: localShow}, localModelUnverified},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			code, out := chatThrough(t, c.d, body(c.model))
			if code != http.StatusForbidden || !strings.Contains(out, c.reason) {
				t.Fatalf("want 403 %s, got %d %s", c.reason, code, out)
			}
			if len(c.d.chats) != 0 {
				t.Fatalf("history reached the daemon: %v", c.d.chats)
			}
		})
	}
}

func TestLocalModelGuardRefusesWhenDaemonIsDown(t *testing.T) {
	s := &server{Deps: Deps{Ollama: proxy.New("http://127.0.0.1:1", time.Second)}}
	rec := httptest.NewRecorder()
	s.handleChat(rec, httptest.NewRequest(http.MethodPost, "/api/v1/chat", strings.NewReader(body("qwen3:14b"))))
	if rec.Code != http.StatusForbidden || !strings.Contains(rec.Body.String(), localModelUnverified) {
		t.Fatalf("an unreachable daemon must refuse: %d %s", rec.Code, rec.Body.String())
	}
}

func TestLocalModelAssessMirrorsWorkerRule(t *testing.T) {
	// Untagged name resolves to :latest exactly as Ollama lists it.
	if got := assessLocalModel("llama3", localTags("llama3:latest"), localShow); got != "" {
		t.Fatalf("llama3 -> llama3:latest should be local, got %q", got)
	}
	if got := assessLocalModel("llama3", localTags("llama3:latest"), nil); got != localModelUnverified {
		t.Fatalf("no /api/show is never a pass, got %q", got)
	}
}
