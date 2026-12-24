package httpapi

import (
	"bytes"
	"context"
	"log"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"modelrig/internal/store"
)

func memoryGrantAdmin(h http.Handler, method, id, key, remote string, header ...string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, "/api/v1/admin/devices/"+id+"/grants/personal-memory", nil)
	req.RemoteAddr = remote
	if key != "" {
		req.Header.Set("X-Admin-Key", key)
	}
	for i := 0; i+1 < len(header); i += 2 {
		req.Header.Set(header[i], header[i+1])
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

// memoryAdminRig: the real route table, memory switched on, one device without any grant.
func memoryAdminRig(t *testing.T, flag string) (*memory4AccessRig, *bytes.Buffer) {
	t.Helper()
	t.Setenv(personalMemoryGrantAdmin, flag)
	t.Setenv("MODELRIG_ADMIN_KEY", grantAdminTestKey)
	logs := &bytes.Buffer{}
	prev := log.Writer()
	log.SetOutput(logs)
	t.Cleanup(func() { log.SetOutput(prev) })
	return newMemory4AccessRig(t), logs
}

const (
	memoryDevice = "memory4-device"
	loopback     = "127.0.0.1:1"
)

func TestPersonalMemoryGrantAdminIsMountedOnlyOnTheExactOptIn(t *testing.T) {
	for _, flag := range []string{"", "0", "true", "1 ", " 1", "on", "11"} {
		rig, _ := memoryAdminRig(t, flag)
		for _, method := range []string{"PUT", "DELETE"} {
			if rec := memoryGrantAdmin(rig.h, method, memoryDevice, grantAdminTestKey, loopback); rec.Code != http.StatusNotFound {
				t.Fatalf("flag %q %s: %d", flag, method, rec.Code)
			}
		}
	}
}

// The whole way: the operator grants, the phone's next turn uses memory, the operator
// revokes, and the turn after that is the ordinary chat.
func TestPersonalMemoryGrantAdminOpensAndShutsMemoryForADevice(t *testing.T) {
	rig, logs := memoryAdminRig(t, "1")
	rig.send(context.Background())
	if rig.reads != 0 || rig.writes != 0 {
		t.Fatalf("before the grant: reads=%d writes=%d", rig.reads, rig.writes)
	}
	rec := memoryGrantAdmin(rig.h, "PUT", memoryDevice, grantAdminTestKey, loopback)
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), `"grant":"personal_memory"`) ||
		!strings.Contains(rec.Body.String(), `"enabled":true`) || !strings.Contains(rec.Body.String(), `"changed":true`) {
		t.Fatalf("grant: %d %s", rec.Code, rec.Body.String())
	}
	if rec := memoryGrantAdmin(rig.h, "PUT", memoryDevice, grantAdminTestKey, "[::1]:1"); !strings.Contains(rec.Body.String(), `"changed":false`) {
		t.Fatalf("again: %s", rec.Body.String())
	}
	if d := rig.st.Devices()[0]; len(d.Grants) != 1 || !d.HasGrant(store.PersonalMemoryGrant) {
		t.Fatalf("grants: %v", d.Grants)
	}
	rig.send(context.Background())
	if rig.reads != 1 || rig.writes != 1 {
		t.Fatalf("granted: reads=%d writes=%d", rig.reads, rig.writes)
	}
	if rec := memoryGrantAdmin(rig.h, "DELETE", memoryDevice, grantAdminTestKey, loopback); rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), `"enabled":false`) {
		t.Fatalf("revoke: %d %s", rec.Code, rec.Body.String())
	}
	rig.send(context.Background())
	if rig.reads != 1 || rig.writes != 1 {
		t.Fatalf("revoked: reads=%d writes=%d", rig.reads, rig.writes)
	}
	for _, want := range []string{
		`audit=personal_memory_grant actor=loopback_admin device="memory4-device" grant="personal_memory" action="grant" result="success"`,
		`action="revoke" result="success"`,
	} {
		if !strings.Contains(logs.String(), want) {
			t.Fatalf("no audit line %q in\n%s", want, logs.String())
		}
	}
	if strings.Contains(logs.String(), grantAdminTestKey) {
		t.Fatal("the admin key is in the log")
	}
}

// Refused either way, with nothing changed: checked from both states, with its own audit reason.
func TestPersonalMemoryGrantAdminRefusals(t *testing.T) {
	for _, c := range []struct {
		name, id, key, remote, configured, audit string
		header                                   []string
		want                                     int
	}{
		{"the device's own token", memoryDevice, "", loopback, grantAdminTestKey, "denied_admin_key",
			[]string{"Authorization", "Bearer " + memory4TestToken}, http.StatusUnauthorized},
		{"wrong key", memoryDevice, "wrong", loopback, grantAdminTestKey, "denied_admin_key", nil, http.StatusUnauthorized},
		{"remote", memoryDevice, grantAdminTestKey, "192.0.2.10:1", grantAdminTestKey, "denied_non_loopback", nil, http.StatusForbidden},
		{"remote saying loopback", memoryDevice, grantAdminTestKey, "192.0.2.10:1", grantAdminTestKey, "denied_non_loopback",
			[]string{"X-Forwarded-For", "127.0.0.1", "X-Real-IP", "127.0.0.1"}, http.StatusForbidden},
		{"no key configured", memoryDevice, "", loopback, "", "denied_unconfigured", nil, http.StatusServiceUnavailable},
		{"unknown device", "nobody", grantAdminTestKey, loopback, grantAdminTestKey, "device_not_found", nil, http.StatusNotFound},
	} {
		for _, method := range []string{"PUT", "DELETE"} {
			rig, logs := memoryAdminRig(t, "1")
			if method == "DELETE" {
				if _, _, _, err := rig.st.SetPersonalMemoryGrant(memoryDevice, true); err != nil {
					t.Fatal(err)
				}
			}
			t.Setenv("MODELRIG_ADMIN_KEY", c.configured)
			if rec := memoryGrantAdmin(rig.h, method, c.id, c.key, c.remote, c.header...); rec.Code != c.want {
				t.Fatalf("%s %s: %d %s", c.name, method, rec.Code, rec.Body.String())
			}
			if got := rig.st.Devices()[0].HasGrant(store.PersonalMemoryGrant); got != (method == "DELETE") {
				t.Fatalf("%s %s: the grant changed to %v", c.name, method, got)
			}
			if !strings.Contains(logs.String(), `result="`+c.audit+`"`) {
				t.Fatalf("%s %s: no %q in %s", c.name, method, c.audit, logs.String())
			}
		}
	}
}
