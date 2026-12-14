package httpapi

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"regexp"
	"strings"
	"sync"
	"testing"
	"time"

	"modelrig/internal/proxy"
)

// The management routes send Ollama a request the backend built itself (#2545,
// condition 7 before activation). A fake daemon records exactly what arrived;
// every assertion below is about those recorded requests, not about what the
// handler believes it sent.

type seenRequest struct {
	Method string
	Path   string
	Query  string
	Header http.Header
	Body   string
}

type recordingOllama struct {
	mu   sync.Mutex
	seen []seenRequest
	srv  *httptest.Server
}

func newRecordingOllama(t *testing.T) *recordingOllama {
	t.Helper()
	rec := &recordingOllama{}
	rec.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		rec.mu.Lock()
		rec.seen = append(rec.seen, seenRequest{r.Method, r.URL.Path, r.URL.RawQuery, r.Header.Clone(), string(body)})
		rec.mu.Unlock()
		switch r.URL.Path {
		case "/api/tags":
			w.Header().Set("Content-Type", "application/json")
			_, _ = io.WriteString(w, `{"models":[{"name":"qwen3:14b"}]}`)
		case "/api/ps":
			w.Header().Set("Content-Type", "application/json")
			_, _ = io.WriteString(w, `{"models":[{"name":"qwen3:14b","size_vram":9663676416}]}`)
		case "/api/pull":
			w.Header().Set("Content-Type", "application/x-ndjson")
			_, _ = io.WriteString(w, "{\"status\":\"pulling manifest\"}\n{\"status\":\"success\"}\n")
		case "/api/delete", "/api/generate":
			_, _ = io.WriteString(w, `{}`)
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	t.Cleanup(rec.srv.Close)
	return rec
}

func (o *recordingOllama) requests() []seenRequest {
	o.mu.Lock()
	defer o.mu.Unlock()
	return append([]seenRequest(nil), o.seen...)
}

func (o *recordingOllama) server() *server {
	return &server{Deps: Deps{Ollama: proxy.New(o.srv.URL, 3*time.Second)}}
}

// clientNoise is everything a client could try to smuggle along: the three
// headers the generic proxy copies upstream, and one it never did.
func clientNoise(r *http.Request) *http.Request {
	r.Header.Set("Content-Type", "text/plain; note=secret-in-content-type")
	r.Header.Set("Accept", "application/secret-in-accept")
	r.Header.Set("X-Request-ID", "secret-in-request-id")
	r.Header.Set("X-Anything", "secret-in-other-header")
	return r
}

func assertNoClientData(t *testing.T, got seenRequest) {
	t.Helper()
	if got.Query != "" {
		t.Errorf("query reached Ollama: %q", got.Query)
	}
	for _, name := range []string{"Accept", "X-Request-ID", "X-Anything"} {
		if v := got.Header.Get(name); v != "" {
			t.Errorf("client header %s reached Ollama: %q", name, v)
		}
	}
	for name, values := range got.Header {
		if strings.Contains(strings.Join(values, " "), "secret") {
			t.Errorf("client data reached Ollama in header %s: %q", name, values)
		}
	}
	if strings.Contains(got.Body, "secret") {
		t.Errorf("client data reached Ollama in the body: %q", got.Body)
	}
}

func TestModelListRoutesSendNothingOfTheClients(t *testing.T) {
	for _, tc := range []struct {
		name     string
		route    string
		upstream string
		call     func(*server, http.ResponseWriter, *http.Request)
		want     string
	}{
		{"models", "/api/v1/models", "/api/tags", (*server).handleModels, "qwen3:14b"},
		{"running", "/api/v1/models/running", "/api/ps", (*server).handleModelsRunning, "size_vram"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			up := newRecordingOllama(t)
			rec := httptest.NewRecorder()
			req := clientNoise(httptest.NewRequest(http.MethodGet, tc.route, strings.NewReader(`{"prompt":"secret conversation"}`)))
			tc.call(up.server(), rec, req)

			if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), tc.want) {
				t.Fatalf("status = %d, body = %q", rec.Code, rec.Body.String())
			}
			seen := up.requests()
			if len(seen) != 1 {
				t.Fatalf("Ollama saw %d requests, want 1", len(seen))
			}
			got := seen[0]
			if got.Method != http.MethodGet || got.Path != tc.upstream {
				t.Errorf("Ollama saw %s %s, want GET %s", got.Method, got.Path, tc.upstream)
			}
			if got.Body != "" {
				t.Errorf("a body reached Ollama on a list route: %q", got.Body)
			}
			if ct := got.Header.Get("Content-Type"); ct != "" {
				t.Errorf("Content-Type reached Ollama on a list route: %q", ct)
			}
			assertNoClientData(t, got)
		})
	}
}

