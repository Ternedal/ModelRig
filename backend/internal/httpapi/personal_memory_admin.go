package httpapi

import (
	"errors"
	"log"
	"net/http"
	"os"
	"strings"
	"time"

	"modelrig/internal/store"
)

const personalMemoryGrantAdmin = "KALIV_PERSONAL_MEMORY_GRANT_ADMIN"

// registerPersonalMemoryRoutes mounts the routes of personal memory (U2-M1, #2655).
// They are recorded in docs/devcontrol/dc-l16/personal-memory-grant-admin-route-transition.json
// (owner decision: #2541 comment 8027589411), and bound to this exact source.
func (s *server) registerPersonalMemoryRoutes() {
	// Not a paired-device capability: a device must never grant itself. Independent of
	// the memory flags, so a device can be granted before memory is switched on.
	if os.Getenv(personalMemoryGrantAdmin) == "1" {
		s.mux.HandleFunc("PUT /api/v1/admin/devices/{id}/grants/personal-memory", s.handlePersonalMemoryGrantAdmin)
		s.mux.HandleFunc("DELETE /api/v1/admin/devices/{id}/grants/personal-memory", s.handlePersonalMemoryGrantAdmin)
	}
	s.registerPersonalMemoryDeviceRoutes() // see, correct and forget: personal_memory_api.go
}

// handlePersonalMemoryGrantAdmin is the single mutation surface for the per-device
// "personal_memory" grant. The same boundary as the conversations grant (O1): not
// Bearer-authenticated, only after the exact opt-in, loopback callers only, and a
// separately configured operator key (MODELRIG_ADMIN_KEY). A revocation answers only
// when no memory from the device is still being stored.
func (s *server) handlePersonalMemoryGrantAdmin(w http.ResponseWriter, r *http.Request) {
	deviceID := strings.TrimSpace(r.PathValue("id"))
	action := "grant"
	enabled := true
	if r.Method == http.MethodDelete {
		action = "revoke"
		enabled = false
	}

	if !isLoopbackRemote(r) {
		s.auditPersonalMemoryGrant(deviceID, action, "denied_non_loopback")
		writeErr(w, http.StatusForbidden, "personal memory grant administration requires loopback")
		return
	}
	configuredKey := os.Getenv("MODELRIG_ADMIN_KEY")
	if configuredKey == "" {
		s.auditPersonalMemoryGrant(deviceID, action, "denied_unconfigured")
		writeErr(w, http.StatusServiceUnavailable, "personal memory grant administration is not configured")
		return
	}
	if !constantTimeSecretEqual(r.Header.Get("X-Admin-Key"), configuredKey) {
		s.auditPersonalMemoryGrant(deviceID, action, "denied_admin_key")
		writeErr(w, http.StatusUnauthorized, "admin key required")
		return
	}
	if deviceID == "" {
		s.auditPersonalMemoryGrant(deviceID, action, "rejected_missing_device")
		writeErr(w, http.StatusBadRequest, "missing device id")
		return
	}

	if !enabled {
		s.settleEarlierMemory4Writes(r, deviceID)
	}
	device, found, changed, err := s.Store.SetPersonalMemoryGrant(deviceID, enabled)
	if errors.Is(err, store.ErrMemoryUseUnsettled) {
		s.auditPersonalMemoryGrant(deviceID, action, "revoked_write_unsettled")
		writeErr(w, http.StatusServiceUnavailable, "the grant is revoked, but a memory write from the device is not known to have ended; try again")
		return
	}
	if err != nil {
		s.auditPersonalMemoryGrant(deviceID, action, "persistence_failed")
		writeErr(w, http.StatusServiceUnavailable, "personal memory grant change could not be persisted")
		return
	}
	if !found {
		s.auditPersonalMemoryGrant(deviceID, action, "device_not_found")
		writeErr(w, http.StatusNotFound, "device not found")
		return
	}

	s.auditPersonalMemoryGrant(deviceID, action, "success")
	writeJSON(w, http.StatusOK, map[string]any{
		"device_id": device.ID,
		"grant":     store.PersonalMemoryGrant,
		"enabled":   device.HasGrant(store.PersonalMemoryGrant),
		"changed":   changed,
	})
}

func (s *server) auditPersonalMemoryGrant(deviceID, action, result string) {
	log.Printf(
		"level=info audit=personal_memory_grant actor=loopback_admin device=%q grant=%q action=%q result=%q utc=%q",
		deviceID,
		store.PersonalMemoryGrant,
		action,
		result,
		time.Now().UTC().Format(time.RFC3339Nano),
	)
}
