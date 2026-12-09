package httpapi

// #2545: POST /api/v1/chat (and the Memory 4 path that injects private memory
// into it) forwards straight to Ollama's /api/chat with the whole conversation.
// A local Ollama daemon also runs Ollama Cloud models and forwards the prompt
// upstream, so "the Ollama URL is loopback" proves nothing about where the
// conversation goes. Before forwarding, the requested model must be PROVEN
// local by the same allowlist as worker/app/local_model.py:
//
//   - the name is not cloud-tagged (name:cloud, *-cloud);
//   - /api/tags lists it with details.format == "gguf", a positive size and
//     no non-empty remote* field;
//   - /api/show reports details.format == "gguf", a non-empty modelfile and
//     no non-empty remote* field.
//
// Anything else -- not installed, malformed, unreachable -- refuses with 403
// and sends nothing (fail closed). Only the model name leaves for the proof.

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"time"
)

const (
	localModelNotLocal     = "model_not_local"
	localModelNotInstalled = "model_not_installed"
	localModelUnverified   = "model_unverified"
	localModelCloudTagged  = "model_cloud_tagged"

	chatGuardMaxBody   = 64 << 20
	localModelProofTTL = 10 * time.Second
)

func isCloudTaggedModel(model string) bool {
	lowered := strings.ToLower(strings.TrimSpace(model))
	tag := ""
	if i := strings.LastIndex(lowered, ":"); i >= 0 {
		tag = lowered[i+1:]
	}
	return tag == "cloud" || strings.HasSuffix(tag, "-cloud") || strings.HasSuffix(lowered, "-cloud")
}

func canonicalModelName(model string) string {
	last := model
	if i := strings.LastIndex(model, "/"); i >= 0 {
		last = model[i+1:]
	}
	if strings.Contains(last, ":") {
		return model
	}
	return model + ":latest"
}

func looksLocalRecord(record map[string]any) bool {
	details, ok := record["details"].(map[string]any)
	if !ok || details["format"] != "gguf" {
		return false
	}
	for key, value := range record {
		if strings.HasPrefix(key, "remote") && truthy(value) {
			return false
		}
	}
	return true
}

func truthy(v any) bool {
	switch t := v.(type) {
	case nil:
		return false
	case bool:
		return t
	case string:
		return t != ""
	case float64:
		return t != 0
	case []any:
		return len(t) > 0
	case map[string]any:
		return len(t) > 0
	}
	return true
}

// assessLocalModel mirrors worker/app/local_model.py:assess. Empty string = proven local.
func assessLocalModel(model string, tags map[string]any, show map[string]any) string {
	if strings.TrimSpace(model) == "" {
		return localModelUnverified
	}
	if isCloudTaggedModel(model) {
		return localModelCloudTagged
	}
	models, ok := tags["models"].([]any)
	if tags == nil || !ok {
		return localModelUnverified
	}
	name := canonicalModelName(model)
	var entry map[string]any
	for _, m := range models {
		if rec, ok := m.(map[string]any); ok && rec["name"] == name {
			entry = rec
			break
		}
	}
	if entry == nil {
		return localModelNotInstalled
	}
	size, isNum := numericSize(entry["size"])
	if !looksLocalRecord(entry) || !isNum || size <= 0 || size != float64(int64(size)) {
		return localModelNotLocal
	}
	if show == nil {
		return localModelUnverified
	}
	if _, ok := show["details"].(map[string]any); !ok {
		return localModelUnverified
	}
	modelfile, _ := show["modelfile"].(string)
	if !looksLocalRecord(show) || modelfile == "" {
		return localModelNotLocal
	}
	return ""
}

func numericSize(v any) (float64, bool) {
	switch t := v.(type) {
	case float64:
		return t, true
	case int:
		return float64(t), true
	case int64:
		return float64(t), true
	}
	return 0, false
}

func (s *server) ollamaJSON(ctx context.Context, method, path string, body any) (map[string]any, error) {
	var reader io.Reader
	if body != nil {
		raw, err := json.Marshal(body)
		if err != nil {
			return nil, err
		}
		reader = bytes.NewReader(raw)
	}
	req, err := http.NewRequestWithContext(ctx, method, s.Ollama.BaseURL+path, reader)
	if err != nil {
		return nil, err
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if s.Ollama.AuthToken != "" {
		req.Header.Set("Authorization", "Bearer "+s.Ollama.AuthToken)
	}
	// No proxy from the environment and no redirects: the proof asks only the
	// configured daemon.
	client := &http.Client{
		Timeout:       localModelProofTTL,
		Transport:     &http.Transport{Proxy: nil},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, nil
	}
	var out map[string]any
	if err := json.NewDecoder(io.LimitReader(resp.Body, 4<<20)).Decode(&out); err != nil {
		return nil, err
	}
	return out, nil
}

// proveLocalModel returns "" when model is proven local, else the refusal code.
func (s *server) proveLocalModel(ctx context.Context, model string) string {
	if strings.TrimSpace(model) == "" {
		return localModelUnverified
	}
	if isCloudTaggedModel(model) {
		return localModelCloudTagged
	}
	tags, err := s.ollamaJSON(ctx, http.MethodGet, "/api/tags", nil)
	if err != nil || tags == nil {
		return localModelUnverified
	}
	if code := assessLocalModel(model, tags, nil); code != localModelUnverified {
		return code
	}
	show, err := s.ollamaJSON(ctx, http.MethodPost, "/api/show", map[string]string{"model": model})
	if err != nil || show == nil {
		return localModelUnverified
	}
	return assessLocalModel(model, tags, show)
}

// guardChatModel reads the chat body (bounded), proves its model local and
// restores the body for forwarding. false means the response is written.
func (s *server) guardChatModel(w http.ResponseWriter, r *http.Request) bool {
	raw, err := io.ReadAll(io.LimitReader(r.Body, chatGuardMaxBody+1))
	if err != nil {
		writeErr(w, http.StatusBadRequest, "chat request body could not be read")
		return false
	}
	if len(raw) > chatGuardMaxBody {
		writeErr(w, http.StatusRequestEntityTooLarge, "chat request body is too large")
		return false
	}
	var probe struct {
		Model string `json:"model"`
	}
	_ = json.Unmarshal(raw, &probe)
	if code := s.proveLocalModel(r.Context(), probe.Model); code != "" {
		writeJSON(w, http.StatusForbidden, map[string]string{
			"error":  "the model is not verified as local; nothing was sent",
			"reason": code,
		})
		return false
	}
	r.Body = io.NopCloser(bytes.NewReader(raw))
	r.ContentLength = int64(len(raw))
	r.Header.Del("Content-Length")
	return true
}