func TestModelListRoutesKeepHeadAsHead(t *testing.T) {
	up := newRecordingOllama(t)
	rec := httptest.NewRecorder()
	up.server().handleModels(rec, httptest.NewRequest(http.MethodHead, "/api/v1/models", nil))
	seen := up.requests()
	if len(seen) != 1 || seen[0].Method != http.MethodHead || seen[0].Path != "/api/tags" {
		t.Fatalf("Ollama saw %+v, want one HEAD /api/tags", seen)
	}
}

func TestManagementRoutesRefuseAQueryString(t *testing.T) {
	for _, tc := range []struct {
		name   string
		method string
		route  string
		body   string
		call   func(*server, http.ResponseWriter, *http.Request)
	}{
		{"models", http.MethodGet, "/api/v1/models", "", (*server).handleModels},
		{"running", http.MethodGet, "/api/v1/models/running", "", (*server).handleModelsRunning},
		{"pull", http.MethodPost, "/api/v1/models/pull", `{"model":"llama3.2:3b"}`, (*server).handleModelsPull},
		{"delete", http.MethodDelete, "/api/v1/models/delete", `{"model":"llama3.2:3b"}`, (*server).handleModelsDelete},
	} {
		t.Run(tc.name, func(t *testing.T) {
			up := newRecordingOllama(t)
			rec := httptest.NewRecorder()
			req := httptest.NewRequest(tc.method, tc.route+"?note=secret+conversation", strings.NewReader(tc.body))
			tc.call(up.server(), rec, req)
			assertRefused(t, rec, http.StatusBadRequest, managementUnexpectedQuery)
			if n := len(up.requests()); n != 0 {
				t.Fatalf("Ollama saw %d requests after a refusal, want 0", n)
			}
		})
	}
}

