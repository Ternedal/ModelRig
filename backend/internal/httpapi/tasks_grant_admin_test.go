package httpapi

import (
	"bytes"
	"log"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"modelrig/internal/store"
)

func tasksGrantAdminAsk(h http.Handler, method, id, key, remote, bearer string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, "/api/v1/admin/devices/"+id+"/grants/tasks", nil)
	req.RemoteAddr = remote
	if key != "" {
		req.Header.Set("X-Admin-Key", key)
	}
	if bearer != "" {
		req.Header.Set("Authorization", "Bearer "+bearer)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

// Given on the rig only, like the conversations grant: exact opt-in, loopback, a
// separate key, never by the device itself, audited, and no other grant with it.
func TestTasksGrantAdministration(t *testing.T) {
	t.Setenv("MODELRIG_ADMIN_KEY", grantAdminTestKey)
	for _, off := range []string{"", "0", "true", "1 "} {
		t.Setenv(tasksGrantAdmin, off)
		if rec := tasksGrantAdminAsk(newTaskRig(t, "").h, "PUT", "pc", grantAdminTestKey, "127.0.0.1:1", ""); rec.Code != http.StatusNotFound {
			t.Fatalf("%q must mean no admin route: %d", off, rec.Code)
		}
	}
	t.Setenv(tasksGrantAdmin, "1")
	rig := newTaskRig(t, "")
	holds := func(grant string) bool {
		for _, device := range rig.store.Devices() {
			if device.ID == "pc" {
				return device.HasGrant(grant)
			}
		}
		t.Fatal("the device is gone")
		return false
	}
	var logs bytes.Buffer
	prev := log.Writer()
	log.SetOutput(&logs)
	t.Cleanup(func() { log.SetOutput(prev) })

	for _, c := range []struct {
		key, remote, bearer string
		want                int
	}{
		{"", "127.0.0.1:1", "pc-token", http.StatusUnauthorized}, // the device cannot grant itself
		{grantAdminTestKey, "192.0.2.10:1", "", http.StatusForbidden},
		{"wrong", "127.0.0.1:1", "", http.StatusUnauthorized},
	} {
		for _, method := range []string{"PUT", "DELETE"} {
			if rec := tasksGrantAdminAsk(rig.h, method, "pc", c.key, c.remote, c.bearer); rec.Code != c.want {
				t.Fatalf("%s %+v: got %d %s", method, c, rec.Code, rec.Body.String())
			}
		}
	}
	if holds(store.TasksGrant) {
		t.Fatal("a refused request granted")
	}
	for _, step := range []struct {
		method, want string
		held         bool
	}{
		{"PUT", `{"changed":true,"device_id":"pc","enabled":true,"grant":"tasks"}`, true},
		{"PUT", `{"changed":false,"device_id":"pc","enabled":true,"grant":"tasks"}`, true},
		{"DELETE", `{"changed":true,"device_id":"pc","enabled":false,"grant":"tasks"}`, false},
		{"DELETE", `{"changed":false,"device_id":"pc","enabled":false,"grant":"tasks"}`, false},
	} {
		rec := tasksGrantAdminAsk(rig.h, step.method, "pc", grantAdminTestKey, "[::1]:1", "")
		if rec.Code != http.StatusOK || strings.TrimSpace(rec.Body.String()) != step.want || holds(store.TasksGrant) != step.held {
			t.Fatalf("%s: %d %s, want %s", step.method, rec.Code, rec.Body.String(), step.want)
		}
		if holds(store.ConversationsGrant) || holds(store.PersonalMemoryGrant) {
			t.Fatal("another grant came with it")
		}
	}
	if rec := tasksGrantAdminAsk(rig.h, "PUT", "unknown", grantAdminTestKey, "127.0.0.1:1", ""); rec.Code != http.StatusNotFound {
		t.Fatalf("unknown device: %d", rec.Code)
	}
	for _, want := range []string{
		`audit=tasks_grant actor=loopback_admin device="pc" grant="tasks" action="grant" result="success"`, `action="revoke" result="success"`,
		`result="denied_non_loopback"`, `result="denied_admin_key"`, `result="device_not_found"`,
	} {
		if !strings.Contains(logs.String(), want) {
			t.Fatalf("audit log lacks %q:\n%s", want, logs.String())
		}
	}
	t.Setenv("MODELRIG_ADMIN_KEY", "")
	if rec := tasksGrantAdminAsk(rig.h, "PUT", "pc", "x", "127.0.0.1:1", ""); rec.Code != http.StatusServiceUnavailable {
		t.Fatalf("unconfigured key: %d", rec.Code)
	}
	if len(rig.seen) != 0 {
		t.Fatal("the worker was asked")
	}
}

func TestTheListOfTasksPassesItsQueryOnOnce(t *testing.T) {
	rig := newTaskRig(t, "")
	if code := rig.ask("GET", "/api/v1/experimental/agent3/task/runs?limit=5&before=x", "pc"); code != http.StatusOK || len(rig.queries) != 1 || rig.queries[0] != "limit=5&before=x" {
		t.Fatalf("%d %q", code, rig.queries)
	}
	t.Setenv("KALIV_AGENT3_ENABLED", "0")
	off := New(Deps{Store: rig.store})
	req := httptest.NewRequest("GET", "/api/v1/experimental/agent3/task/runs", nil)
	req.Header.Set("Authorization", "Bearer pc-token")
	rec := httptest.NewRecorder()
	off.ServeHTTP(rec, req)
	if rec.Code != http.StatusNotFound {
		t.Fatalf("there is a list with Agent 3 off: %d", rec.Code)
	}
}
