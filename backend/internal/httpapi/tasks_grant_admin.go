package httpapi

import (
	"log"
	"net/http"
	"os"
	"strings"
	"time"

	"modelrig/internal/store"
)

const tasksGrantAdmin = "KALIV_TASKS_GRANT_ADMIN"

// registerTaskRoutes mounts the routes of Unified U3 that are not one task's: who
// may see and stop the tasks of other devices, and the list of those a device may
// see. They are recorded in docs/devcontrol/dc-l16/task-routes-transition.json
// (owner decision: #2541 comment 8313348262), and bound to this exact source.
func (s *server) registerTaskRoutes() {
	// Not a paired-device capability: a device must never grant itself. Independent of
	// Agent 3, so a device can be granted before tasks are switched on.
	if os.Getenv(tasksGrantAdmin) == "1" {
		s.mux.HandleFunc("PUT /api/v1/admin/devices/{id}/grants/tasks", s.handleTasksGrantAdmin)
		s.mux.HandleFunc("DELETE /api/v1/admin/devices/{id}/grants/tasks", s.handleTasksGrantAdmin)
	}
	if os.Getenv("KALIV_AGENT3_ENABLED") == "1" {
		s.mux.Handle("GET /api/v1/experimental/agent3/task/runs", s.authMW(http.HandlerFunc(s.handleAgent3TaskRunsList)))
	}
}

// handleAgent3TaskRunsList asks the worker, which knows whose each task is. It says
// nothing of what a task was asked. The proxy passes the query on by itself.
func (s *server) handleAgent3TaskRunsList(w http.ResponseWriter, r *http.Request) {
	s.forwardAgent3Task(w, r, s.Worker, "/experimental/agent3/task/runs")
}

// handleTasksGrantAdmin is the single mutation surface for the per-device "tasks"
// grant. The same boundary as the conversations grant (O1): not Bearer-authenticated,
// only after the exact opt-in, loopback callers only, and a separately configured
// operator key (MODELRIG_ADMIN_KEY). The grant is read for each request, so a
// revocation holds from the next one.
func (s *server) handleTasksGrantAdmin(w http.ResponseWriter, r *http.Request) {
	deviceID := strings.TrimSpace(r.PathValue("id"))
	action := "grant"
	enabled := true
	if r.Method == http.MethodDelete {
		action = "revoke"
		enabled = false
	}

	if !isLoopbackRemote(r) {
		s.auditTasksGrant(deviceID, action, "denied_non_loopback")
		writeErr(w, http.StatusForbidden, "tasks grant administration requires loopback")
		return
	}
	configuredKey := os.Getenv("MODELRIG_ADMIN_KEY")
	if configuredKey == "" {
		s.auditTasksGrant(deviceID, action, "denied_unconfigured")
		writeErr(w, http.StatusServiceUnavailable, "tasks grant administration is not configured")
		return
	}
	if !constantTimeSecretEqual(r.Header.Get("X-Admin-Key"), configuredKey) {
		s.auditTasksGrant(deviceID, action, "denied_admin_key")
		writeErr(w, http.StatusUnauthorized, "admin key required")
		return
	}
	if deviceID == "" {
		s.auditTasksGrant(deviceID, action, "rejected_missing_device")
		writeErr(w, http.StatusBadRequest, "missing device id")
		return
	}

	device, found, changed, err := s.Store.SetTasksGrant(deviceID, enabled)
	if err != nil {
		s.auditTasksGrant(deviceID, action, "persistence_failed")
		writeErr(w, http.StatusServiceUnavailable, "tasks grant change could not be persisted")
		return
	}
	if !found {
		s.auditTasksGrant(deviceID, action, "device_not_found")
		writeErr(w, http.StatusNotFound, "device not found")
		return
	}

	s.auditTasksGrant(deviceID, action, "success")
	writeJSON(w, http.StatusOK, map[string]any{
		"device_id": device.ID,
		"grant":     store.TasksGrant,
		"enabled":   device.HasGrant(store.TasksGrant),
		"changed":   changed,
	})
}

func (s *server) auditTasksGrant(deviceID, action, result string) {
	log.Printf(
		"level=info audit=tasks_grant actor=loopback_admin device=%q grant=%q action=%q result=%q utc=%q",
		deviceID,
		store.TasksGrant,
		action,
		result,
		time.Now().UTC().Format(time.RFC3339Nano),
	)
}
