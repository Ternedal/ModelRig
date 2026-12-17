package httpapi

import (
	"bytes"
	"encoding/json"
	"io"
	"log"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"modelrig/internal/auth"
	"modelrig/internal/config"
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

// countingBody records whether a handler read the request body at all.
type countingBody struct {
	r     io.Reader
	reads int
}

func (c *countingBody) Read(p []byte) (int, error) { c.reads++; return c.r.Read(p) }

// exactGrantRefusal: the 403 is exactly the two fixed fields, nothing about any
// conversation.
func exactGrantRefusal(t *testing.T, rec *httptest.ResponseRecorder, what string) {
	t.Helper()
	expectGrantRequired(t, rec, what)
	var got map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &got); err != nil {
		t.Fatalf("%s: %v", what, err)
	}
	if len(got) != 2 || got["reason"] != "conversations_grant_required" ||
		got["error"] != "this device has no conversations grant; nothing was sent" {
		t.Fatalf("%s: the refusal carries more than its two fields: %v", what, got)
	}
}

// #2623 review P2.2: a device holding only agent4:read has no conversation
// access; the refusal comes before the body is read and says nothing more;
// nothing changes (title, revision, history) and no model or worker is reached.
func TestConversationsGrantIsolationAndRefusalShape(t *testing.T) {
	r := newConvRig(t, "1")
	conv := convBase + "/" + convTestID
	r.expect(r.do("PUT", conv, convWinToken, `{"title":"Hemmelig plan"}`), http.StatusCreated)
	r.expect(r.do("POST", conv+"/messages", convWinToken, convMsgBody(1, "user", "Hemmeligt")), http.StatusCreated)
	before := r.expect(r.do("GET", conv, convWinToken, ""), http.StatusOK)["conversation"].(map[string]any)

	addUngranted(t, r.devices)
	if _, _, _, err := r.devices.SetAgent4ReadGrant(convPlainID, true); err != nil {
		t.Fatal(err)
	}
	for _, rt := range []struct{ method, path string }{
		{"GET", convBase}, {"PUT", conv}, {"GET", conv}, {"PATCH", conv}, {"DELETE", conv},
		{"GET", conv + "/messages?after_seq=0"}, {"POST", conv + "/messages"},
	} {
		body := &countingBody{r: strings.NewReader("{not json")}
		req := httptest.NewRequest(rt.method, rt.path, body)
		req.Header.Set("Authorization", "Bearer "+convPlainToken)
		req.Header.Set("Content-Type", "application/json")
		rec := httptest.NewRecorder()
		r.h.ServeHTTP(rec, req)
		exactGrantRefusal(t, rec, rt.method+" "+rt.path+" with only agent4:read")
		if body.reads != 0 {
			t.Fatalf("%s %s read the body before refusing", rt.method, rt.path)
		}
	}
	after := r.expect(r.do("GET", conv, convWinToken, ""), http.StatusOK)["conversation"].(map[string]any)
	for _, k := range []string{"title", "revision", "last_seq", "message_count"} {
		if before[k] != after[k] {
			t.Fatalf("%s changed: %v -> %v", k, before[k], after[k])
		}
	}
	if got := convMessages(t, r.expect(r.do("GET", conv+"/messages?after_seq=0", convWinToken, ""), http.StatusOK)); len(got) != 1 {
		t.Fatalf("history changed: %v", got)
	}
	if r.workerHits.Load() != 0 {
		t.Fatalf("worker reached %d times", r.workerHits.Load())
	}
}

// A recorded turn: only agent4:read -> refused before the body is read and
// before any model call; in the installation pilot the same device may record.
func TestARecordedTurnGrantIsolationAndPilot(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	addUngranted(t, r.devices)
	if _, _, _, err := r.devices.SetAgent4ReadGrant(convPlainID, true); err != nil {
		t.Fatal(err)
	}
	body := &countingBody{r: strings.NewReader("{not json")}
	req := httptest.NewRequest("POST", "/api/v1/chat", body)
	req.Header.Set("Authorization", "Bearer "+convPlainToken)
	req.Header.Set(conversationTurnIDHeader, convTestID)
	req.Header.Set(conversationTurnMessageHeader, "11111111-2222-4333-8444-555555555555")
	rec := httptest.NewRecorder()
	r.h.ServeHTTP(rec, req)
	exactGrantRefusal(t, rec, "recorded turn with only agent4:read")
	if body.reads != 0 || r.modelCalls.Load() != 0 || len(r.history()) != 0 {
		t.Fatalf("reads=%d model=%d history=%v", body.reads, r.modelCalls.Load(), r.history())
	}

	t.Setenv(conversationsScopeEnv, "installation")
	ok := `{"model":"qwen","messages":[{"role":"user","content":"Hej"}]}`
	if rec := r.turn(convPlainToken, convTestID, "11111111-2222-4333-8444-555555555555", ok); rec.Code != http.StatusOK {
		t.Fatalf("installation pilot: recorded turn = %d %s", rec.Code, rec.Body.String())
	}
	if r.modelCalls.Load() != 1 || len(r.history()) != 2 {
		t.Fatalf("pilot turn not recorded: model=%d history=%v", r.modelCalls.Load(), r.history())
	}
}

