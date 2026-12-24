package httpapi

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net/http"
	"os"
	"strings"
	"time"
	"unicode/utf8"

	"modelrig/internal/store"
)

const (
	personalMemoryAPIFlag = "KALIV_PERSONAL_MEMORY_API"

	memory4ListPath          = "/experimental/memory4/list-memories"
	memory4PrepareChangePath = "/experimental/memory4/prepare-memory-change"
	memory4CommitChangePath  = "/experimental/memory4/commit-memory-change"
	memory4PageSchema        = "kaliv-memory-page/v1"
	memory4ChangeTicket      = "kaliv-memory-change-ticket/v1"
	memory4ChangeSchema      = "kaliv-memory-change/v1"

	personalMemoryPage          = 50
	personalMemoryPageBytes     = 8 << 20 // 50 memories of 20,000 characters, escaped
	personalMemoryBodyMax       = 64 << 10
	personalMemoryCorrectionMax = 4_000 // characters: as long as one from the chat can be
)

// personalMemory is one memory as a device sees it. Version is the memory as it was seen: a
// change names it, and does nothing to a memory that has changed since.
type personalMemory struct {
	ID           string   `json:"id"`
	Version      string   `json:"version"`
	Subject      string   `json:"subject"`
	Predicate    string   `json:"predicate"`
	Value        string   `json:"value"`
	Kind         string   `json:"kind"`
	ReviewStatus string   `json:"review_status"`
	SourceType   string   `json:"source_type"`
	CreatedAt    float64  `json:"created_at"`
	UpdatedAt    float64  `json:"updated_at"`
	ExpiresAt    *float64 `json:"expires_at"`
	CanCorrect   bool     `json:"can_correct"`
	CanForget    bool     `json:"can_forget"`
}

// registerPersonalMemoryDeviceRoutes mounts what a paired device holding the personal_memory
// grant can do with what is remembered: see, correct and forget it (U2-M1c-2, #2655; owner
// decision #2541 comment 8027589411). Default off; the worker has the same switch. Recorded
// in docs/devcontrol/dc-l16/personal-memory-device-routes-transition.json.
func (s *server) registerPersonalMemoryDeviceRoutes() {
	if os.Getenv(personalMemoryAPIFlag) != "1" {
		return
	}
	s.mux.Handle("GET /api/v1/memories", s.authMW(http.HandlerFunc(s.handlePersonalMemoryList)))
	s.mux.Handle("POST /api/v1/memories/{id}/correct", s.authMW(http.HandlerFunc(s.handlePersonalMemoryCorrect)))
	s.mux.Handle("DELETE /api/v1/memories/{id}", s.authMW(http.HandlerFunc(s.handlePersonalMemoryForget)))
}

// personalMemoryRefused answers when the device has no grant, or no worker on this machine
// can be asked. Nothing is sent anywhere before it has said no.
func (s *server) personalMemoryRefused(w http.ResponseWriter, r *http.Request) bool {
	w.Header().Set("Cache-Control", "no-store")
	if !s.memory4Allowed(r) {
		writePersonalMemoryGrantRequired(w)
		return true
	}
	if s.Worker == nil || !scheduleWorkerIsLoopback(s.Worker.BaseURL) {
		writePersonalMemoryErr(w, http.StatusServiceUnavailable, "memory_unavailable", "personal memory is not available")
		return true
	}
	return false
}

func writePersonalMemoryErr(w http.ResponseWriter, status int, reason, text string) {
	writeJSON(w, status, map[string]string{"error": text, "reason": reason})
}

func writePersonalMemoryGrantRequired(w http.ResponseWriter) {
	writePersonalMemoryErr(w, http.StatusForbidden, "personal_memory_grant_required", "this device has no personal memory grant")
}

func (s *server) handlePersonalMemoryList(w http.ResponseWriter, r *http.Request) {
	if s.personalMemoryRefused(w, r) {
		return
	}
	cursor := r.URL.Query().Get("cursor")
	if len(cursor) > 200 {
		writePersonalMemoryErr(w, http.StatusBadRequest, "invalid_request", "invalid cursor")
		return
	}
	body, err := s.postMemory4WorkerUpTo(r.Context(), r, memory4ListPath,
		map[string]any{"limit": personalMemoryPage, "cursor": cursor}, memory4CommitTimeout, personalMemoryPageBytes)
	var page struct {
		Schema     string           `json:"schema"`
		Memories   []personalMemory `json:"memories"`
		NextCursor string           `json:"next_cursor"`
	}
	if err == nil {
		err = decodeMemory4Answer(body, &page)
	}
	if err != nil || page.Schema != memory4PageSchema || page.Memories == nil {
		writePersonalMemoryErr(w, http.StatusServiceUnavailable, "memory_unavailable", "personal memory is not available")
		return
	}
	// The boundary for reading: after the last thing that waits, right before the answer.
	if !s.memory4Allowed(r) {
		writePersonalMemoryGrantRequired(w)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"memories": page.Memories, "next_cursor": page.NextCursor})
}

