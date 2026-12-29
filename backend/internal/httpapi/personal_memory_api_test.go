package httpapi

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"log"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"modelrig/internal/auth"
	"modelrig/internal/proxy"
	"modelrig/internal/store"
)

// The worker's answers as tests/worker_memory4_manage.py pins them, field for field.
const (
	manageMemory = `{"id":"memory-7f3a","version":"1766600000.1234567","subject":"user","predicate":"statement","value":"Solsikke","kind":"note","review_status":"confirmed","source_type":"user_explicit","created_at":1766600000.1234567,"updated_at":1766600000.1234567,"expires_at":null,"can_correct":true,"can_forget":true}`
	managePage   = `{"schema":"kaliv-memory-page/v1","memories":[` + manageMemory + `],"next_cursor":"1766600000.1234567:memory-7f3a"}`
	manageTicket = `{"schema":"kaliv-memory-change-ticket/v1","ticket":"ticket-1"}`
	manageDone   = `{"schema":"kaliv-memory-change/v1","outcome":"done","memory":` + manageMemory + `}`
	manageForgot = `{"schema":"kaliv-memory-change/v1","outcome":"done","memory":null}`
)

type manageRig struct {
	st      *store.Store
	h       http.Handler
	logs    *bytes.Buffer
	mu      sync.Mutex
	calls   []string // path and body
	answers map[string]http.HandlerFunc
	on      map[string]func()
}

func manageSays(code int, body string) http.HandlerFunc {
	return func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(code)
		_, _ = io.WriteString(w, body)
	}
}

func newManageRig(t *testing.T, flag string, grants ...string) *manageRig {
	t.Helper()
	t.Setenv(personalMemoryAPIFlag, flag)
	rig := &manageRig{logs: &bytes.Buffer{}, on: map[string]func(){}, answers: map[string]http.HandlerFunc{
		memory4ListPath: manageSays(200, managePage), memory4PrepareChangePath: manageSays(200, manageTicket),
		memory4CommitChangePath:   manageSays(200, manageForgot),
		memory4SettlePreparedPath: manageSays(200, `{"schema":"kaliv-memory-settled-turn/v1","ticket":"ticket-1"}`),
	}}
	worker := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		rig.mu.Lock()
		rig.calls = append(rig.calls, strings.TrimPrefix(r.URL.Path, "/experimental/memory4/")+" "+string(body))
		hook := rig.on[r.URL.Path]
		rig.mu.Unlock()
		if hook != nil {
			hook()
		}
		rig.answers[r.URL.Path](w, r)
	}))
	t.Cleanup(worker.Close)
	rig.st = memory4TestStore(t, grants...)
	rig.h = New(Deps{Store: rig.st, Worker: proxy.New(worker.URL, time.Second)})
	prev := log.Writer()
	log.SetOutput(rig.logs)
	t.Cleanup(func() { log.SetOutput(prev) })
	return rig
}

func (rig *manageRig) asked() []string {
	rig.mu.Lock()
	defer rig.mu.Unlock()
	return append([]string(nil), rig.calls...)
}

func (rig *manageRig) call(ctx context.Context, method, path, token, body string) (int, string) {
	req := httptest.NewRequest(method, path, strings.NewReader(body)).WithContext(ctx)
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	req.Header.Set("X-Request-ID", "known") // it is in the log, and one made at random could hold anything
	rec := httptest.NewRecorder()
	rig.h.ServeHTTP(rec, req)
	return rec.Code, rec.Body.String()
}

// privateInLog is the first thing of a memory that is in a log: what it says, its id, or a version. A version
// is known by its whole seconds: ten digits in a row, which no time in the log has. Its fraction alone is not
// looked for, since 09:06:35.7654321 is an ordinary time.
func privateInLog(logged string) string {
	for _, private := range []string{"Kornblomst", "Solsikke", "memory-7f3a", "memory-0", "1766500000", "1766600000"} {
		if strings.Contains(logged, private) {
			return private
		}
	}
	return ""
}