// #2623 review P2.4: the admin route exists only on exactly "1", for both
// methods; both methods are refused the same way; a change that cannot be
// persisted is 503, audited, and leaves access as it was.
func TestConversationsGrantAdminBoundaryForBothMethods(t *testing.T) {
	t.Setenv("MODELRIG_ADMIN_KEY", grantAdminTestKey)
	for _, v := range []string{"", "0", "true", "yes", " 1", "1 ", "01"} {
		t.Setenv(conversationsGrantAdmin, v)
		r := newConvRig(t, "1")
		t.Setenv(conversationsGrantAdmin, v)
		r.restart()
		addUngranted(t, r.devices)
		for _, m := range []string{"PUT", "DELETE"} {
			if rec := convGrantAdmin(r.h, m, convPlainID, grantAdminTestKey, "127.0.0.1:1", ""); rec.Code != http.StatusNotFound && rec.Code != http.StatusMethodNotAllowed {
				t.Fatalf("flag %q %s: route must not exist, got %d", v, m, rec.Code)
			}
		}
	}

	r := newConvRig(t, "1")
	t.Setenv(conversationsGrantAdmin, "1")
	r.restart()
	addUngranted(t, r.devices)
	for _, m := range []string{"PUT", "DELETE"} {
		for _, c := range []struct {
			key, remote, bearer string
			want                int
		}{
			{"", "127.0.0.1:1", convPlainToken, http.StatusUnauthorized},
			{grantAdminTestKey, "192.0.2.10:1", "", http.StatusForbidden},
			{"wrong", "127.0.0.1:1", "", http.StatusUnauthorized},
		} {
			if rec := convGrantAdmin(r.h, m, convPlainID, c.key, c.remote, c.bearer); rec.Code != c.want {
				t.Fatalf("%s %+v: got %d", m, c, rec.Code)
			}
		}
	}
	for _, d := range r.devices.Devices() {
		if d.ID == convPlainID && d.HasGrant(store.ConversationsGrant) {
			t.Fatal("a refused request changed the grant")
		}
	}
}

func TestConversationsGrantAdminPersistenceFailure(t *testing.T) {
	t.Setenv("MODELRIG_ADMIN_KEY", grantAdminTestKey)
	t.Setenv(conversationsGrantAdmin, "1")
	t.Setenv(conversationsAPIFlag, "0")
	sub := filepath.Join(t.TempDir(), "state")
	if err := os.MkdirAll(sub, 0o700); err != nil {
		t.Fatal(err)
	}
	st, err := store.Open(filepath.Join(sub, "state.json"))
	if err != nil {
		t.Fatal(err)
	}
	addUngranted(t, st)
	if _, _, _, err := st.SetConversationsGrant(convPlainID, true); err != nil {
		t.Fatal(err)
	}
	h := New(Deps{Cfg: config.Config{ClaimMax: 5, RequestTimeout: 2 * time.Second}, Store: st})
	var logs bytes.Buffer
	prev := log.Writer()
	log.SetOutput(&logs)
	t.Cleanup(func() { log.SetOutput(prev) })
	if err := os.RemoveAll(sub); err != nil {
		t.Fatal(err)
	}
	rec := convGrantAdmin(h, "DELETE", convPlainID, grantAdminTestKey, "127.0.0.1:1", "")
	if rec.Code != http.StatusServiceUnavailable {
		t.Fatalf("persistence failure: %d %s", rec.Code, rec.Body.String())
	}
	if !strings.Contains(logs.String(), `action="revoke" result="persistence_failed"`) {
		t.Fatalf("not audited:\n%s", logs.String())
	}
	for _, d := range st.Devices() {
		if d.ID == convPlainID && !d.HasGrant(store.ConversationsGrant) {
			t.Fatal("a revoke that could not be persisted removed the grant")
		}
	}
}

