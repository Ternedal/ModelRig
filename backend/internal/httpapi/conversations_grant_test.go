package httpapi

import (
	"bytes"
	"log"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"modelrig/internal/auth"
	"modelrig/internal/store"
)

const (
	convPlainID    = "c0ffee00c0ffee00"
	convPlainToken = "plain-device-token-without-grant"
)

// addUngranted pairs a third device that does not hold the conversations grant.
func addUngranted(t *testing.T, st *store.Store) {
	t.Helper()
	if err := st.AddDevice(store.Device{
		ID: convPlainID, Name: "Tablet", TokenHash: auth.Hash(convPlainToken),
		CreatedAt: time.Now(), LastSeen: time.Now(),
	}); err != nil {
		t.Fatalf("AddDevice: %v", err)
	}
}

func expectGrantRequired(t *testing.T, rec *httptest.ResponseRecorder, what string) {
	t.Helper()
	if rec.Code != http.StatusForbidden || !strings.Contains(rec.Body.String(), `"reason":"conversations_grant_required"`) {
		t.Fatalf("%s: want 403 conversations_grant_required, got %d %s", what, rec.Code, rec.Body.String())
	}
}

// O1 (#2541): by default a paired device needs the explicit conversations
// grant. Without it every route is refused and reveals nothing; granting
// opens it, revoking shuts it at once.
func TestConversationsRequireTheDeviceGrantByDefault(t *testing.T) {
	r := newConvRig(t, "1")
	conv := convBase + "/" + convTestID
	r.expect(r.do("PUT", conv, convWinToken, `{"title":"Hemmelig plan"}`), http.StatusCreated)
	r.expect(r.do("POST", conv+"/messages", convWinToken, convMsgBody(1, "user", "Hemmeligt indhold")), http.StatusCreated)
	addUngranted(t, r.devices)

	routes := []struct{ method, path, body string }{
		{"GET", convBase, ""},
		{"PUT", conv, `{"title":"Overtaget"}`},
		{"PUT", convBase + "/1c6f3a8b-2d3e-4f5a-9b0c-1d2e3f4a5b6c", `{"title":"Ny"}`},
		{"GET", conv, ""},
		{"PATCH", conv, `{"title":"Omdøbt","base_revision":1}`},
		{"DELETE", conv, ""},
		{"GET", conv + "/messages?after_seq=0", ""},
		{"POST", conv + "/messages", convMsgBody(2, "user", "Indsmuglet")},
	}
	for _, rt := range routes {
		rec := r.do(rt.method, rt.path, convPlainToken, rt.body)
		expectGrantRequired(t, rec, rt.method+" "+rt.path)
		if strings.Contains(rec.Body.String(), "Hemmelig") {
			t.Fatalf("%s %s leaked conversation content: %s", rt.method, rt.path, rec.Body.String())
		}
	}
	// Nothing changed: still one conversation, its title and one message.
	out := r.expect(r.do("GET", conv+"/messages?after_seq=0", convWinToken, ""), http.StatusOK)
	if got := convMessages(t, out); len(got) != 1 {
		t.Fatalf("an ungranted device changed the history: %v", got)
	}
	list := r.expect(r.do("GET", convBase, convWinToken, ""), http.StatusOK)
	if items, _ := list["conversations"].([]any); len(items) != 1 {
		t.Fatalf("an ungranted device created a conversation: %v", list)
	}

	if _, _, _, err := r.devices.SetConversationsGrant(convPlainID, true); err != nil {
		t.Fatal(err)
	}
	r.expect(r.do("GET", convBase, convPlainToken, ""), http.StatusOK)
	if _, _, _, err := r.devices.SetConversationsGrant(convPlainID, false); err != nil {
		t.Fatal(err)
	}
	expectGrantRequired(t, r.do("GET", convBase, convPlainToken, ""), "after revoke")
	if r.workerHits.Load() != 0 {
		t.Fatalf("the worker was reached %d times", r.workerHits.Load())
	}
}

// Installation scope is the pilot, on the exact opt-in only.
func TestConversationsInstallationScopeIsAnExactOptIn(t *testing.T) {
	for _, v := range []string{"", "Installation", " installation", "installation ", "1", "all", "true"} {
		r := newConvRig(t, "1")
		t.Setenv(conversationsScopeEnv, v)
		addUngranted(t, r.devices)
		expectGrantRequired(t, r.do("GET", convBase, convPlainToken, ""), "scope="+v)
		out := r.expect(r.do("GET", convBase, convWinToken, ""), http.StatusOK)
		if out["access_scope"] != "device_grant" {
			t.Fatalf("scope=%q: access_scope = %v", v, out["access_scope"])
		}
	}
	r := newConvRig(t, "1")
	t.Setenv(conversationsScopeEnv, "installation")
	addUngranted(t, r.devices)
	out := r.expect(r.do("GET", convBase, convPlainToken, ""), http.StatusOK)
	if out["access_scope"] != "installation" {
		t.Fatalf("access_scope = %v", out["access_scope"])
	}
}

