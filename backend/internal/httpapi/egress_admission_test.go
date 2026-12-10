package httpapi

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"modelrig/internal/proxy"
)

// #2554: with KALIV_OLLAMA_EGRESS_LOCK=required the chat path forwards nothing
// unless the worker's admission says the firewall barrier is verified.

func egressChat(t *testing.T, worker http.HandlerFunc) (int, string, *fakeDaemon) {
	t.Helper()
	d := &fakeDaemon{tags: localTags("qwen3:8b"), show: localShow}
	ollama := d.server(t)
	s := &server{Deps: Deps{Ollama: proxy.New(ollama.URL, 2*time.Second)}}
	if worker != nil {
		w := httptest.NewServer(worker)
		t.Cleanup(w.Close)
		s.Worker = proxy.New(w.URL, 2*time.Second)
	}
	rec := httptest.NewRecorder()
	s.handleChat(rec, httptest.NewRequest(http.MethodPost, "/api/v1/chat", strings.NewReader(body("qwen3:8b"))))
	return rec.Code, rec.Body.String(), d
}

func admissionWorker(answer string, status int) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != egressAdmissionPath {
			http.NotFound(w, r)
			return
		}
		w.WriteHeader(status)
		_, _ = w.Write([]byte(answer))
	}
}

const admittedAnswer = `{"schema":"kaliv-ollama-egress-admission/v1","admitted":true,"mode":"required","reason":"ok"}`

func TestEgressLockOffForwardsWithoutAsking(t *testing.T) {
	t.Setenv(egressLockEnv, "")
	asked := false
	code, _, d := egressChat(t, func(w http.ResponseWriter, r *http.Request) { asked = true })
	if code != http.StatusOK || len(d.chats) != 1 || asked {
		t.Fatalf("off: code=%d chats=%d asked=%v", code, len(d.chats), asked)
	}
}

func TestEgressLockRequiredAdmittedForwards(t *testing.T) {
	t.Setenv(egressLockEnv, "required")
	code, out, d := egressChat(t, admissionWorker(admittedAnswer, 200))
	if code != http.StatusOK || len(d.chats) != 1 {
		t.Fatalf("admitted: code=%d chats=%d body=%s", code, len(d.chats), out)
	}
}

func TestEgressLockRefusesAndSendsNothing(t *testing.T) {
	cases := map[string]struct {
		mode   string
		worker http.HandlerFunc
	}{
		"not admitted":       {"required", admissionWorker(`{"schema":"kaliv-ollama-egress-admission/v1","admitted":false,"mode":"required","reason":"attestation is stale"}`, 200)},
		"worker says off":    {"required", admissionWorker(`{"schema":"kaliv-ollama-egress-admission/v1","admitted":true,"mode":"off","reason":"x"}`, 200)},
		"wrong schema":       {"required", admissionWorker(`{"schema":"other","admitted":true,"mode":"required"}`, 200)},
		"worker error":       {"required", admissionWorker(`{}`, 500)},
		"not json":           {"required", admissionWorker(`nope`, 200)},
		"no worker":          {"required", nil},
		"invalid mode value": {"yes", admissionWorker(admittedAnswer, 200)},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			t.Setenv(egressLockEnv, c.mode)
			code, out, d := egressChat(t, c.worker)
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

func TestEgressLockUnreachableWorkerRefuses(t *testing.T) {
	t.Setenv(egressLockEnv, "required")
	d := &fakeDaemon{tags: localTags("qwen3:8b"), show: localShow}
	ollama := d.server(t)
	s := &server{Deps: Deps{Ollama: proxy.New(ollama.URL, 2*time.Second), Worker: proxy.New("http://127.0.0.1:1", time.Second)}}
	rec := httptest.NewRecorder()
	s.handleChat(rec, httptest.NewRequest(http.MethodPost, "/api/v1/chat", strings.NewReader(body("qwen3:8b"))))
	if rec.Code != http.StatusForbidden || len(d.chats) != 0 {
		t.Fatalf("unreachable worker: code=%d chats=%d", rec.Code, len(d.chats))
	}
}
