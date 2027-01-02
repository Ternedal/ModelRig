package httpapi

import (
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"

	"modelrig/internal/auth"
	"modelrig/internal/config"
	"modelrig/internal/proxy"
	"modelrig/internal/store"
)

type taskRig struct {
	h       http.Handler
	store   *store.Store
	seen    []http.Header
	queries []string
}

func newTaskRig(t *testing.T, workerURL string) *taskRig {
	t.Helper()
	t.Setenv("KALIV_AGENT3_ENABLED", "1")
	rig := &taskRig{}
	worker := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		rig.seen = append(rig.seen, r.Header.Clone())
		rig.queries = append(rig.queries, r.URL.RawQuery)
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{}`))
	}))
	t.Cleanup(worker.Close)
	if workerURL == "" {
		workerURL = worker.URL
	}
	st, err := store.Open(filepath.Join(t.TempDir(), "state.json"))
	if err != nil {
		t.Fatal(err)
	}
	for _, id := range []string{"phone", "pc"} {
		if err := st.AddDevice(store.Device{ID: id, Name: id, TokenHash: auth.Hash(id + "-token"), CreatedAt: time.Now(), LastSeen: time.Now()}); err != nil {
			t.Fatal(err)
		}
	}
	rig.store = st
	rig.h = New(Deps{
		Cfg: config.Config{ClaimMax: 5, RequestTimeout: 5 * time.Second}, Store: st,
		Worker: proxy.New(workerURL, 5*time.Second), WorkerSlow: proxy.New(workerURL, 5*time.Second),
	})
	return rig
}

func (rig *taskRig) ask(method, path, device string) int {
	body := `{"message":"status"}`
	if strings.HasSuffix(path, "/confirm") {
		body = `{"step_id":"s","decision":"deny","digest":"d"}`
	}
	req := httptest.NewRequest(method, path, strings.NewReader(body))
	req.Header.Set("Authorization", "Bearer "+device+"-token")
	// What a client that wants to be somebody else would send.
	req.Header.Set("X-Kaliv-Device", "phone")
	req.Header.Set("X-Kaliv-Tasks", "all")
	rec := httptest.NewRecorder()
	rig.h.ServeHTTP(rec, req)
	return rec.Code
}

// Every Agent 3 route that has a run or a task in it, read from the route table
// itself: one that is added later is asked too.
func agent3RunRoutes(t *testing.T) [][2]string {
	t.Helper()
	var source []byte
	for _, name := range []string{"server.go", "tasks_grant_admin.go"} {
		part, err := os.ReadFile(name)
		if err != nil {
			t.Fatal(err)
		}
		source = append(source, part...)
	}
	var routes [][2]string
	for _, m := range regexp.MustCompile(`"(GET|POST|PUT|PATCH|DELETE) (/api/v1/experimental/agent3/[^"]*)"`).FindAllStringSubmatch(string(source), -1) {
		if strings.Contains(m[2], "/runs") || strings.Contains(m[2], "/task/plan") || strings.Contains(m[2], "/replan-previews") {
			routes = append(routes, [2]string{m[1], strings.ReplaceAll(m[2], "{id}", "run-1")})
		}
	}
	if len(routes) < 16 {
		t.Fatalf("only %d routes found: %v", len(routes), routes)
	}
	return routes
}

func TestAgent3SaysWhoAsksOnEveryRouteWithARun(t *testing.T) {
	rig := newTaskRig(t, "")
	for _, route := range agent3RunRoutes(t) {
		rig.seen = nil
		code := rig.ask(route[0], route[1], "pc")
		if len(rig.seen) == 0 {
			t.Fatalf("%v never reached the worker (%d)", route, code)
		}
		for _, h := range rig.seen {
			if h.Get("X-Kaliv-Device") != "pc" || h.Get("X-Kaliv-Tasks") != "own" || len(h.Values("X-Kaliv-Device")) != 1 {
				t.Errorf("%v: the worker was told %q, %q", route, h.Values("X-Kaliv-Device"), h.Values("X-Kaliv-Tasks"))
			}
		}
	}
}

func TestTasksGrantIsReadForEachRequest(t *testing.T) {
	rig := newTaskRig(t, "")
	const path = "/api/v1/experimental/agent3/task/runs/run-1"
	told := func() string {
		rig.seen = nil
		if code := rig.ask("GET", path, "pc"); code != http.StatusOK || len(rig.seen) != 1 {
			t.Fatalf("got %d, %d requests", code, len(rig.seen))
		}
		return rig.seen[0].Get("X-Kaliv-Tasks")
	}
	if got := told(); got != "own" {
		t.Fatalf("no device has the grant at first, and the worker was told %q", got)
	}
	if _, _, _, err := rig.store.SetConversationsGrant("pc", true); err != nil {
		t.Fatal(err)
	}
	if got := told(); got != "own" {
		t.Fatalf("another grant gave access to tasks: %q", got)
	}
	for _, step := range []struct {
		on   bool
		want string
	}{{true, "all"}, {false, "own"}} {
		if _, found, changed, err := rig.store.SetTasksGrant("pc", step.on); err != nil || !found || !changed {
			t.Fatalf("grant %v: %v %v %v", step.on, found, changed, err)
		}
		if got := told(); got != step.want {
			t.Fatalf("after %v the worker was told %q, want %q", step.on, got, step.want)
		}
	}
}

func TestTasksAreOnlyAskedOfAWorkerOnThisMachine(t *testing.T) {
	rig := newTaskRig(t, "http://192.0.2.1:9")
	for _, route := range agent3RunRoutes(t) {
		if strings.Contains(route[1], "/task/") {
			if code := rig.ask(route[0], route[1], "pc"); code != http.StatusServiceUnavailable {
				t.Errorf("%v: got %d, want 503", route, code)
			}
		}
	}
}