func (s *server) handlePersonalMemoryCorrect(w http.ResponseWriter, r *http.Request) {
	if s.personalMemoryRefused(w, r) {
		return
	}
	var req struct {
		Version string `json:"version"`
		Value   string `json:"value"`
	}
	raw, err := io.ReadAll(http.MaxBytesReader(w, r.Body, personalMemoryBodyMax))
	if err == nil {
		err = decodeMemory4Answer(raw, &req)
	}
	value := strings.TrimSpace(req.Value)
	if err != nil || value == "" || utf8.RuneCountInString(value) > personalMemoryCorrectionMax {
		writePersonalMemoryErr(w, http.StatusBadRequest, "invalid_request", "a correction needs the version seen and a text of at most 4000 characters")
		return
	}
	s.changePersonalMemory(w, r, "correct", req.Version, &value)
}

func (s *server) handlePersonalMemoryForget(w http.ResponseWriter, r *http.Request) {
	if s.personalMemoryRefused(w, r) {
		return
	}
	s.changePersonalMemory(w, r, "forget", r.URL.Query().Get("version"), nil)
}

// changePersonalMemory carries out one correction, or one forgetting when value is nil. In two
// steps under the grant, like a turn (requestMemory4CompletedTurnWrite): when the device's
// access has been ended, nothing it asked for earlier can change a memory any more.
func (s *server) changePersonalMemory(w http.ResponseWriter, r *http.Request, action, version string, value *string) {
	id := r.PathValue("id")
	if id == "" || id != strings.TrimSpace(id) || utf8.RuneCountInString(id) > 100 || version == "" || len(version) > 40 {
		writePersonalMemoryErr(w, http.StatusBadRequest, "invalid_request", "a change needs the memory and the version seen")
		return
	}
	body, err := s.postMemory4Worker(r.Context(), r, memory4PrepareChangePath,
		map[string]any{"memory_id": id, "version": version, "value": value}, memory4CommitTimeout)
	var prepared struct {
		Schema string `json:"schema"`
		Ticket string `json:"ticket"`
	}
	if err == nil {
		err = decodeMemory4Answer(body, &prepared)
	}
	if err != nil || prepared.Schema != memory4ChangeTicket || prepared.Ticket == "" || len(prepared.Ticket) > memory4MaxDurableIDBytes {
		s.auditPersonalMemoryChange(r, action, "not_prepared")
		writePersonalMemoryErr(w, http.StatusServiceUnavailable, "memory_unavailable", "nothing was changed")
		return
	}
	body, allowed, err := s.commitMemory4Ticket(r, memory4CommitChangePath, prepared.Ticket)
	if !allowed {
		s.auditPersonalMemoryChange(r, action, "denied_access_ended")
		writePersonalMemoryGrantRequired(w)
		return
	}
	var change struct {
		Schema  string          `json:"schema"`
		Outcome string          `json:"outcome"`
		Memory  *personalMemory `json:"memory"`
	}
	if err == nil {
		err = decodeMemory4Answer(body, &change)
	}
	if err == nil && (change.Schema != memory4ChangeSchema || (change.Memory != nil) != (change.Outcome == "done" && value != nil)) {
		err = errors.New("memory change answer is invalid")
	}
	if err == nil {
		switch change.Outcome {
		case "done":
			s.auditPersonalMemoryChange(r, action, "success")
			if !s.memory4Allowed(r) { // done, but the memory is no longer the device's to see
				writePersonalMemoryGrantRequired(w)
				return
			}
			writeJSON(w, http.StatusOK, map[string]any{"memory": change.Memory})
			return
		case "gone":
			s.auditPersonalMemoryChange(r, action, "gone")
			writePersonalMemoryErr(w, http.StatusNotFound, "memory_gone", "there is no such memory")
			return
		case "changed":
			s.auditPersonalMemoryChange(r, action, "changed_since")
			writePersonalMemoryErr(w, http.StatusConflict, "memory_changed", "the memory has changed since it was seen; nothing was changed")
			return
		case "refused":
			s.auditPersonalMemoryChange(r, action, "refused")
			writePersonalMemoryErr(w, http.StatusUnprocessableEntity, "memory_not_changeable", "this memory cannot be changed here")
			return
		}
	}
	// No answer, or not one that says what came of it.
	s.auditPersonalMemoryChange(r, action, "unknown")
	writePersonalMemoryErr(w, http.StatusServiceUnavailable, "memory_change_unknown", "it is not known whether the memory was changed; look again")
}

func decodeMemory4Answer(body []byte, into any) error {
	dec := json.NewDecoder(bytes.NewReader(body))
	dec.DisallowUnknownFields()
	if err := dec.Decode(into); err != nil {
		return err
	}
	return ensureMemory4JSONEOF(dec)
}

// auditPersonalMemoryChange never names the memory or repeats anything of it.
func (s *server) auditPersonalMemoryChange(r *http.Request, action, result string) {
	dv, _ := r.Context().Value(deviceKey).(store.Device)
	log.Printf("level=info audit=personal_memory_change actor=device device=%q action=%q result=%q utc=%q",
		dv.ID, action, result, time.Now().UTC().Format(time.RFC3339Nano))
}
