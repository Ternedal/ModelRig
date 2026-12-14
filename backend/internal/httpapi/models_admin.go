package httpapi

// Narrow request shapes for the Ollama management routes (#2545, condition 7
// in "Before activation" in docs/security/OLLAMA_EGRESS_LOCK.md).
//
// These routes are not inference, and the egress lock's admission does not
// gate them. The proxy used to forward the client's query string, body and
// three headers unchanged, so an authenticated client could put anything in a
// request that went to the daemon outside the admission. Each route now sends
// Ollama a request the backend built itself:
//
//	GET    /api/v1/models          ->  GET    /api/tags    no query, no body
//	GET    /api/v1/models/running  ->  GET    /api/ps      no query, no body
//	POST   /api/v1/models/pull     ->  POST   /api/pull    {"model":"<name>"}
//	DELETE /api/v1/models/delete   ->  DELETE /api/delete  {"model":"<name>"}
//
// (A GET route also matches HEAD; the method is forwarded as it came.)
//
// The only value a client chooses is one model name, and only on pull and
// delete. It must match managementModelName. Everything else is refused with
// 400 before anything is sent: a query string on any of the four routes, and on
// pull and delete a body that is not exactly one JSON object with the single
// key "model" holding a string.
//
// POST /api/v1/models/unload already builds its own requests from the daemon's
// own list (models_unload.go) and reads nothing from the client.
//
// What this does not do: it does not gate these routes on the egress lock. A
// pull is a download, and the model name is by its nature sent to the registry
// the name points at. The name is the remaining client-chosen value.

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"regexp"
	"time"
)

const (
	// A valid body is {"model":"<at most 100 characters>"}; anything near this
	// bound is not one.
	managementMaxBody = 4096

	managementUnexpectedQuery = "unexpected_query"
	managementInvalidBody     = "invalid_management_request"
	managementInvalidModel    = "invalid_model_name"
)

// managementModelName is the worker's grammar for the same two operations
// (worker/app/tools.py, _MODEL_NAME), so both ways into pull and delete accept
// the same names. TestManagementModelNameMatchesTheWorker pins the two together.
var managementModelName = regexp.MustCompile(`^[A-Za-z0-9._:/-]{1,100}$`)

func refuseManagement(w http.ResponseWriter, code int, reason, msg string) {
	writeJSON(w, code, map[string]string{"error": msg + "; nothing was sent", "reason": reason})
}

// managementQueryRefused answers 400 and reports true when the client sent a
// query string. None of the routes takes one, and the proxy would forward it.
func managementQueryRefused(w http.ResponseWriter, r *http.Request) bool {
	if r.URL.RawQuery == "" {
		return false
	}
	refuseManagement(w, http.StatusBadRequest, managementUnexpectedQuery, "this route takes no query string")
	return true
}

// managementRequest is what the proxy forwards for a management route: the
// client's method and context (a disconnect still cancels the upstream call)
// and nothing else of the client's. No query, no client headers, and as body
// only the bytes the backend built.
func managementRequest(r *http.Request, body []byte) (*http.Request, error) {
	var reader io.Reader
	if body != nil {
		reader = bytes.NewReader(body)
	}
	out, err := http.NewRequestWithContext(r.Context(), r.Method, "/", reader)
	if err != nil {
		return nil, err
	}
	if body != nil {
		out.Header.Set("Content-Type", "application/json")
	}
	return out, nil
}

// modelOnlyBody returns the model of a body that is exactly {"model": "<string>"}.
// It refuses everything else: not one object, another key, the key twice, the key
// in another case, a value that is not a JSON string, and trailing data.
func modelOnlyBody(raw []byte) (string, error) {
	dec := json.NewDecoder(bytes.NewReader(raw))
	if tok, err := dec.Token(); err != nil || tok != json.Delim('{') {
		return "", errors.New("not a JSON object")
	}
	model, found := "", false
	for dec.More() {
		keyTok, err := dec.Token()
		if err != nil {
			return "", err
		}
		if key, ok := keyTok.(string); !ok || key != "model" || found {
			return "", errors.New(`only the key "model" is accepted, once`)
		}
		var value json.RawMessage
		if err := dec.Decode(&value); err != nil {
			return "", err
		}
		// json.Unmarshal accepts null for a string and leaves it empty; a model
		// must be written as a string.
		if trimmed := bytes.TrimSpace(value); len(trimmed) == 0 || trimmed[0] != '"' {
			return "", errors.New("model is not a string")
		}
		if err := json.Unmarshal(value, &model); err != nil {
			return "", errors.New("model is not a string")
		}
		found = true
	}
	if tok, err := dec.Token(); err != nil || tok != json.Delim('}') {
		return "", errors.New("unterminated object")
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		return "", errors.New("trailing data")
	}
	if !found {
		return "", errors.New("model is missing")
	}
	return model, nil
}