const (
	convGoneID    = "2d7a4b9c-3e4f-4a6b-8c1d-2e3f4a5b6c7d"
	convMissingID = "3e8b5c0d-4f5a-4b7c-9d2e-3f4a5b6c7d8e"
)

func hasGrant(st *store.Store, id, grant string) bool {
	for _, d := range st.Devices() {
		if d.ID == id {
			return d.HasGrant(grant)
		}
	}
	return false
}

// #2623 review 6394204663 P2.2: an ungranted device learns nothing about
// whether a conversation exists, is missing or was deleted -- every route and a
// recorded turn answer byte-for-byte the same -- and nothing changes, compared
// by content. The grant lifecycle over HTTP keeps agent4:read throughout.
func TestUngrantedDevicesCannotTellExistingMissingOrDeleted(t *testing.T) {
	r := newTurnRig(t)
	r.create()
	if rec := r.turn(convWinToken, convTestID, "11111111-2222-4333-8444-555555555555",
		`{"model":"qwen","messages":[{"role":"user","content":"Hemmeligt"}]}`); rec.Code != http.StatusOK {
		t.Fatalf("seed turn: %d %s", rec.Code, rec.Body.String())
	}
	if rec := r.call("PUT", convBase+"/"+convGoneID, convWinToken, `{"title":"Slettes"}`, nil); rec.Code != http.StatusCreated {
		t.Fatalf("create gone: %d", rec.Code)
	}
	if rec := r.call("DELETE", convBase+"/"+convGoneID, convWinToken, "", nil); rec.Code != http.StatusOK {
		t.Fatalf("delete gone: %d", rec.Code)
	}
	before := r.call("GET", convBase+"/"+convTestID+"/messages", convWinToken, "", nil).Body.String()
	meta := r.call("GET", convBase+"/"+convTestID, convWinToken, "", nil).Body.String()
	calls := r.modelCalls.Load()

	addUngranted(t, r.devices)
	if _, _, _, err := r.devices.SetAgent4ReadGrant(convPlainID, true); err != nil {
		t.Fatal(err)
	}
	type req struct{ method, suffix, body string }
	reqs := []req{
		{"GET", "", ""}, {"PUT", "", `{"title":"x"}`}, {"PATCH", "", `{"title":"x","base_revision":1}`},
		{"DELETE", "", ""}, {"GET", "/messages?after_seq=0", ""}, {"POST", "/messages", convMsgBody(2, "user", "x")},
	}
	for _, q := range reqs {
		var first string
		for _, id := range []string{convTestID, convMissingID, convGoneID} {
			rec := r.call(q.method, convBase+"/"+id+q.suffix, convPlainToken, q.body, nil)
			exactGrantRefusal(t, rec, q.method+" "+id+q.suffix)
			if first == "" {
				first = rec.Body.String()
			} else if rec.Body.String() != first {
				t.Fatalf("%s %s: existing/missing/deleted answer differently: %q vs %q", q.method, q.suffix, first, rec.Body.String())
			}
		}
	}
	var firstTurn string
	for _, id := range []string{convTestID, convMissingID, convGoneID} {
		rec := r.turn(convPlainToken, id, "11111111-2222-4333-8444-666666666666",
			`{"model":"qwen","messages":[{"role":"user","content":"x"}]}`)
		exactGrantRefusal(t, rec, "recorded turn "+id)
		if firstTurn == "" {
			firstTurn = rec.Body.String()
		} else if rec.Body.String() != firstTurn {
			t.Fatalf("recorded turn: existing/missing/deleted answer differently")
		}
	}
	if got := r.call("GET", convBase+"/"+convTestID+"/messages", convWinToken, "", nil).Body.String(); got != before {
		t.Fatalf("history changed:\n%s\n%s", before, got)
	}
	if got := r.call("GET", convBase+"/"+convTestID, convWinToken, "", nil).Body.String(); got != meta {
		t.Fatalf("metadata changed:\n%s\n%s", meta, got)
	}
	if r.modelCalls.Load() != calls {
		t.Fatalf("the model was called by an ungranted device")
	}

	// Lifecycle: agent4-only 403 -> add conversations 200 -> revoke 403; agent4 kept.
	if _, _, _, err := r.devices.SetConversationsGrant(convPlainID, true); err != nil {
		t.Fatal(err)
	}
	if rec := r.call("GET", convBase, convPlainToken, "", nil); rec.Code != http.StatusOK {
		t.Fatalf("granted: %d", rec.Code)
	}
	if _, _, _, err := r.devices.SetConversationsGrant(convPlainID, false); err != nil {
		t.Fatal(err)
	}
	exactGrantRefusal(t, r.call("GET", convBase, convPlainToken, "", nil), "after revoke")
	if !hasGrant(r.devices, convPlainID, "agent4:read") {
		t.Fatal("revoking conversations dropped agent4:read")
	}
}

