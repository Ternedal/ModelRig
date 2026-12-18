package httpapi

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"modelrig/internal/proxy"
)

// #2554: the chat path forwards nothing unless the worker's admission covers the
// backend's OWN Ollama endpoint, in the same mode.

type egressCase struct {
	backendMode string
	ollamaURL   string // "" = the fake daemon's own 127.0.0.1 URL
	worker      func(backendEndpoint string) (int, string)
	noWorker    bool
}

func runEgress(t *testing.T, c egressCase) (int, string, *fakeDaemon, []string) {
	t.Helper()
	t.Setenv(egressLockEnv, c.backendMode)
	d := &fakeDaemon{tags: localTags("qwen3:8b"), show: localShow}
	ollama := d.server(t)
	base := ollama.URL
	if c.ollamaURL != "" {
		base = c.ollamaURL
	}
	s := &server{Deps: Deps{Ollama: proxy.New(base, 2*time.Second)}}
	var asked []string
	if !c.noWorker {
		w := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path != egressAdmissionPath {
				http.NotFound(w, r)
				return
			}
			be := r.URL.Query().Get("backend_endpoint")
			asked = append(asked, be)
			status, answer := c.worker(be)
			w.WriteHeader(status)
			_, _ = w.Write([]byte(answer))
		}))
		t.Cleanup(w.Close)
		s.Worker = proxy.New(w.URL, 2*time.Second)
	}
	rec := httptest.NewRecorder()
	s.handleChat(rec, httptest.NewRequest(http.MethodPost, "/api/v1/chat", strings.NewReader(body("qwen3:8b"))))
	return rec.Code, rec.Body.String(), d, asked
}

// worker answers like the Python worker would for an endpoint it covers.
func coveringWorker(mode string, admitted bool, endpoint string) func(string) (int, string) {
	return func(be string) (int, string) {
		ep := endpoint
		if ep == "" {
			ep = canonicalOllamaEndpoint(be)
		}
		a := "false"
		if admitted {
			a = "true"
		}
		return 200, `{"schema":"kaliv-ollama-egress-admission/v2","admitted":` + a + `,"mode":"` + mode + `","reason":"r","endpoint":"` + ep + `"}`
	}
}

func TestCanonicalOllamaEndpointMirrorsPython(t *testing.T) {
	good := map[string]string{"http://127.0.0.1:11434": "http://127.0.0.1:11434", "http://127.0.0.1:11434/": "http://127.0.0.1:11434"}
	for in, want := range good {
		if got := canonicalOllamaEndpoint(in); got != want {
			t.Fatalf("%q -> %q, want %q", in, got, want)
		}
	}
	for _, in := range []string{"http://localhost:11434", "http://[::1]:11434", "http://127.0.0.1", "http://127.0.0.1:0",
		"http://127.0.0.1:65536", "https://127.0.0.1:11434", "http://127.0.0.1:11434/api", "http://u@127.0.0.1:11434",
		"http://127.0.0.1:011434", "http://10.0.0.5:11434", "http://127.0.0.1:11434?x=1", ""} {
		if got := canonicalOllamaEndpoint(in); got != "" {
			t.Fatalf("%q should be refused, got %q", in, got)
		}
	}
}

func TestEgressOffIsUnchangedAndAsksNothing(t *testing.T) {
	code, _, d, asked := runEgress(t, egressCase{backendMode: "off", worker: coveringWorker("required", false, "")})
	if code != http.StatusOK || len(d.chats) != 1 || len(asked) != 0 {
		t.Fatalf("off: code=%d chats=%d asked=%v (the off path must not call the worker)", code, len(d.chats), asked)
	}
}

func TestEgressRequiredAdmittedForSameEndpointForwards(t *testing.T) {
	code, out, d, asked := runEgress(t, egressCase{backendMode: "required", worker: coveringWorker("required", true, "")})
	if code != http.StatusOK || len(d.chats) != 1 {
		t.Fatalf("admitted: code=%d chats=%d body=%s", code, len(d.chats), out)
	}
	if len(asked) != 1 || canonicalOllamaEndpoint(asked[0]) == "" {
		t.Fatalf("the backend must pass its own endpoint: %v", asked)
	}
}

