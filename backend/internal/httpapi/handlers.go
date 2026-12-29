package httpapi

import (
	"encoding/json"
	"errors"
	"net"
	"net/http"
	"os"
	"strings"
	"time"

	"modelrig/internal/auth"
	"modelrig/internal/config"
	"modelrig/internal/pairing"
	"modelrig/internal/proxy"
	"modelrig/internal/store"
)

func (s *server) handleHealth(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, map[string]any{
		"status":  "ok",
		"service": "modelrig-server",
		"version": config.Version,
	})
}

// handlePairStart creates a single-use pairing code.
//
// Operator-side endpoint. Access rules:
//   - If MODELRIG_ADMIN_KEY is set, the X-Admin-Key header must match it.
//   - If it is unset, only a loopback caller may mint a code -- that is the
//     on-rig `-pair` CLI (which calls this on 127.0.0.1) or a local client.
//     A remote caller is refused, so no one on the tailnet/LAN can mint a
//     pairing code (and then claim a device token) without the admin key.
//
// The `modelrig-server -pair` CLI flag is the recommended way to mint a code.
func (s *server) handlePairStart(w http.ResponseWriter, r *http.Request) {
	if key := os.Getenv("MODELRIG_ADMIN_KEY"); key != "" {
		if r.Header.Get("X-Admin-Key") != key {
			writeErr(w, http.StatusUnauthorized, "admin key required")
			return
		}
	} else if !isLoopbackRemote(r) {
		writeErr(w, http.StatusForbidden,
			"pair/start requires a loopback caller or MODELRIG_ADMIN_KEY")
		return
	}
	code, err := pairing.Code()
	if err != nil {
		writeErr(w, http.StatusInternalServerError, "code generation failed")
		return
	}
	exp := time.Now().Add(s.Cfg.PairingTTL)
	if err := s.Store.PutPairing(store.Pairing{Code: code, ExpiresAt: exp}); err != nil {
		writeErr(w, http.StatusInternalServerError, "persist failed")
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"code":               code,
		"expires_at":         exp.Format(time.RFC3339),
		"expires_in_seconds": int(s.Cfg.PairingTTL.Seconds()),
	})
}

type claimReq struct {
	DeviceName string `json:"device_name"`
	Code       string `json:"code"`
}

// handlePairClaim exchanges a valid pairing code for a device token.
// The token is returned exactly once; the client is responsible for storing it.
func (s *server) handlePairClaim(w http.ResponseWriter, r *http.Request) {
	if !s.claimLimiter.allow(clientIP(r)) {
		writeErr(w, http.StatusTooManyRequests, "too many pairing attempts, slow down")
		return
	}
	var req claimReq
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<16)).Decode(&req); err != nil {
		writeErr(w, http.StatusBadRequest, "invalid json body")
		return
	}
	code := pairing.Normalize(req.Code)
	if len(code) != 9 { // XXXX-XXXX
		writeErr(w, http.StatusBadRequest, "invalid code format")
		return
	}
	p, ok, err := s.Store.TakePairing(code)
	if err != nil {
		writeErr(w, http.StatusServiceUnavailable, "pairing state could not be persisted")
		return
	}
	if !ok {
		writeErr(w, http.StatusUnauthorized, "unknown or already-used code")
		return
	}
	if time.Now().After(p.ExpiresAt) {
		writeErr(w, http.StatusUnauthorized, "code expired")
		return
	}

	name := strings.TrimSpace(req.DeviceName)
	if name == "" {
		name = "unnamed-device"
	}
	token, hash, err := auth.NewToken()
	if err != nil {
		writeErr(w, http.StatusInternalServerError, "token generation failed")
		return
	}
	id, err := auth.NewID()
	if err != nil {
		writeErr(w, http.StatusInternalServerError, "id generation failed")
		return
	}
	dv := store.Device{
		ID:        id,
		Name:      name,
		TokenHash: hash,
		CreatedAt: time.Now(),
		LastSeen:  time.Now(),
	}
	if err := s.Store.AddDevice(dv); err != nil {
		writeErr(w, http.StatusInternalServerError, "persist failed")
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"device_id":   id,
		"device_name": name,
		"token":       token,
	})
}

