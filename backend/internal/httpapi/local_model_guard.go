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
	"errors"
	"io"
	"net/http"
	"strconv"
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

// truthy mirrors Python truthiness of a decoded JSON value (worker/app/local_model.py).
func truthy(v any) bool {
	switch t := v.(type) {
	case nil:
		return false
	case bool:
		return t
	case string:
		return t != ""
	case json.Number:
		f, err := strconv.ParseFloat(string(t), 64)
		return err != nil || f != 0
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

// numericSize accepts only an integer, as Python's type(size) is int does: a JSON
// number written 1.0 or 1e0 decodes to float in Python and is refused, so it is here.
func numericSize(v any) (float64, bool) {
	switch t := v.(type) {
	case json.Number:
		lit := string(t)
		if strings.HasPrefix(lit, "-") {
			lit = lit[1:]
		}
		if lit == "" || strings.ContainsAny(lit, ".eE") {
			return 0, false
		}
		f, err := strconv.ParseFloat(string(t), 64)
		return f, err == nil
	case int:
		return float64(t), true
	case int64:
		return float64(t), true
	}
	return 0, false
}

// One shared client for every proof (Codex review on #2546): a fresh transport per
// request would keep its idle keep-alive connections forever. No proxy from the
// environment and no redirects: the proof asks only the configured daemon.
var localModelProofClient = &http.Client{
	Timeout: localModelProofTTL,
	Transport: &http.Transport{
		Proxy:               nil,
		MaxIdleConnsPerHost: 4,
		IdleConnTimeout:     30 * time.Second,
	},
	CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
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
	resp, err := localModelProofClient.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, nil
	}
	raw, err := io.ReadAll(io.LimitReader(resp.Body, localModelProofMaxBytes+1))
	if err != nil {
		return nil, err
	}
	if len(raw) > localModelProofMaxBytes {
		return nil, errors.New("metadata exceeds the size bound")
	}
	if err := rejectDuplicateKeys(raw); err != nil {
		return nil, err
	}
	return decodeStrictJSON(bytes.NewReader(raw))
}

const localModelProofMaxBytes = 4 << 20

// rejectDuplicateKeys walks every object in raw and refuses a repeated key at any
// level (#2546 P2.3): readers disagree on which duplicate wins.
func rejectDuplicateKeys(raw []byte) error {
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var walk func() error
	walk = func() error {
		tok, err := dec.Token()
		if err != nil {
			return err
		}
		switch tok {
		case json.Delim('{'):
			seen := map[string]bool{}
			for dec.More() {
				k, err := dec.Token()
				if err != nil {
					return err
				}
				key, _ := k.(string)
				if seen[key] {
					return errors.New("duplicate key in metadata")
				}
				seen[key] = true
				if err := walk(); err != nil {
					return err
				}
			}
			_, err = dec.Token()
			return err
		case json.Delim('['):
			for dec.More() {
				if err := walk(); err != nil {
					return err
				}
			}
			_, err = dec.Token()
			return err
		}
		return nil
	}
	return walk()
}

// decodeStrictJSON decodes one JSON object with numbers kept literal and nothing
// after it, as Python's json.loads does.
func decodeStrictJSON(r io.Reader) (map[string]any, error) {
	dec := json.NewDecoder(r)
	dec.UseNumber()
	var out map[string]any
	if err := dec.Decode(&out); err != nil {
		return nil, err
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		return nil, errors.New("trailing data after JSON")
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
	model, perr := chatRequestModel(raw)
	if perr != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{
			"error":  "chat request is not one unambiguous JSON object; nothing was sent",
			"reason": "ambiguous_request",
		})
		return false
	}
	if reason, ok := s.admitEgress(r.Context()); !ok {
		writeJSON(w, http.StatusForbidden, map[string]string{
			"error":  "the Ollama egress lock is not verified; nothing was sent",
			"reason": "egress_lock_unverified",
			"detail": reason,
		})
		return false
	}
	if code := s.proveLocalModel(r.Context(), model); code != "" {
		writeJSON(w, http.StatusForbidden, map[string]string{
			"error":  "the model is not verified as local; nothing was sent",
			"reason": code,
		})
		return false
	}
	raw = chatBodyAtDispatch(r, raw) // U2-M1: memory is attached last, if it still may be
	r.Body = io.NopCloser(bytes.NewReader(raw))
	r.ContentLength = int64(len(raw))
	r.Header.Del("Content-Length")
	return true
}

// chatRequestModel returns the model of a chat body, refusing anything another
// JSON reader could read differently (#2546 review P1.3): not one object, trailing
// data, a duplicate key, a key that differs from "model" only in case (Go's
// encoding/json -- and so Ollama -- matches field names case-insensitively), or a
// non-string model. The verified model is then exactly the one Ollama will use.
func chatRequestModel(raw []byte) (string, error) {
	dec := json.NewDecoder(bytes.NewReader(raw))
	tok, err := dec.Token()
	if err != nil || tok != json.Delim('{') {
		return "", errors.New("not a JSON object")
	}
	seen := map[string]bool{}
	model, found := "", false
	for dec.More() {
		keyTok, err := dec.Token()
		if err != nil {
			return "", err
		}
		key, ok := keyTok.(string)
		if !ok || seen[key] {
			return "", errors.New("duplicate or invalid key")
		}
		seen[key] = true
		var value json.RawMessage
		if err := dec.Decode(&value); err != nil {
			return "", err
		}
		if strings.EqualFold(key, "model") {
			if key != "model" {
				return "", errors.New("model key in another case")
			}
			if err := json.Unmarshal(value, &model); err != nil {
				return "", errors.New("model is not a string")
			}
			found = true
		}
	}
	if tok, err := dec.Token(); err != nil || tok != json.Delim('}') {
		return "", errors.New("unterminated object")
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		return "", errors.New("trailing data")
	}
	if !found {
		return "", nil // proveLocalModel refuses an empty model as unverified
	}
	return model, nil
}