func TestEgressRefusesAndSendsNothing(t *testing.T) {
	cases := map[string]egressCase{
		"not admitted":                  {backendMode: "required", worker: coveringWorker("required", false, "")},
		"admission covers another port": {backendMode: "required", worker: coveringWorker("required", true, "http://127.0.0.1:1")},
		"admission names no endpoint": {backendMode: "required", worker: func(string) (int, string) {
			return 200, `{"schema":"kaliv-ollama-egress-admission/v2","admitted":true,"mode":"required"}`
		}},
		"backend required, worker off": {backendMode: "required", worker: coveringWorker("off", true, "")},
		"old schema": {backendMode: "required", worker: func(be string) (int, string) {
			return 200, `{"schema":"kaliv-ollama-egress-admission/v1","admitted":true,"mode":"required","endpoint":"` + canonicalOllamaEndpoint(be) + `"}`
		}},
		"worker error":                       {backendMode: "required", worker: func(string) (int, string) { return 500, `{}` }},
		"not json":                           {backendMode: "required", worker: func(string) (int, string) { return 200, `nope` }},
		"no worker":                          {backendMode: "required", noWorker: true},
		"invalid mode value":                 {backendMode: "yes", worker: coveringWorker("required", true, "")},
		"backend on localhost (not covered)": {backendMode: "required", ollamaURL: "http://localhost:1", worker: coveringWorker("required", true, "http://127.0.0.1:1")},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			code, out, d, _ := runEgress(t, c)
			if code != http.StatusForbidden || !strings.Contains(out, "egress_lock_unverified") {
				t.Fatalf("code=%d body=%s", code, out)
			}
			if len(d.chats) != 0 {
				t.Fatalf("a conversation reached Ollama: %v", d.chats)
			}
			if strings.Contains(out, "SECRET-HISTORY") {
				t.Fatalf("the refusal echoes the conversation: %s", out)
			}
		})
	}
}

func TestEgressRequiredRefusesUnreachableOrRemoteWorker(t *testing.T) {
	t.Setenv(egressLockEnv, "required")
	for name, workerURL := range map[string]string{"unreachable": "http://127.0.0.1:1", "not loopback": "http://10.0.0.5:8001"} {
		t.Run(name, func(t *testing.T) {
			d := &fakeDaemon{tags: localTags("qwen3:8b"), show: localShow}
			ollama := d.server(t)
			s := &server{Deps: Deps{Ollama: proxy.New(ollama.URL, 2*time.Second), Worker: proxy.New(workerURL, time.Second)}}
			rec := httptest.NewRecorder()
			s.handleChat(rec, httptest.NewRequest(http.MethodPost, "/api/v1/chat", strings.NewReader(body("qwen3:8b"))))
			if rec.Code != http.StatusForbidden || len(d.chats) != 0 {
				t.Fatalf("code=%d chats=%d", rec.Code, len(d.chats))
			}
		})
	}
}

// The same table as tests/worker_ollama_egress_lock.py reads: Go and Python must
// canonicalise every endpoint identically (#2554 review 6280463515).
func TestCanonicalOllamaEndpointSharedFixture(t *testing.T) {
	raw, err := os.ReadFile("../../../tests/fixtures/ollama_endpoint_cases.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		URL       string  `json:"url"`
		Canonical *string `json:"canonical"`
	}
	if err := json.Unmarshal(raw, &cases); err != nil || len(cases) == 0 {
		t.Fatalf("fixture: %v", err)
	}
	for _, c := range cases {
		want := ""
		if c.Canonical != nil {
			want = *c.Canonical
		}
		if got := canonicalOllamaEndpoint(c.URL); got != want {
			t.Fatalf("%q -> %q, want %q", c.URL, got, want)
		}
	}
}