// handleDevicesList returns paired devices without exposing token hashes.
func (s *server) handleDevicesList(w http.ResponseWriter, r *http.Request) {
	devs := s.Store.Devices()
	out := make([]map[string]any, 0, len(devs))
	for _, d := range devs {
		out = append(out, map[string]any{
			"id":         d.ID,
			"name":       d.Name,
			"created_at": d.CreatedAt,
			"last_seen":  d.LastSeen,
		})
	}
	writeJSON(w, http.StatusOK, map[string]any{"devices": out})
}

// handleDeviceRevoke removes a device by ID. A revoked device's token stops
// working immediately (auth looks up live store on every request).
func (s *server) handleDeviceRevoke(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if id == "" {
		writeErr(w, http.StatusBadRequest, "missing device id")
		return
	}
	s.settleEarlierMemory4Writes(r, id)
	ok, err := s.Store.DeleteDevice(id)
	if errors.Is(err, store.ErrMemoryUseUnsettled) {
		writeErr(w, http.StatusServiceUnavailable, "device is unpaired, but a memory write from it is not known to have ended; try again")
		return
	}
	if err != nil {
		writeErr(w, http.StatusServiceUnavailable, "revocation could not be persisted")
		return
	}
	if !ok {
		writeErr(w, http.StatusNotFound, "device not found")
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"revoked": id})
}

func (s *server) handleStatus(w http.ResponseWriter, r *http.Request) {
	dv, _ := r.Context().Value(deviceKey).(store.Device)
	writeJSON(w, http.StatusOK, map[string]any{
		"version": config.Version,
		"device": map[string]any{
			"id":        dv.ID,
			"name":      dv.Name,
			"last_seen": dv.LastSeen,
		},
		"upstream": map[string]any{
			"ollama": s.Ollama.Reachable(),
			"worker": s.Worker.Reachable(),
		},
	})
}

// The Ollama management routes (models, running, pull, delete) live in
// models_admin.go: each sends a request the backend built itself.

// handleHealthFull proxies the worker's whole-chain health verdict. The worker
// does the aggregation (ASR device, TTS, tools state, disk, Ollama); the server
// just forwards it, authenticated, so a phone can ask "how is the rig?" in one
// call. Pass ?deep=true to include an embedding round trip.
func (s *server) handleHealthFull(w http.ResponseWriter, r *http.Request) {
	target := "/health/full"
	if r.URL.RawQuery != "" {
		target += "?" + r.URL.RawQuery
	}
	s.Worker.Forward(w, r, target)
}

// handleHealthDeep actively round-trips both upstreams: it lists Ollama models
// and asks the worker to embed a token (which itself calls Ollama). This proves
// the models actually respond, not just that the ports are open. Always HTTP 200;
// the `ok` field carries the verdict so scripts can branch on the body.
func (s *server) handleHealthDeep(w http.ResponseWriter, r *http.Request) {
	client := &http.Client{Timeout: 10 * time.Second}
	overall := true

	ollama := map[string]any{}
	{
		start := time.Now()
		ok := false
		req, _ := http.NewRequest(http.MethodGet, s.Ollama.BaseURL+"/api/tags", nil)
		if s.Ollama.AuthToken != "" {
			req.Header.Set("Authorization", "Bearer "+s.Ollama.AuthToken)
		}
		if resp, err := client.Do(req); err == nil {
			defer resp.Body.Close()
			if resp.StatusCode == http.StatusOK {
				var body struct {
					Models []struct {
						Name string `json:"name"`
					} `json:"models"`
				}
				if json.NewDecoder(resp.Body).Decode(&body) == nil {
					ok = true
					ollama["models"] = len(body.Models)
				}
			} else {
				ollama["status"] = resp.StatusCode
			}
		} else {
			ollama["error"] = proxy.Unreachable(err)
		}
		ollama["ok"] = ok
		ollama["latency_ms"] = time.Since(start).Milliseconds()
		overall = overall && ok
	}

	worker := map[string]any{}
	{
		start := time.Now()
		ok := false
		if resp, err := client.Get(s.Worker.BaseURL + "/health/deep"); err == nil {
			defer resp.Body.Close()
			var body map[string]any
			if json.NewDecoder(resp.Body).Decode(&body) == nil {
				if b, _ := body["ok"].(bool); b {
					ok = true
					if d, has := body["embed_dims"]; has {
						worker["embed_dims"] = d
					}
				} else if e, has := body["error"]; has {
					worker["error"] = e
				}
			}
		} else {
			worker["error"] = proxy.Unreachable(err)
		}
		worker["ok"] = ok
		worker["latency_ms"] = time.Since(start).Milliseconds()
		overall = overall && ok
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"ok":     overall,
		"checks": map[string]any{"ollama": ollama, "worker": worker},
	})
}