// managementModelBody validates the client's body and returns the body to send
// instead: the validated name, encoded by the backend. The client's bytes are
// never forwarded.
func managementModelBody(w http.ResponseWriter, r *http.Request) ([]byte, bool) {
	raw, err := io.ReadAll(io.LimitReader(r.Body, managementMaxBody+1))
	if err != nil {
		refuseManagement(w, http.StatusBadRequest, managementInvalidBody, "the request body could not be read")
		return nil, false
	}
	if len(raw) > managementMaxBody {
		refuseManagement(w, http.StatusRequestEntityTooLarge, managementInvalidBody, "the request body is too large")
		return nil, false
	}
	model, err := modelOnlyBody(raw)
	if err != nil {
		refuseManagement(w, http.StatusBadRequest, managementInvalidBody, `the body must be one JSON object with the single key "model" holding a string`)
		return nil, false
	}
	if !managementModelName.MatchString(model) {
		refuseManagement(w, http.StatusBadRequest, managementInvalidModel, "the model name is not valid")
		return nil, false
	}
	body, err := json.Marshal(map[string]string{"model": model})
	if err != nil {
		refuseManagement(w, http.StatusInternalServerError, managementInvalidBody, "the request could not be built")
		return nil, false
	}
	return body, true
}

// forwardManagement sends the backend-built request for upstreamPath. timeout 0
// keeps the client's default.
func (s *server) forwardManagement(w http.ResponseWriter, r *http.Request, upstreamPath string, body []byte, timeout time.Duration) {
	if s.Ollama == nil {
		writeErr(w, http.StatusBadGateway, "no model server is configured")
		return
	}
	out, err := managementRequest(r, body)
	if err != nil {
		refuseManagement(w, http.StatusInternalServerError, managementInvalidBody, "the request could not be built")
		return
	}
	upstream := s.Ollama
	if timeout > 0 {
		upstream = upstream.WithTimeout(timeout)
	}
	upstream.Forward(w, out, upstreamPath)
}

// handleModels proxies Ollama's model list (GET /api/tags).
func (s *server) handleModels(w http.ResponseWriter, r *http.Request) {
	if managementQueryRefused(w, r) {
		return
	}
	s.forwardManagement(w, r, "/api/tags", nil, 0)
}

// handleModelsRunning proxies Ollama's list of currently loaded models
// (GET /api/ps) -- shows VRAM usage and expiry, for a "what's actually
// running right now" view distinct from "what's installed" (handleModels).
func (s *server) handleModelsRunning(w http.ResponseWriter, r *http.Request) {
	if managementQueryRefused(w, r) {
		return
	}
	s.forwardManagement(w, r, "/api/ps", nil, 0)
}

// handleModelsPull proxies a model download (POST /api/pull, body
// {"model":"<name>"}). Ollama streams NDJSON download progress
// ({"status","digest","total","completed"} lines); Forward() already
// flushes as bytes arrive, so progress reaches the client live, same as
// streaming chat.
func (s *server) handleModelsPull(w http.ResponseWriter, r *http.Request) {
	if managementQueryRefused(w, r) {
		return
	}
	body, ok := managementModelBody(w, r)
	if !ok {
		return
	}
	// A pull can legitimately run far past the chat timeout (a ~9 GB model on
	// a home line is 15+ minutes; http.Client.Timeout bounds the WHOLE
	// exchange incl. the streamed body). With the default timeout the stream
	// was cut mid-download and the phone -- which treated stream-end as done
	// -- showed "Færdig" for a model that was never installed (audit 1.58.36
	// #7). Two hours is a deliberate ceiling, not "no timeout": a wedged pull
	// still ends, and a client disconnect cancels via r.Context() before that.
	s.forwardManagement(w, r, "/api/pull", body, 2*time.Hour)
}

// handleModelsDelete proxies model removal (DELETE /api/delete, body
// {"model":"<name>"}). Irreversible on the Ollama side -- the client is
// expected to confirm with the user before calling this.
func (s *server) handleModelsDelete(w http.ResponseWriter, r *http.Request) {
	if managementQueryRefused(w, r) {
		return
	}
	body, ok := managementModelBody(w, r)
	if !ok {
		return
	}
	s.forwardManagement(w, r, "/api/delete", body, 0)
}
