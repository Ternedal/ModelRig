package httpapi

import (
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

// forwardAgent3Task is the same for the task surface. There the worker trusts the
// headers with whose a task is, so they may only go to a worker on this machine.
func (s *server) forwardAgent3Task(w http.ResponseWriter, r *http.Request, to *proxy.Client, target string) {
	if to == nil || !scheduleWorkerIsLoopback(to.BaseURL) {
		writeErr(w, http.StatusServiceUnavailable, "tasks require a loopback worker upstream")
		return
	}
	s.forwardAgent3Run(w, r, to, target)
}