// handleTokenRotate re-issues the calling device's own token without re-pairing.
// The old token stops validating immediately (its hash is overwritten).
func (s *server) handleTokenRotate(w http.ResponseWriter, r *http.Request) {
	dv, _ := r.Context().Value(deviceKey).(store.Device)
	token, hash, err := auth.NewToken()
	if err != nil {
		writeErr(w, http.StatusInternalServerError, "token generation failed")
		return
	}
	s.settleEarlierMemory4Writes(r, dv.ID)
	updated, ok, err := s.Store.RotateToken(dv.ID, hash)
	if errors.Is(err, store.ErrMemoryUseUnsettled) {
		writeErr(w, http.StatusServiceUnavailable, "token not rotated: a memory write under the old one is not known to have ended; try again")
		return
	}
	if err != nil {
		writeErr(w, http.StatusServiceUnavailable, "token rotation could not be persisted")
		return
	}
	if !ok {
		writeErr(w, http.StatusNotFound, "device not found")
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"device_id":   updated.ID,
		"device_name": updated.Name,
		"token":       token,
	})
}

// handleChat proxies Ollama chat (POST /api/chat), streaming NDJSON through.
// #2545: only to a model proven local -- a local daemon also serves cloud models.
func (s *server) handleChat(w http.ResponseWriter, r *http.Request) {
	if !s.guardChatModel(w, r) {
		return
	}
	s.Ollama.Forward(w, r, "/api/chat")
}

func (s *server) handleRagQuery(w http.ResponseWriter, r *http.Request) {
	s.Worker.Forward(w, r, "/rag/query")
}

func (s *server) handleRagIngest(w http.ResponseWriter, r *http.Request) {
	s.Worker.Forward(w, r, "/rag/ingest")
}

// handleRagChat proxies the worker's streaming RAG answer (retrieve + stream).
// With the two U1 recording headers the turn is recorded on the rig (U1-S2b):
// the question first, the answer only when it is complete. Without them it is
// the existing forward, unchanged.
func (s *server) handleRagChat(w http.ResponseWriter, r *http.Request) {
	convID, clientID, requested, problem := conversationTurnRequest(r)
	if !requested {
		s.Worker.Forward(w, r, "/rag/chat")
		return
	}
	s.recordedTurn(w, r, convID, clientID, problem, s.ragTurnKind())
}

func (s *server) handleRagSources(w http.ResponseWriter, r *http.Request) {
	s.Worker.Forward(w, r, "/rag/sources")
}

// handleRagSourceEnabled forwards the per-source retrieval switch.
//
// The switch deletes nothing: it decides whether a source may be RETRIEVED
// from. The worker owns that state, so the backend only carries the call --
// no local mirror that could drift from what the rig actually holds.
func (s *server) handleRagSourceEnabled(w http.ResponseWriter, r *http.Request) {
	s.Worker.Forward(w, r, "/rag/source/enabled")
}

func (s *server) handleRagStats(w http.ResponseWriter, r *http.Request) {
	s.Worker.Forward(w, r, "/rag/stats")
}

