package httpapi

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

const toolActorTestSecret = "p0-2265-tool-actor-grant-test-secret-0123456789"

// The same vector is pinned in tests/worker_tool_actor_binding.py: the HMAC domain
// (schema + NUL) and the unpadded base64url encoding must agree across languages.
func TestToolActorGrantCrossLanguageVector(t *testing.T) {
	got := toolActorSign([]byte("0123456789abcdef0123456789abcdef"),
		"eyJzY2hlbWEiOiJrYWxpdi10b29sLWFjdG9yLWdyYW50L3YxIn0")
	if got != "mSYCCFTLN-0x3FYKq3t6cQb0p9KzCUudV0tBW6XeJhc" {
		t.Fatalf("vector signature = %s", got)
	}
}

// decodeToolActorGrant is the test oracle: verify the signature and return the claims.
func decodeToolActorGrant(t *testing.T, token string) toolActorGrantClaims {
	t.Helper()
	parts := strings.Split(token, ".")
	if len(parts) != 2 {
		t.Fatalf("grant shape: %q", token)
	}
	if want := toolActorSign([]byte(toolActorTestSecret), parts[0]); !hmac.Equal([]byte(want), []byte(parts[1])) {
		t.Fatalf("grant signature does not verify")
	}
	raw, err := base64.RawURLEncoding.DecodeString(parts[0])
	if err != nil {
		t.Fatalf("payload: %v", err)
	}
	var claims toolActorGrantClaims
	if err := json.Unmarshal(raw, &claims); err != nil {
		t.Fatalf("claims: %v", err)
	}
	return claims
}

type seenWorkerRequest struct {
	grant, path, rid string
	body             []byte
}