func TestPrivateInLogKnowsALeakFromATime(t *testing.T) {
	const line = `2026/12/28 09:06:35 level=info audit=personal_memory_change actor=device device="memory4-device" action="correct" result="success" utc="2026-12-28T09:06:35.%sZ"` + "\n" +
		`2026/12/28 09:06:35 level=info req=known ip=192.0.2.1 method=POST path=/api/v1/memories/correct status=200 dur_ms=5` + "\n"
	for _, fraction := range []string{"7654321", "1234567", "075", "0", "176650000", "176660000", "999999999"} {
		if found := privateInLog(strings.Replace(line, "%s", fraction, 1)); found != "" {
			t.Fatalf("a time with the fraction %s is taken for %q", fraction, found)
		}
	}
	innocent := strings.Replace(line, "%s", "7654321", 1)
	for _, leak := range []string{"1766500000.7654321", "1766600000.1234567", "1766500000", "memory-7f3a", "memory-0", "Kornblomst", "Solsikke"} {
		for _, logged := range []string{innocent + leak, strings.Replace(innocent, `result="success"`, `result="`+leak+`"`, 1), strings.Replace(innocent, "req=known", "req="+leak, 1)} {
			if privateInLog(logged) == "" {
				t.Fatalf("%q is not seen in: %s", leak, logged)
			}
		}
	}
}

var manageRequests = map[string][3]string{
	"see":     {"POST", "/api/v1/memories/list", `{"cursor":""}`},
	"correct": {"POST", "/api/v1/memories/correct", `{"id":"memory-7f3a","version":"5.0","value":"Kornblomst"}`},
	"forget":  {"POST", "/api/v1/memories/forget", `{"id":"memory-7f3a","version":"5.0"}`},
}

func TestPersonalMemoryAPIIsMountedOnlyOnTheExactOptIn(t *testing.T) {
	for _, flag := range []string{"", "0", "true", "1 ", " 1", "11"} {
		rig := newManageRig(t, flag, store.PersonalMemoryGrant)
		for name, q := range manageRequests {
			if code, _ := rig.call(context.Background(), q[0], q[1], memory4TestToken, q[2]); code != http.StatusNotFound {
				t.Fatalf("flag %q %s: %d", flag, name, code)
			}
		}
	}
}

func TestPersonalMemoryAPISeesCorrectsAndForgets(t *testing.T) {
	rig := newManageRig(t, "1", store.PersonalMemoryGrant)
	ctx := context.Background()
	code, body := rig.call(ctx, "POST", "/api/v1/memories/list", memory4TestToken, `{"cursor":"9.5:memory-0"}`)
	if want := `{"memories":[` + manageMemory + `],"next_cursor":"1766600000.1234567:memory-7f3a"}`; code != 200 || strings.TrimSpace(body) != want {
		t.Fatalf("see: %d %s", code, body)
	}
	rig.answers[memory4CommitChangePath] = manageSays(200, manageDone)
	code, body = rig.call(ctx, "POST", "/api/v1/memories/correct", memory4TestToken, `{"id":"memory-7f3a","version":"1766500000.7654321","value":" Kornblomst\n"}`)
	if code != 200 || strings.TrimSpace(body) != `{"memory":`+manageMemory+`}` {
		t.Fatalf("correct: %d %s", code, body)
	}
	rig.answers[memory4CommitChangePath] = manageSays(200, manageForgot)
	if code, body = rig.call(ctx, "POST", "/api/v1/memories/forget", memory4TestToken, `{"id":"memory-7f3a","version":"1766500000.7654321"}`); code != 200 || strings.TrimSpace(body) != `{"memory":null}` {
		t.Fatalf("forget: %d %s", code, body)
	}
	want := []string{
		`list-memories {"cursor":"9.5:memory-0","limit":50}`,
		`prepare-memory-change {"memory_id":"memory-7f3a","value":"Kornblomst","version":"1766500000.7654321"}`, `commit-memory-change {"ticket":"ticket-1"}`,
		`prepare-memory-change {"memory_id":"memory-7f3a","value":null,"version":"1766500000.7654321"}`, `commit-memory-change {"ticket":"ticket-1"}`,
	}
	if got := rig.asked(); strings.Join(got, "\n") != strings.Join(want, "\n") {
		t.Fatalf("the worker was asked:\n%s", strings.Join(got, "\n"))
	}
	// The whole log, the ordinary line for each request included.
	if n := strings.Count(rig.logs.String(), "path=/api/v1/memories/"); n != 3 {
		t.Fatalf("%d requests in the log: %s", n, rig.logs)
	}
	if private := privateInLog(rig.logs.String()); private != "" {
		t.Fatalf("the log says %q: %s", private, rig.logs)
	}
	if n := strings.Count(rig.logs.String(), "req=known "); n != 3 {
		t.Fatalf("%d of the requests have the id they were given: %s", n, rig.logs)
	}
	for _, action := range []string{"correct", "forget"} {
		if !strings.Contains(rig.logs.String(), `device="memory4-device" action="`+action+`" result="success"`) {
			t.Fatalf("no audit of %s: %s", action, rig.logs)
		}
	}
}

