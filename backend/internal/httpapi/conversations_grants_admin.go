package httpapi

import (
	"log"
	"net/http"
	"os"
	"strings"
	"time"

	"modelrig/internal/store"
)

// handleConversationsGrantAdmin is the single mutation surface for the O1
// per-device "conversations" grant (#2541). The same boundary as A4-16's
// agent4:read administration: not Bearer-authenticated (the device is the
// subject and must never promote itself), only after the exact opt-in
// KALIV_CONVERSATIONS_GRANT_ADMIN=1, loopback callers only, and a separately
// configured operator key (MODELRIG_ADMIN_KEY).
func (s *server) handleConversationsGrantAdmin(w http.ResponseWriter, r *http.Request) {
	deviceID := strings.TrimSpace(r.PathValue("id"))
	action := "grant"
	enabled := true
	if r.Method == http.MethodDelete {
		action = "revoke"
		enabled = false
	}

	if !isLoopbackRemote(r) {
		s.auditConversationsGrant(deviceID, action, "denied_non_loopback")
		writeErr(w, http.StatusForbidden, "conversations grant administration requires loopback")
		return
	}
	configuredKey := os.Getenv("MODELRIG_ADMIN_KEY")
	if configuredKey == "" {
		s.auditConversationsGrant(deviceID, action, "denied_unconfigured")
		writeErr(w, http.StatusServiceUnavailable, "conversations grant administration is not configured")
		return
	}
	if !constantTimeSecretEqual(r.Header.Get("X-Admin-Key"), configuredKey) {
		s.auditConversationsGrant(deviceID, action, "denied_admin_key")
		writeErr(w, http.StatusUnauthorized, "admin key required")
		return
	}
	if deviceID == "" {
		s.auditConversationsGrant(deviceID, action, "rejected_missing_device")
		writeErr(w, http.StatusBadRequest, "missing device id")
		return
	}

	device, found, changed, err := s.Store.SetConversationsGrant(deviceID, enabled)
	if err != nil {
		s.auditConversationsGrant(deviceID, action, "persistence_failed")
		writeErr(w, http.StatusServiceUnavailable, "conversations grant change could not be persisted")
		return
	}
	if !found {
		s.auditConversationsGrant(deviceID, action, "device_not_found")
		writeErr(w, http.StatusNotFound, "device not found")
		return
	}

	s.auditConversationsGrant(deviceID, action, "success")
	writeJSON(w, http.StatusOK, map[string]any{
		"device_id": device.ID,
		"grant":     store.ConversationsGrant,
		"enabled":   device.HasGrant(store.ConversationsGrant),
		"changed":   changed,
	})
}

func (s *server) auditConversationsGrant(deviceID, action, result string) {
	log.Printf(
		"level=info audit=conversations_grant actor=loopback_admin device=%q grant=%q action=%q result=%q utc=%q",
		deviceID,
		store.ConversationsGrant,
		action,
		result,
		time.Now().UTC().Format(time.RFC3339Nano),
	)
}