func toolActorServer(t *testing.T) (http.Handler, func() seenWorkerRequest) {
	t.Helper()
	var mu sync.Mutex
	var seen seenWorkerRequest
	h := protectedMemoryHandler(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body := new(bytes.Buffer)
		_, _ = body.ReadFrom(r.Body)
		mu.Lock()
		seen = seenWorkerRequest{r.Header.Get(toolActorGrantHeader), r.URL.Path, r.Header.Get("X-Request-ID"), body.Bytes()}
		mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"status":"denied"}`))
	}))
	return h, func() seenWorkerRequest { mu.Lock(); defer mu.Unlock(); return seen }
}

func postTool(h http.Handler, path, body, spoof string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(http.MethodPost, path, strings.NewReader(body))
	req.Header.Set("Authorization", "Bearer "+testToken)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Request-ID", "req-tool-actor-001")
	if spoof != "" {
		req.Header.Set(toolActorGrantHeader, spoof)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func TestToolActorBoundModeMintsExactGrantPerRoute(t *testing.T) {
	t.Setenv(toolActorModeEnv, "bound")
	t.Setenv(toolActorSecretEnv, toolActorTestSecret)
	h, seen := toolActorServer(t)
	cases := []struct{ route, worker, action string }{
		{"/api/v1/tools/chat", "/tools/chat", "propose"},
		{"/api/v1/tools/chat/stream", "/tools/chat/stream", "propose"},
		{"/api/v1/tools/confirm", "/tools/confirm/chat", "confirm"},
	}
	for _, c := range cases {
		body := `{"confirmation_id":"c-1","decision":"approve","message":"hej"}`
		rec := postTool(h, c.route, body, "client-spoof-must-not-pass")
		if rec.Code != http.StatusOK {
			t.Fatalf("%s: got %d %s", c.route, rec.Code, rec.Body.String())
		}
		got := seen()
		if got.grant == "" || got.grant == "client-spoof-must-not-pass" {
			t.Fatalf("%s: the client-supplied grant reached the worker: %q", c.route, got.grant)
		}
		if got.path != c.worker || string(got.body) != body {
			t.Fatalf("%s: worker saw %s with body %q", c.route, got.path, got.body)
		}
		claims := decodeToolActorGrant(t, got.grant)
		digest := sha256.Sum256([]byte(body))
		if claims.DeviceID != "paired-device-1" || claims.Action != c.action || claims.Path != c.worker ||
			claims.Method != http.MethodPost || claims.RequestID != "req-tool-actor-001" ||
			claims.BodySHA256 != hex.EncodeToString(digest[:]) || claims.Schema != toolActorGrantSchema {
			t.Fatalf("%s: claims %+v", c.route, claims)
		}
		if claims.ExpiresAt-claims.IssuedAt != int64(toolActorGrantTTL/time.Second) {
			t.Fatalf("%s: TTL %d", c.route, claims.ExpiresAt-claims.IssuedAt)
		}
		if raw, _ := base64.RawURLEncoding.DecodeString(claims.Nonce); len(raw) != 32 {
			t.Fatalf("%s: nonce %q", c.route, claims.Nonce)
		}
	}
}

func TestToolActorNoncesAreFresh(t *testing.T) {
	t.Setenv(toolActorModeEnv, "bound")
	t.Setenv(toolActorSecretEnv, toolActorTestSecret)
	h, seen := toolActorServer(t)
	postTool(h, "/api/v1/tools/confirm", `{}`, "")
	first := decodeToolActorGrant(t, seen().grant)
	postTool(h, "/api/v1/tools/confirm", `{}`, "")
	second := decodeToolActorGrant(t, seen().grant)
	if first.Nonce == second.Nonce {
		t.Fatalf("two requests got the same nonce")
	}
}

func TestToolActorBoundModeFailsClosed(t *testing.T) {
	h, seen := toolActorServer(t)

	t.Setenv(toolActorModeEnv, "bound")
	t.Setenv(toolActorSecretEnv, "too-short")
	if rec := postTool(h, "/api/v1/tools/confirm", `{}`, ""); rec.Code != http.StatusServiceUnavailable {
		t.Fatalf("bound mode with a short secret got %d", rec.Code)
	}
	if seen().path != "" {
		t.Fatalf("a request reached the worker without a grant")
	}

	t.Setenv(toolActorModeEnv, "bund")
	if rec := postTool(h, "/api/v1/tools/chat", `{}`, ""); rec.Code != http.StatusServiceUnavailable {
		t.Fatalf("a malformed mode got %d, want fail-closed 503", rec.Code)
	}

	t.Setenv(toolActorModeEnv, "bound")
	t.Setenv(toolActorSecretEnv, toolActorTestSecret)
	big := `{"x":"` + strings.Repeat("a", toolActorRequestMaxBytes) + `"}`
	if rec := postTool(h, "/api/v1/tools/chat", big, ""); rec.Code != http.StatusRequestEntityTooLarge {
		t.Fatalf("an oversized body got %d", rec.Code)
	}
}

func TestToolActorBoundModeNeedsAnAuthenticatedDevice(t *testing.T) {
	t.Setenv(toolActorModeEnv, "bound")
	t.Setenv(toolActorSecretEnv, toolActorTestSecret)
	h, seen := toolActorServer(t)
	req := httptest.NewRequest(http.MethodPost, "/api/v1/tools/confirm", strings.NewReader(`{}`))
	req.Header.Set("Authorization", "Bearer revoked-or-unknown-token")
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != http.StatusUnauthorized {
		t.Fatalf("an unknown (or revoked) device token got %d", rec.Code)
	}
	if seen().path != "" {
		t.Fatalf("an unauthenticated request reached the worker")
	}
}

func TestToolActorLegacyModeIsUnchangedAndDropsSpoofedGrant(t *testing.T) {
	t.Setenv(toolActorModeEnv, "")
	h, seen := toolActorServer(t)
	for _, route := range []string{"/api/v1/tools/chat", "/api/v1/tools/chat/stream", "/api/v1/tools/confirm"} {
		if rec := postTool(h, route, `{"a":1}`, "client-spoof"); rec.Code != http.StatusOK {
			t.Fatalf("legacy %s got %d", route, rec.Code)
		}
		if got := seen(); got.grant != "" || string(got.body) != `{"a":1}` {
			t.Fatalf("legacy %s: worker saw grant %q body %q", route, got.grant, got.body)
		}
	}
}

func TestToolActorActionMapIsExact(t *testing.T) {
	for path, want := range map[string]string{
		"/tools/chat": "propose", "/tools/chat/stream": "propose", "/tools/confirm/chat": "confirm",
	} {
		if got, ok := toolActorAction(path); !ok || got != want {
			t.Fatalf("%s -> %q %v", path, got, ok)
		}
	}
	for _, path := range []string{"/tools/confirm", "/tools/propose", "/tools/chat/", "/tools/enabled"} {
		if _, ok := toolActorAction(path); ok {
			t.Fatalf("%s must not be grantable", path)
		}
	}
}