func (s *server) handleRagSourceDelete(w http.ResponseWriter, r *http.Request) {
	s.Worker.Forward(w, r, "/rag/source")
}

// handleVoiceConverse proxies a phone voice turn to the worker: uploaded audio
// (base64) -> ASR -> LLM -> TTS -> reply audio (base64). The worker returns 501
// if the optional Voice backends aren't installed on the rig.
func (s *server) handleVoiceConverse(w http.ResponseWriter, r *http.Request) {
	// WorkerSlow: the first voice turn loads Whisper into VRAM (minutes).
	// U1-S2b-3: with the two U1 recording headers the turn is recorded.
	if convID, clientID, requested, problem := conversationTurnRequest(r); requested {
		s.recordedVoiceTurn(w, r, convID, clientID, problem, "/voice/converse/upload", false)
		return
	}
	s.WorkerSlow.Forward(w, r, "/voice/converse/upload")
}

func (s *server) handleVoiceConverseStream(w http.ResponseWriter, r *http.Request) {
	// Streaming voice turn: the worker emits NDJSON (transcript, then one line
	// per spoken sentence, then done). WorkerSlow.Forward already flushes chunks
	// as they arrive, so the phone gets each sentence's audio the moment it's
	// ready instead of waiting for the whole reply. Long timeout for the same
	// reason as the buffered path (Whisper load, big cloud models).
	// U1-S2b-3: with the two U1 recording headers the turn is recorded.
	if convID, clientID, requested, problem := conversationTurnRequest(r); requested {
		s.recordedVoiceTurn(w, r, convID, clientID, problem, "/voice/converse/stream", true)
		return
	}
	s.WorkerSlow.Forward(w, r, "/voice/converse/stream")
}

// handleVoiceStatus proxies the worker's ASR/TTS availability so the app can
// show whether voice is usable on this rig before recording.
func (s *server) handleVoiceStatus(w http.ResponseWriter, r *http.Request) {
	s.Worker.Forward(w, r, "/voice/asr/status")
}

// handleRagIngestPdf proxies a PDF upload to the worker, which extracts text
// (PyMuPDF) and ingests it into the RAG index. 501 if PyMuPDF isn't installed.
func (s *server) handleRagIngestPdf(w http.ResponseWriter, r *http.Request) {
	// WorkerSlow: a large PDF means many embedding calls.
	s.WorkerSlow.Forward(w, r, "/rag/ingest/pdf")
}

func (s *server) handleRagIngestImage(w http.ResponseWriter, r *http.Request) {
	// WorkerSlow: a vision-model extraction plus embeddings is a slow turn.
	s.WorkerSlow.Forward(w, r, "/rag/ingest/image")
}

// handleRagIngestDocx proxies a .docx upload to the worker, which extracts text
// (python-docx) and ingests it. 501 if python-docx isn't installed.
func (s *server) handleRagIngestDocx(w http.ResponseWriter, r *http.Request) {
	// WorkerSlow: a large document means many embedding calls.
	s.WorkerSlow.Forward(w, r, "/rag/ingest/docx")
}

// handleRagIngestPptx proxies a .pptx upload to the worker, which extracts text
// (python-pptx: shapes, tables, speaker notes) and ingests it. 501 if
// python-pptx isn't installed.
func (s *server) handleRagIngestPptx(w http.ResponseWriter, r *http.Request) {
	// WorkerSlow: a large deck means many embedding calls.
	s.WorkerSlow.Forward(w, r, "/rag/ingest/pptx")
}

// handleRagIngestHtml proxies a saved web page to the worker, which extracts
// text with the standard library. Never 501: html.parser needs no install.
func (s *server) handleRagIngestHtml(w http.ResponseWriter, r *http.Request) {
	s.WorkerSlow.Forward(w, r, "/rag/ingest/html")
}