func assertRefused(t *testing.T, rec *httptest.ResponseRecorder, status int, reason string) {
	t.Helper()
	if rec.Code != status {
		t.Fatalf("status = %d, want %d (body %q)", rec.Code, status, rec.Body.String())
	}
	var body struct {
		Error  string `json:"error"`
		Reason string `json:"reason"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("refusal is not JSON: %v (%q)", err, rec.Body.String())
	}
	if body.Reason != reason {
		t.Errorf("reason = %q, want %q", body.Reason, reason)
	}
	if !strings.HasSuffix(body.Error, "; nothing was sent") {
		t.Errorf("error = %q, want it to end with \"; nothing was sent\"", body.Error)
	}
	if strings.Contains(rec.Body.String(), "secret") {
		t.Errorf("the refusal echoes client data: %q", rec.Body.String())
	}
}

func TestPullAndDeleteSendOnlyTheValidatedName(t *testing.T) {
	// The same name written four ways. Ollama must receive the same bytes each
	// time: the backend's own encoding of the validated name.
	bodies := []string{
		`{"model":"llama3.2:3b"}`,
		"  {\n\t\"model\" :  \"llama3.2:3b\"\n}\n",
		`{"model":"llama3.2:3b"}`,
		`{"model":"llama3.2:3b"}` + strings.Repeat(" ", 200),
	}
	for _, tc := range []struct {
		name     string
		method   string
		route    string
		upstream string
		call     func(*server, http.ResponseWriter, *http.Request)
	}{
		{"pull", http.MethodPost, "/api/v1/models/pull", "/api/pull", (*server).handleModelsPull},
		{"delete", http.MethodDelete, "/api/v1/models/delete", "/api/delete", (*server).handleModelsDelete},
	} {
		for _, body := range bodies {
			t.Run(tc.name, func(t *testing.T) {
				up := newRecordingOllama(t)
				rec := httptest.NewRecorder()
				tc.call(up.server(), rec, clientNoise(httptest.NewRequest(tc.method, tc.route, strings.NewReader(body))))

				if rec.Code != http.StatusOK {
					t.Fatalf("status = %d, body = %q", rec.Code, rec.Body.String())
				}
				seen := up.requests()
				if len(seen) != 1 {
					t.Fatalf("Ollama saw %d requests, want 1", len(seen))
				}
				got := seen[0]
				if got.Method != tc.method || got.Path != tc.upstream {
					t.Errorf("Ollama saw %s %s, want %s %s", got.Method, got.Path, tc.method, tc.upstream)
				}
				if got.Body != `{"model":"llama3.2:3b"}` {
					t.Errorf("Ollama received %q, want exactly the rebuilt body", got.Body)
				}
				if ct := got.Header.Get("Content-Type"); ct != "application/json" {
					t.Errorf("Content-Type = %q, want the backend's own application/json", ct)
				}
				assertNoClientData(t, got)
			})
		}
	}
}

func TestPullStreamsProgressThrough(t *testing.T) {
	up := newRecordingOllama(t)
	rec := httptest.NewRecorder()
	up.server().handleModelsPull(rec, httptest.NewRequest(http.MethodPost, "/api/v1/models/pull", strings.NewReader(`{"model":"hf.co/org/repo:Q4_K_M"}`)))
	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d", rec.Code)
	}
	lines := strings.Split(strings.TrimSpace(rec.Body.String()), "\n")
	if len(lines) != 2 || !strings.Contains(lines[1], "success") {
		t.Fatalf("progress lines = %q", lines)
	}
	if got := up.requests()[0].Body; got != `{"model":"hf.co/org/repo:Q4_K_M"}` {
		t.Errorf("Ollama received %q", got)
	}
}

func TestPullAndDeleteRefuseEverythingElse(t *testing.T) {
	long := strings.Repeat("m", 101)
	cases := []struct {
		name   string
		body   string
		status int
		reason string
	}{
		{"extra key", `{"model":"m","insecure":true}`, 400, managementInvalidBody},
		{"conversation beside the model", `{"model":"m","prompt":"secret conversation"}`, 400, managementInvalidBody},
		{"only another key", `{"name":"m"}`, 400, managementInvalidBody},
		{"key in another case", `{"MODEL":"m"}`, 400, managementInvalidBody},
		{"duplicate key", `{"model":"a","model":"b"}`, 400, managementInvalidBody},
		{"null model", `{"model":null}`, 400, managementInvalidBody},
		{"numeric model", `{"model":42}`, 400, managementInvalidBody},
		{"array model", `{"model":["m"]}`, 400, managementInvalidBody},
		{"object model", `{"model":{"secret":"x"}}`, 400, managementInvalidBody},
		{"empty object", `{}`, 400, managementInvalidBody},
		{"array body", `["m"]`, 400, managementInvalidBody},
		{"string body", `"m"`, 400, managementInvalidBody},
		{"empty body", ``, 400, managementInvalidBody},
		{"not json", `model=m`, 400, managementInvalidBody},
		{"second object", `{"model":"m"} {"prompt":"secret"}`, 400, managementInvalidBody},
		{"trailing text", `{"model":"m"} secret`, 400, managementInvalidBody},
		{"unterminated", `{"model":"m"`, 400, managementInvalidBody},
		{"too large", `{"model":"m"}` + strings.Repeat(" ", managementMaxBody), 413, managementInvalidBody},
		{"empty name", `{"model":""}`, 400, managementInvalidModel},
		{"space in name", `{"model":"secret conversation"}`, 400, managementInvalidModel},
		{"newline in name", `{"model":"m\nsecret"}`, 400, managementInvalidModel},
		{"query in name", `{"model":"m?x=secret"}`, 400, managementInvalidModel},
		{"fragment in name", `{"model":"m#secret"}`, 400, managementInvalidModel},
		{"at sign in name", `{"model":"user@secret/m"}`, 400, managementInvalidModel},
		{"non-ascii name", `{"model":"modél"}`, 400, managementInvalidModel},
		{"escaped space in name", `{"model":"m secret"}`, 400, managementInvalidModel},
		{"101 characters", `{"model":"` + long + `"}`, 400, managementInvalidModel},
	}
	for _, route := range []struct {
		name   string
		method string
		path   string
		call   func(*server, http.ResponseWriter, *http.Request)
	}{
		{"pull", http.MethodPost, "/api/v1/models/pull", (*server).handleModelsPull},
		{"delete", http.MethodDelete, "/api/v1/models/delete", (*server).handleModelsDelete},
	} {
		for _, tc := range cases {
			t.Run(route.name+"/"+tc.name, func(t *testing.T) {
				up := newRecordingOllama(t)
				rec := httptest.NewRecorder()
				route.call(up.server(), rec, httptest.NewRequest(route.method, route.path, strings.NewReader(tc.body)))
				assertRefused(t, rec, tc.status, tc.reason)
				if n := len(up.requests()); n != 0 {
					t.Fatalf("Ollama saw %d requests after a refusal, want 0", n)
				}
			})
		}
	}
}

func TestAHundredCharacterNameIsAccepted(t *testing.T) {
	name := strings.Repeat("m", 100)
	up := newRecordingOllama(t)
	rec := httptest.NewRecorder()
	up.server().handleModelsDelete(rec, httptest.NewRequest(http.MethodDelete, "/api/v1/models/delete", strings.NewReader(`{"model":"`+name+`"}`)))
	if rec.Code != http.StatusOK || len(up.requests()) != 1 {
		t.Fatalf("status = %d, requests = %d", rec.Code, len(up.requests()))
	}
}

// Unload builds its requests from the daemon's own list. This pins that the
// client's query, body and headers play no part in what the daemon receives.
func TestUnloadSendsNothingOfTheClients(t *testing.T) {
	up := newRecordingOllama(t)
	rec := httptest.NewRecorder()
	req := clientNoise(httptest.NewRequest(http.MethodPost, "/api/v1/models/unload?prompt=secret", strings.NewReader(`{"model":"other","prompt":"secret conversation"}`)))
	up.server().handleModelsUnload(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %q", rec.Code, rec.Body.String())
	}
	seen := up.requests()
	if len(seen) != 2 || seen[0].Path != "/api/ps" || seen[1].Path != "/api/generate" {
		t.Fatalf("Ollama saw %+v, want /api/ps then /api/generate", seen)
	}
	for _, got := range seen {
		assertNoClientData(t, got)
	}
	var sent map[string]any
	if err := json.Unmarshal([]byte(seen[1].Body), &sent); err != nil {
		t.Fatalf("unload body is not JSON: %v", err)
	}
	if len(sent) != 3 || sent["model"] != "qwen3:14b" || sent["prompt"] != "" || sent["keep_alive"] != float64(0) {
		t.Errorf("unload body = %v, want the daemon's own model name, an empty prompt and keep_alive 0", sent)
	}
}

func TestManagementRoutesWithoutAModelServer(t *testing.T) {
	s := &server{}
	rec := httptest.NewRecorder()
	s.handleModels(rec, httptest.NewRequest(http.MethodGet, "/api/v1/models", nil))
	if rec.Code != http.StatusBadGateway {
		t.Fatalf("status = %d, want 502", rec.Code)
	}
}

// The worker's pull_model and delete_model tools validate the name with
// _MODEL_NAME (worker/app/tools.py). Both ways into pull and delete must accept
// the same names, so the two patterns are kept identical.
func TestManagementModelNameMatchesTheWorker(t *testing.T) {
	raw, err := os.ReadFile("../../../worker/app/tools.py")
	if err != nil {
		t.Fatalf("read the worker's tools: %v", err)
	}
	m := regexp.MustCompile(`(?m)^_MODEL_NAME = re\.compile\(r"([^"]+)"\)$`).FindSubmatch(raw)
	if m == nil {
		t.Fatal("_MODEL_NAME not found in worker/app/tools.py")
	}
	if got, want := managementModelName.String(), string(m[1]); got != want {
		t.Fatalf("backend grammar %q differs from the worker's %q", got, want)
	}
}
