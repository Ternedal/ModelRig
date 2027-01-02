package httpapi

import (
	"bytes"
	"net/http"

	"modelrig/internal/proxy"
	"modelrig/internal/store"
)

// Whose a task is (Unified U3): the worker keeps the device that planned it, and
// lets another device see and stop it only under the tasks grant
// (worker/app/agent3/task_access.py). The worker cannot know who asks, so the
// backend says it, after authMW, in two headers of its own. The proxy copies no
// client header, so a client that sends these itself is not heard.
const (
	agent3DeviceHeader = "X-Kaliv-Device"
	agent3TasksHeader  = "X-Kaliv-Tasks"
)

// agent3CallerHeaders says who asks, or ok=false if nobody is authenticated.
func agent3CallerHeaders(r *http.Request) (headers map[string]string, ok bool) {
	dv, ok := r.Context().Value(deviceKey).(store.Device)
	if !ok || dv.ID == "" {
		return nil, false
	}
	tasks := "own"
	if dv.HasGrant(store.TasksGrant) {
		tasks = "all"
	}
	return map[string]string{agent3DeviceHeader: dv.ID, agent3TasksHeader: tasks}, true
}

// forwardAgent3Run forwards a request about runs with who asks. Every route that
// can show or change a run goes through here, also the developer routes: a task
// may not be reached by another door.
func (s *server) forwardAgent3Run(w http.ResponseWriter, r *http.Request, to *proxy.Client, target string) {
	headers, ok := agent3CallerHeaders(r)
	if !ok {
		writeErr(w, http.StatusUnauthorized, "no authenticated device")
		return
	}
	to.ForwardWithHeaders(w, r, target, headers)
}

// heldAnswer keeps an answer from the worker until it is known if it is for the client.
type heldAnswer struct {
	header http.Header
	code   int
	body   bytes.Buffer
}

func (a *heldAnswer) Header() http.Header         { return a.header }
func (a *heldAnswer) WriteHeader(code int)        { a.code = code }
func (a *heldAnswer) Write(b []byte) (int, error) { return a.body.Write(b) }

// agent3MayChange asks the worker, which alone knows whose a task is, whether who
// asks may change this run. If not, or if it is not there, or the worker cannot be
// asked, the client has the worker's answer. For a handler that looks at anything
// itself before it forwards: else its own refusals would come before "not found".
func (s *server) agent3MayChange(w http.ResponseWriter, r *http.Request) bool {
	asked := r.Clone(r.Context())
	asked.Method, asked.Body, asked.ContentLength = http.MethodPost, http.NoBody, 0
	asked.URL.RawQuery = ""
	answer := &heldAnswer{header: http.Header{}, code: http.StatusOK}
	s.forwardAgent3Run(answer, asked, s.Worker, agent3RunTarget(asked, "/may-change"))
	if answer.code == http.StatusOK {
		return true
	}
	for name, values := range answer.header {
		w.Header()[name] = values
	}
	w.WriteHeader(answer.code)
	_, _ = w.Write(answer.body.Bytes())
	return false
}

// forwardAgent3Task is the same for the task surface. There the worker trusts the
// headers with whose a task is, so they may only go to a worker on this machine.
func (s *server) forwardAgent3Task(w http.ResponseWriter, r *http.Request, to *proxy.Client, target string) {
	if to == nil || !scheduleWorkerIsLoopback(to.BaseURL) {
		writeErr(w, http.StatusServiceUnavailable, "tasks require a loopback worker upstream")
		return
	}
	s.forwardAgent3Run(w, r, to, target)
}
