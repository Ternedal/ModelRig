package httpapi

// Actor-bound tool confirmations (P0 #2265, slice 1).
//
// The worker has no authentication of its own: it is loopback-only, so any local
// process can call /tools/confirm directly, and a confirmation was not bound to
// the device that received the proposal. In "bound" mode the backend mints a
// short-lived HMAC grant after authMW has attached the paired device, bound to
// device, action, request id, method, worker path, raw query and body digest.
// The worker verifies it independently (worker/app/tool_actor.py), records the
// proposing device on the pending confirmation, and refuses an approval from
// any other device. The client never sees or sends the grant: the proxy does
// not forward client headers, it only adds the internal ones given here.
//
// "legacy" (the default) is exactly the previous route, so nothing changes until
// the mode is switched on — after independent security review (#2265).

import (
	"bytes"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"strings"
	"time"
)

const (
	toolActorModeEnv         = "KALIV_TOOL_ACTOR_MODE"
	toolActorSecretEnv       = "KALIV_TOOL_ACTOR_SECRET"
	toolActorGrantHeader     = "X-Kaliv-Tool-Actor-Grant"
	toolActorGrantSchema     = "kaliv-tool-actor-grant/v1"
	toolActorGrantTTL        = 30 * time.Second
	toolActorRequestMaxBytes = 2 << 20 // a chat turn carries its history
)

var errToolActorUnavailable = errors.New("tool actor grant secret is unavailable")

type toolActorGrantClaims struct {
	Schema     string `json:"schema"`
	Nonce      string `json:"nonce"`
	DeviceID   string `json:"device_id"`
	Action     string `json:"action"`
	RequestID  string `json:"request_id"`
	Method     string `json:"method"`
	Path       string `json:"path"`
	Query      string `json:"query"`
	BodySHA256 string `json:"body_sha256"`
	IssuedAt   int64  `json:"issued_at"`
	ExpiresAt  int64  `json:"expires_at"`
}

// toolActorMode is "legacy" (default, unchanged behaviour) or "bound".
func toolActorMode() (string, error) {
	raw := os.Getenv(toolActorModeEnv)
	if raw == "" {
		return "legacy", nil
	}
	if strings.TrimSpace(raw) != raw || (raw != "legacy" && raw != "bound") {
		return "", fmt.Errorf("%s must be legacy or bound", toolActorModeEnv)
	}
	return raw, nil
}

func toolActorSecret() ([]byte, error) {
	secret := []byte(os.Getenv(toolActorSecretEnv))
	if len(secret) < 32 || len(secret) > 4_096 {
		return nil, errToolActorUnavailable
	}
	return secret, nil
}

// toolActorAction maps a worker path to the action a grant may authorize.
func toolActorAction(path string) (string, bool) {
	switch path {
	case "/tools/chat", "/tools/chat/stream":
		return "propose", true
	case "/tools/confirm/chat":
		return "confirm", true
	}
	return "", false
}

func bindToolActorRequestBody(r *http.Request) (string, error) {
	if r.Body == nil {
		digest := sha256.Sum256(nil)
		return hex.EncodeToString(digest[:]), nil
	}
	raw, err := io.ReadAll(io.LimitReader(r.Body, toolActorRequestMaxBytes+1))
	if err != nil {
		return "", fmt.Errorf("tool request body: %w", err)
	}
	if len(raw) > toolActorRequestMaxBytes {
		return "", fmt.Errorf("tool request body exceeds %d bytes", toolActorRequestMaxBytes)
	}
	r.Body = io.NopCloser(bytes.NewReader(raw))
	r.ContentLength = int64(len(raw))
	digest := sha256.Sum256(raw)
	return hex.EncodeToString(digest[:]), nil
}

func cleanToolActorText(name, value string, maximum int, allowEmpty bool) (string, error) {
	cleaned := strings.TrimSpace(value)
	if (!allowEmpty && cleaned == "") || cleaned != value || len(value) > maximum ||
		strings.ContainsAny(value, "\r\n\x00") {
		return "", fmt.Errorf("tool actor grant %s is invalid", name)
	}
	return cleaned, nil
}