// Nobody without the grant gets anything, and the worker is not even asked.
func TestPersonalMemoryAPINeedsTheGrant(t *testing.T) {
	near := []string{"personal-memory", "Personal_Memory", "personal_memory ", store.ConversationsGrant, "agent4:read"}
	for _, grants := range append([][]string{nil, near}, []string{""}) {
		rig := newManageRig(t, "1", grants...)
		for name, q := range manageRequests {
			code, body := rig.call(context.Background(), q[0], q[1], memory4TestToken, q[2])
			if code != http.StatusForbidden || !strings.Contains(body, "personal_memory_grant_required") {
				t.Fatalf("%v %s: %d %s", grants, name, code, body)
			}
			for _, token := range []string{"", "wrong"} {
				if code, _ := rig.call(context.Background(), q[0], q[1], token, q[2]); code != http.StatusUnauthorized {
					t.Fatalf("%s with token %q: %d", name, token, code)
				}
			}
		}
		if got := rig.asked(); len(got) != 0 {
			t.Fatalf("the worker was asked: %v", got)
		}
	}
}

func TestPersonalMemoryAPIAccessEndsDuringARequest(t *testing.T) {
	ends := map[string]func(*store.Store) error{
		"revoked": func(st *store.Store) error {
			_, _, _, err := st.SetPersonalMemoryGrant(memoryDevice, false)
			return err
		},
		"revoked and given again": func(st *store.Store) error {
			_, _, _, err := st.SetPersonalMemoryGrant(memoryDevice, false)
			if err == nil {
				_, _, _, err = st.SetPersonalMemoryGrant(memoryDevice, true)
			}
			return err
		},
		"unpaired": func(st *store.Store) error { _, err := st.DeleteDevice(memoryDevice); return err },
		"token rotated": func(st *store.Store) error {
			_, _, err := st.RotateToken(memoryDevice, auth.Hash("another"))
			return err
		},
	}
	for how, end := range ends {
		for name, at := range map[string]string{"see": memory4ListPath, "correct": memory4PrepareChangePath, "forget": memory4PrepareChangePath} {
			rig := newManageRig(t, "1", store.PersonalMemoryGrant)
			rig.on[at] = func() {
				if err := end(rig.st); err != nil {
					t.Errorf("%s: %v", how, err)
				}
			}
			q := manageRequests[name]
			code, body := rig.call(context.Background(), q[0], q[1], memory4TestToken, q[2])
			if code != http.StatusForbidden || strings.Contains(body, "Solsikke") || len(rig.asked()) != 1 {
				t.Fatalf("%s during %s: %d %s %v", how, name, code, body, rig.asked())
			}
		}
	}
}

// Ending the access waits for a change under way, also when the client has gone; and what the
// device is told afterwards has no memory in it.
func TestPersonalMemoryAPIRevocationWaitsForAChange(t *testing.T) {
	rig := newManageRig(t, "1", store.PersonalMemoryGrant)
	rig.answers[memory4CommitChangePath] = manageSays(200, manageDone)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	revoked := make(chan struct{})
	rig.on[memory4CommitChangePath] = func() {
		cancel()
		go func() {
			_, _, _, _ = rig.st.SetPersonalMemoryGrant(memoryDevice, false)
			close(revoked)
		}()
		select {
		case <-revoked:
			t.Error("revoked while the memory was being changed")
		case <-time.After(150 * time.Millisecond):
		}
	}
	q := manageRequests["correct"]
	code, body := rig.call(ctx, q[0], q[1], memory4TestToken, q[2])
	select {
	case <-revoked:
	case <-time.After(5 * time.Second):
		t.Fatal("the revocation never came through")
	}
	// Changed, and said so: a bare "no access" would read as if nothing had happened.
	if code != http.StatusForbidden || !strings.Contains(body, "memory_changed_access_ended") || strings.Contains(body, "Solsikke") {
		t.Fatalf("%d %s", code, body)
	}
}