// A recorded chat turn is a use of the authority: without the grant it is
// refused before any model call and records nothing. An unrecorded turn from
// the same device is unchanged.
func TestARecordedTurnNeedsTheGrant(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	addUngranted(t, r.devices)
	body := `{"model":"qwen","messages":[{"role":"user","content":"Hej"}]}`
	expectGrantRequired(t, r.turn(convPlainToken, convTestID, "11111111-2222-4333-8444-555555555555", body), "recorded turn")
	if r.modelCalls.Load() != 0 {
		t.Fatalf("the model was called %d times", r.modelCalls.Load())
	}
	if h := r.history(); len(h) != 0 {
		t.Fatalf("something was recorded: %v", h)
	}
	if rec := r.call("POST", "/api/v1/chat", convPlainToken, body, nil); rec.Code != http.StatusOK {
		t.Fatalf("an unrecorded turn must be unchanged: %d %s", rec.Code, rec.Body.String())
	}
	if r.modelCalls.Load() != 1 {
		t.Fatalf("unrecorded turn: model calls = %d", r.modelCalls.Load())
	}
}

func convGrantAdmin(h http.Handler, method, id, key, remote, bearer string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, "/api/v1/admin/devices/"+id+"/grants/conversations", nil)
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

// The grant is administered like agent4:read: exact opt-in, loopback, a
// separate admin key, never by the device itself; audited. It works with the
// conversation API off, so devices can be granted before it is switched on.
func TestConversationsGrantAdministration(t *testing.T) {
	t.Setenv("MODELRIG_ADMIN_KEY", grantAdminTestKey)
	r := newConvRig(t, "0")
	addUngranted(t, r.devices)
	if rec := convGrantAdmin(r.h, "PUT", convPlainID, grantAdminTestKey, "127.0.0.1:1", ""); rec.Code != http.StatusNotFound {
		t.Fatalf("flag off must mean no admin route: %d", rec.Code)
	}

	t.Setenv(conversationsGrantAdmin, "1")
	r.restart()
	var logs bytes.Buffer
	prev := log.Writer()
	log.SetOutput(&logs)
	t.Cleanup(func() { log.SetOutput(prev) })

	cases := []struct {
		key, remote, bearer string
		want                int
	}{
		{"", "127.0.0.1:1", convPlainToken, http.StatusUnauthorized}, // the device cannot grant itself
		{grantAdminTestKey, "192.0.2.10:1", "", http.StatusForbidden},
		{"wrong", "127.0.0.1:1", "", http.StatusUnauthorized},
	}
	for _, c := range cases {
		if rec := convGrantAdmin(r.h, "PUT", convPlainID, c.key, c.remote, c.bearer); rec.Code != c.want {
			t.Fatalf("%+v: got %d %s", c, rec.Code, rec.Body.String())
		}
	}
	if r.devices.Devices()[2].HasGrant(store.ConversationsGrant) {
		t.Fatal("a refused request granted")
	}

	rec := convGrantAdmin(r.h, "PUT", convPlainID, grantAdminTestKey, "127.0.0.1:1", "")
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), `"changed":true`) || !strings.Contains(rec.Body.String(), `"grant":"conversations"`) {
		t.Fatalf("grant: %d %s", rec.Code, rec.Body.String())
	}
	if rec := convGrantAdmin(r.h, "PUT", convPlainID, grantAdminTestKey, "[::1]:1", ""); !strings.Contains(rec.Body.String(), `"changed":false`) {
		t.Fatalf("idempotent grant: %s", rec.Body.String())
	}
	if rec := convGrantAdmin(r.h, "PUT", "unknown-device", grantAdminTestKey, "127.0.0.1:1", ""); rec.Code != http.StatusNotFound {
		t.Fatalf("unknown device: %d", rec.Code)
	}
	rec = convGrantAdmin(r.h, "DELETE", convPlainID, grantAdminTestKey, "127.0.0.1:1", "")
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), `"enabled":false`) {
		t.Fatalf("revoke: %d %s", rec.Code, rec.Body.String())
	}
	for _, want := range []string{
		`audit=conversations_grant actor=loopback_admin device="` + convPlainID + `" grant="conversations" action="grant" result="success"`,
		`action="revoke" result="success"`,
		`result="denied_non_loopback"`, `result="denied_admin_key"`, `result="device_not_found"`,
	} {
		if !strings.Contains(logs.String(), want) {
			t.Fatalf("audit log lacks %q:\n%s", want, logs.String())
		}
	}

	t.Setenv("MODELRIG_ADMIN_KEY", "")
	if rec := convGrantAdmin(r.h, "PUT", convPlainID, "x", "127.0.0.1:1", ""); rec.Code != http.StatusServiceUnavailable {
		t.Fatalf("unconfigured key: %d", rec.Code)
	}
}