// Kaliv Tools (V5). The server is a proxy here and nothing more: the
// confirmation gate, the whitelist and the audit log all live in the worker.
// That is deliberate -- an old or tampered client must not be able to skip
// them by talking to a friendlier backend.
//
// Note what is NOT here: no cloud fallback for any tools route. Tools are
// local power, and a model running outside the house does not get a hand on
// them (KRAVSPEC_V5_TOOLS.md, Anders' decision 2026-07-10).

// handleToolsList proxies the tool registry and its enabled state.
func (s *server) handleToolsList(w http.ResponseWriter, r *http.Request) {
	s.Worker.Forward(w, r, "/tools")
}

// handleToolsChat proxies one chat turn in which the model may propose a tool.
// A read tool runs and the model answers; a write tool returns a
// confirmation_id and executes nothing.
func (s *server) handleToolsChat(w http.ResponseWriter, r *http.Request) {
	// WorkerSlow: this is an LLM turn, possibly two. Actor-bound in "bound" mode.
	// U1-S2b-2: with the two U1 recording headers the turn is recorded.
	convID, clientID, requested, problem := conversationTurnRequest(r)
	if requested {
		s.recordedTurn(w, r, convID, clientID, problem, s.toolTurnKind("/tools/chat", false))
		return
	}
	s.forwardToolActor(w, r, "/tools/chat")
}

// handleToolsChatStream is the same turn as handleToolsChat, but the worker
// narrates its phases as NDJSON lines while it works. The proxy already
// flushes chunk-by-chunk, so each phase reaches the phone as it happens. The
// app's streaming client calls this; shipping the app without this route was
// the 2.0.11 contract break the task_ui gate caught (#754).
func (s *server) handleToolsChatStream(w http.ResponseWriter, r *http.Request) {
	// WorkerSlow: this is an LLM turn, possibly two. Actor-bound in "bound" mode.
	// U1-S2b-2: with the two U1 recording headers the turn is recorded.
	convID, clientID, requested, problem := conversationTurnRequest(r)
	if requested {
		s.recordedTurn(w, r, convID, clientID, problem, s.toolTurnKind("/tools/chat/stream", true))
		return
	}
	s.forwardToolActor(w, r, "/tools/chat/stream")
}

// handleToolsConfirm proxies the human decision on a pending write action.
func (s *server) handleToolsConfirm(w http.ResponseWriter, r *http.Request) {
	// WorkerSlow: an approval is followed by an LLM turn to phrase the answer.
	// In "bound" mode only the device that received the proposal may answer it.
	// U1-S2b-2: with the two U1 headers naming the parked turn, its reply is recorded.
	convID, clientID, requested, problem := conversationTurnRequest(r)
	if requested {
		s.recordedToolConfirm(w, r, convID, clientID, problem)
		return
	}
	// Without the headers: a card from a recorded turn is refused (P1.1 on #2628).
	s.unrecordedToolConfirm(w, r)
}

// handleToolsAudit proxies the append-only audit log.
func (s *server) handleToolsAudit(w http.ResponseWriter, r *http.Request) {
	s.Worker.Forward(w, r, "/tools/audit")
}

// handleToolsEnabled proxies the kill switch and per-tool toggles.
func (s *server) handleToolsEnabled(w http.ResponseWriter, r *http.Request) {
	s.Worker.Forward(w, r, "/tools/enabled")
}

// clientIP extracts the remote host for rate-limiting. Behind a trusted reverse
// proxy you'd honor X-Forwarded-For; for a direct LAN server RemoteAddr is right.
func clientIP(r *http.Request) string {
	host, _, err := net.SplitHostPort(r.RemoteAddr)
	if err != nil {
		return r.RemoteAddr
	}
	return host
}

// isLoopbackRemote reports whether the request originates from the loopback
// interface (127.0.0.0/8 or ::1). pair/start uses it to allow the on-rig -pair
// CLI to mint codes while refusing remote callers when no admin key is set.
func isLoopbackRemote(r *http.Request) bool {
	ip := net.ParseIP(clientIP(r))
	return ip != nil && ip.IsLoopback()
}