// A change whose answer never came is said to be unknown, and is held against the device's
// access until the worker says that it is over.
func TestPersonalMemoryAPIUnknownChange(t *testing.T) {
	oldPause := memory4SettlePause
	memory4SettlePause = 5 * time.Millisecond
	t.Cleanup(func() { memory4SettlePause = oldPause })
	rig := newManageRig(t, "1", store.PersonalMemoryGrant)
	rig.answers[memory4CommitChangePath] = manageSays(503, "{}")
	over := make(chan struct{})
	settled := rig.answers[memory4SettlePreparedPath]
	rig.answers[memory4SettlePreparedPath] = func(w http.ResponseWriter, r *http.Request) {
		select {
		case <-over:
			settled(w, r)
		default:
			w.WriteHeader(503)
		}
	}
	q := manageRequests["forget"]
	code, body := rig.call(context.Background(), q[0], q[1], memory4TestToken, q[2])
	if code != http.StatusServiceUnavailable || !strings.Contains(body, "memory_change_unknown") {
		t.Fatalf("%d %s", code, body)
	}
	revoked := make(chan struct{})
	go func() {
		_, _, _, _ = rig.st.SetPersonalMemoryGrant(memoryDevice, false)
		close(revoked)
	}()
	select {
	case <-revoked:
		t.Fatal("revoked while nobody knows whether the change is over")
	case <-time.After(150 * time.Millisecond):
	}
	close(over)
	select {
	case <-revoked:
	case <-time.After(5 * time.Second):
		t.Fatal("the revocation never came through")
	}
}

func TestPersonalMemoryAPIOutcomes(t *testing.T) {
	says := func(outcome, memory string) string {
		return `{"schema":"kaliv-memory-change/v1","outcome":"` + outcome + `","memory":` + memory + `}`
	}
	for _, c := range []struct {
		name, action, commit string
		code                 int
		reason               string
	}{
		{"gone", "forget", says("gone", "null"), 404, "memory_gone"},
		{"changed", "correct", says("changed", "null"), 409, "memory_changed"},
		{"refused", "forget", says("refused", "null"), 422, "memory_not_changeable"},
		{"an outcome nobody knows", "forget", says("perhaps", "null"), 503, "memory_change_unknown"},
		{"corrected without the memory", "correct", says("done", "null"), 503, "memory_change_unknown"},
		{"corrected to half a memory", "correct", says("done", `{"id":"memory-7f3a"}`), 503, "memory_change_unknown"},
		{"forgotten with a memory", "forget", says("done", manageMemory), 503, "memory_change_unknown"},
		{"another schema", "forget", strings.Replace(manageForgot, "v1", "v2", 1), 503, "memory_change_unknown"},
		{"an extra field", "forget", strings.Replace(manageForgot, "{", `{"x":1,`, 1), 503, "memory_change_unknown"},
		{"not an answer", "forget", "x", 503, "memory_change_unknown"},
	} {
		rig := newManageRig(t, "1", store.PersonalMemoryGrant)
		rig.answers[memory4CommitChangePath] = manageSays(200, c.commit)
		q := manageRequests[c.action]
		code, body := rig.call(context.Background(), q[0], q[1], memory4TestToken, q[2])
		var said map[string]string
		if _ = json.Unmarshal([]byte(body), &said); code != c.code || said["reason"] != c.reason {
			t.Errorf("%s: %d %s", c.name, code, body)
		}
		// All but the last had the worker's word: nothing is left waiting.
		if _, _, _, err := rig.st.SetPersonalMemoryGrant(memoryDevice, false); err != nil {
			t.Errorf("%s: %v", c.name, err)
		}
	}
	for name, page := range map[string]string{
		"no expiry field": strings.Replace(managePage, `"expires_at":null,`, "", 1), "no value": strings.Replace(managePage, `"Solsikke"`, "null", 1),
		"an empty id": strings.Replace(managePage, `"id":"memory-7f3a"`, `"id":""`, 1), "a renamed field": strings.Replace(managePage, `"can_forget"`, `"forgettable"`, 1),
		"another schema": strings.Replace(managePage, "v1", "v2", 1), "no list": `{"schema":"kaliv-memory-page/v1","memories":null,"next_cursor":""}`,
		"an extra field": strings.Replace(managePage, `"kind"`, `"source_ref":"chat:1","kind"`, 1), "nothing": "",
	} {
		rig := newManageRig(t, "1", store.PersonalMemoryGrant)
		rig.answers[memory4ListPath] = manageSays(200, page)
		if code, body := rig.call(context.Background(), "POST", "/api/v1/memories/list", memory4TestToken, `{"cursor":""}`); code != 503 || strings.Contains(body, "Solsikke") {
			t.Errorf("a page with %s: %d %s", name, code, body)
		}
	}
	rig := newManageRig(t, "1", store.PersonalMemoryGrant)
	rig.answers[memory4PrepareChangePath] = manageSays(422, "{}")
	q := manageRequests["forget"]
	if code, body := rig.call(context.Background(), q[0], q[1], memory4TestToken, q[2]); code != 503 || !strings.Contains(body, "nothing was changed") || len(rig.asked()) != 1 {
		t.Errorf("not prepared: %d %s", code, body)
	}
}