// The pilot for recorded turns is the exact value only.
func TestARecordedTurnPilotIsAnExactOptIn(t *testing.T) {
	for _, v := range []string{"Installation", " installation", "installation ", "1", "all", "true"} {
		r := newTurnRig(t)
		r.create()
		addUngranted(t, r.devices)
		t.Setenv(conversationsScopeEnv, v)
		exactGrantRefusal(t, r.turn(convPlainToken, convTestID, "11111111-2222-4333-8444-555555555555",
			`{"model":"qwen","messages":[{"role":"user","content":"Hej"}]}`), "scope="+v)
		if r.modelCalls.Load() != 0 {
			t.Fatalf("scope=%q: model called", v)
		}
	}
}

// #2623 review 6394204663 P2.4: every refused administration request leaves the
// grant exactly as it was -- checked right after each request, with the grant
// present before a refused revoke and absent before a refused grant -- and is
// audited with its own reason. Forwarding headers claiming loopback do not help.
func TestRefusedGrantAdministrationChangesNothing(t *testing.T) {
	t.Setenv("MODELRIG_ADMIN_KEY", grantAdminTestKey)
	r := newConvRig(t, "1")
	t.Setenv(conversationsGrantAdmin, "1")
	r.restart()
	addUngranted(t, r.devices)
	var logs bytes.Buffer
	prev := log.Writer()
	log.SetOutput(&logs)
	t.Cleanup(func() { log.SetOutput(prev) })

	spoof := map[string]string{
		"X-Forwarded-For": "127.0.0.1", "X-Real-IP": "127.0.0.1", "Forwarded": "for=127.0.0.1",
		"X-Forwarded-Host": "localhost", "X-Client-IP": "::1",
	}
	type tc struct {
		name, key, remote, bearer string
		headers                   map[string]string
		want                      int
		audit                     string
	}
	cases := []tc{
		{"own bearer", "", "127.0.0.1:1", convPlainToken, nil, http.StatusUnauthorized, "denied_admin_key"},
		{"remote", grantAdminTestKey, "192.0.2.10:1", "", nil, http.StatusForbidden, "denied_non_loopback"},
		{"remote spoofing loopback", grantAdminTestKey, "192.0.2.10:1", "", spoof, http.StatusForbidden, "denied_non_loopback"},
		{"wrong key", "wrong", "127.0.0.1:1", "", nil, http.StatusUnauthorized, "denied_admin_key"},
	}
	run := func(c tc, method string) {
		t.Helper()
		_, _, _, err := r.devices.SetConversationsGrant(convPlainID, method == "DELETE")
		if err != nil {
			t.Fatal(err)
		}
		logs.Reset()
		req := httptest.NewRequest(method, "/api/v1/admin/devices/"+convPlainID+"/grants/conversations", nil)
		req.RemoteAddr = c.remote
		if c.key != "" {
			req.Header.Set("X-Admin-Key", c.key)
		}
		if c.bearer != "" {
			req.Header.Set("Authorization", "Bearer "+c.bearer)
		}
		for k, v := range c.headers {
			req.Header.Set(k, v)
		}
		rec := httptest.NewRecorder()
		r.h.ServeHTTP(rec, req)
		if rec.Code != c.want {
			t.Fatalf("%s %s: %d %s", method, c.name, rec.Code, rec.Body.String())
		}
		if got := hasGrant(r.devices, convPlainID, store.ConversationsGrant); got != (method == "DELETE") {
			t.Fatalf("%s %s: a refused request changed the grant (now %v)", method, c.name, got)
		}
		action := map[string]string{"PUT": "grant", "DELETE": "revoke"}[method]
		if want := `action="` + action + `" result="` + c.audit + `"`; !strings.Contains(logs.String(), want) {
			t.Fatalf("%s %s: audit lacks %q:\n%s", method, c.name, want, logs.String())
		}
	}
	for _, c := range cases {
		for _, m := range []string{"PUT", "DELETE"} {
			run(c, m)
		}
	}
	t.Setenv("MODELRIG_ADMIN_KEY", "")
	for _, m := range []string{"PUT", "DELETE"} {
		run(tc{"unconfigured key", "anything", "127.0.0.1:1", "", nil, http.StatusServiceUnavailable, "denied_unconfigured"}, m)
	}
}