func issueToolActorGrant(r *http.Request, workerPath, bodySHA256 string, now time.Time) (string, toolActorGrantClaims, error) {
	secret, err := toolActorSecret()
	if err != nil {
		return "", toolActorGrantClaims{}, err
	}
	action, ok := toolActorAction(workerPath)
	if !ok {
		return "", toolActorGrantClaims{}, fmt.Errorf("no tool actor action for %q", workerPath)
	}
	deviceID, ok := scheduleDeviceID(r)
	if !ok {
		return "", toolActorGrantClaims{}, errors.New("tool request is not bound to an authenticated device")
	}
	if deviceID, err = cleanToolActorText("device id", deviceID, 200, false); err != nil {
		return "", toolActorGrantClaims{}, err
	}
	requestID, err := cleanToolActorText("request id", r.Header.Get("X-Request-ID"), 200, false)
	if err != nil {
		return "", toolActorGrantClaims{}, err
	}
	query, err := cleanToolActorText("query", r.URL.RawQuery, 4_096, true)
	if err != nil {
		return "", toolActorGrantClaims{}, err
	}
	if len(bodySHA256) != sha256.Size*2 || bodySHA256 != strings.ToLower(bodySHA256) {
		return "", toolActorGrantClaims{}, errors.New("tool request body digest is invalid")
	}
	if _, err := hex.DecodeString(bodySHA256); err != nil {
		return "", toolActorGrantClaims{}, errors.New("tool request body digest is invalid")
	}
	nonce := make([]byte, 32)
	if _, err := rand.Read(nonce); err != nil {
		return "", toolActorGrantClaims{}, fmt.Errorf("tool actor grant nonce: %w", err)
	}
	claims := toolActorGrantClaims{
		Schema:     toolActorGrantSchema,
		Nonce:      base64.RawURLEncoding.EncodeToString(nonce),
		DeviceID:   deviceID,
		Action:     action,
		RequestID:  requestID,
		Method:     strings.ToUpper(strings.TrimSpace(r.Method)),
		Path:       workerPath,
		Query:      query,
		BodySHA256: bodySHA256,
		IssuedAt:   now.Unix(),
		ExpiresAt:  now.Add(toolActorGrantTTL).Unix(),
	}
	payload, err := json.Marshal(claims)
	if err != nil {
		return "", toolActorGrantClaims{}, fmt.Errorf("tool actor grant payload: %w", err)
	}
	payloadPart := base64.RawURLEncoding.EncodeToString(payload)
	return payloadPart + "." + toolActorSign(secret, payloadPart), claims, nil
}

func toolActorSign(secret []byte, payloadPart string) string {
	mac := hmac.New(sha256.New, secret)
	_, _ = mac.Write([]byte(toolActorGrantSchema))
	_, _ = mac.Write([]byte{0})
	_, _ = mac.Write([]byte(payloadPart))
	return base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
}

// forwardToolActor forwards a tool route. In bound mode it first binds the body
// and attaches a grant; anything it cannot do fails closed (503), never falls
// back to the unbound route.
func (s *server) forwardToolActor(w http.ResponseWriter, r *http.Request, workerPath string) {
	mode, err := toolActorMode()
	if err != nil {
		writeErr(w, http.StatusServiceUnavailable, err.Error())
		return
	}
	if mode == "legacy" {
		s.WorkerSlow.Forward(w, r, workerPath)
		return
	}
	if s.WorkerSlow == nil || !scheduleWorkerIsLoopback(s.WorkerSlow.BaseURL) {
		writeErr(w, http.StatusServiceUnavailable, "actor-bound tools require a loopback worker upstream")
		return
	}
	bodySHA256, err := bindToolActorRequestBody(r)
	if err != nil {
		writeErr(w, http.StatusRequestEntityTooLarge, "tool request body is invalid")
		return
	}
	grant, _, err := issueToolActorGrant(r, workerPath, bodySHA256, time.Now())
	if err != nil {
		writeErr(w, http.StatusServiceUnavailable, "tool actor authorization is unavailable")
		return
	}
	s.WorkerSlow.ForwardWithHeaders(w, r, workerPath, map[string]string{toolActorGrantHeader: grant})
}