func TestPersonalMemoryAPIRefusesWhatIsNotARequest(t *testing.T) {
	rig := newManageRig(t, "1", store.PersonalMemoryGrant)
	long := strings.Repeat("æ", personalMemoryCorrectionMax)
	for _, q := range [][3]string{
		{"POST", "/api/v1/memories/correct", ``}, {"POST", "/api/v1/memories/correct", `{"id":"a","version":"5.0","value":" "}`},
		{"POST", "/api/v1/memories/correct", `{"id":"a","value":"x"}`}, {"POST", "/api/v1/memories/correct", `{"version":"5.0","value":"x"}`},
		{"POST", "/api/v1/memories/correct", `{"id":"a","version":"5.0","value":"x","device":"d"}`},
		{"POST", "/api/v1/memories/correct", `{"id":"a","version":"5.0","value":"` + long + `x"}`},
		{"POST", "/api/v1/memories/correct", `{"id":"a","version":"5.0","value":"` + strings.Repeat(" ", personalMemoryBodyMax) + `x"}`},
		{"POST", "/api/v1/memories/correct", `{"id":" ","version":"5.0","value":"x"}`},
		{"POST", "/api/v1/memories/forget", ``}, {"POST", "/api/v1/memories/forget", `{"id":"a"}`}, {"POST", "/api/v1/memories/forget", `{"version":"5.0"}`},
		{"POST", "/api/v1/memories/forget", `{"id":"a","version":"5.0","value":"x"}`},
		{"POST", "/api/v1/memories/forget", `{"id":"a","version":"` + strings.Repeat("1", 41) + `"}`},
		{"POST", "/api/v1/memories/list", ``}, {"POST", "/api/v1/memories/list", `{"cursor":"` + strings.Repeat("1", 201) + `"}`},
	} {
		if code, body := rig.call(context.Background(), q[0], q[1], memory4TestToken, q[2]); code != http.StatusBadRequest {
			t.Errorf("%.80v: %d %s", q, code, body)
		}
	}
	if got := rig.asked(); len(got) != 0 {
		t.Fatalf("the worker was asked: %.200v", got)
	}
	rig.answers[memory4CommitChangePath] = manageSays(200, manageDone)
	if code, body := rig.call(context.Background(), "POST", "/api/v1/memories/correct", memory4TestToken, `{"id":"a","version":"5.0","value":"`+long+`"}`); code != 200 {
		t.Errorf("the longest correction: %d %s", code, body)
	}
}

func TestPersonalMemoryAPIOnlyAsksAWorkerOnThisMachine(t *testing.T) {
	t.Setenv(personalMemoryAPIFlag, "1")
	workers := map[string]*proxy.Client{"none": nil, "elsewhere": proxy.New("http://192.0.2.1:9", time.Second)}
	// One that would answer, on an address that is not loopback, where the machine has one.
	addrs, _ := net.InterfaceAddrs()
	for _, addr := range addrs {
		ip, ok := addr.(*net.IPNet)
		if !ok || ip.IP.IsLoopback() || ip.IP.To4() == nil {
			continue
		}
		l, err := net.Listen("tcp", net.JoinHostPort(ip.IP.String(), "0"))
		if err != nil {
			continue
		}
		reachable := &httptest.Server{Listener: l, Config: &http.Server{Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			t.Errorf("the worker elsewhere was asked %s", r.URL.Path)
			_, _ = io.WriteString(w, managePage)
		})}}
		reachable.Start()
		t.Cleanup(reachable.Close)
		workers["reachable elsewhere"] = proxy.New(reachable.URL, time.Second)
		break
	}
	for name, worker := range workers {
		rig := &manageRig{st: memory4TestStore(t, store.PersonalMemoryGrant)}
		rig.h = New(Deps{Store: rig.st, Worker: worker})
		for what, q := range manageRequests {
			if code, body := rig.call(context.Background(), q[0], q[1], memory4TestToken, q[2]); code != 503 || !strings.Contains(body, "memory_unavailable") {
				t.Fatalf("%s %s: %d %s", name, what, code, body)
			}
		}
	}
}
