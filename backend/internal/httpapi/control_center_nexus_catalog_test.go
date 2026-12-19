package httpapi

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"modelrig/internal/auth"
	"modelrig/internal/config"
	"modelrig/internal/proxy"
	"modelrig/internal/store"
)

func validNexusCatalogJSON() string {
	return `{"schema":"kaliv-control-center-nexus-catalog/v1","state":"imported","reason":null,` +
		`"execution":"none","signed":false,"source_id":"5da726bf-f16d-47df-8a00-a0fcfee05d29",` +
		`"generation":1,"generated_at":"2026-12-19T16:30:00Z","imported_at":"2026-12-19T17:00:00Z",` +
		`"age_seconds":90,"total":1,"capabilities":[{"capability_id":"weather.current.read",` +
		`"display_name":"Current weather","operation":"read","reviewer":"anders","active":false}],` +
		`"production_activation":false}`
}

// mutatedNexusCatalog changes one field of an otherwise valid payload, so a
// fail-closed case can only fail for the rule it names.
func mutatedNexusCatalog(t *testing.T, mutate func(map[string]any)) string {
	t.Helper()
	var payload map[string]any
	if err := json.Unmarshal([]byte(validNexusCatalogJSON()), &payload); err != nil {
		t.Fatal(err)
	}
	mutate(payload)
	out, err := json.Marshal(payload)
	if err != nil {
		t.Fatal(err)
	}
	return string(out)
}

func nexusCatalogServer(t *testing.T, status int, body string, calls *atomic.Int32) *httptest.Server {
	t.Helper()
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if calls != nil {
			calls.Add(1)
		}
		if r.Method != http.MethodGet || r.URL.Path != "/control-center/nexus-catalog" || r.URL.RawQuery != "" {
			t.Errorf("unexpected upstream request %s %s?%s", r.Method, r.URL.Path, r.URL.RawQuery)
		}
		w.WriteHeader(status)
		_, _ = w.Write([]byte(body))
	}))
}

func TestControlCenterNexusCatalogProxyStampsAndForwards(t *testing.T) {
	var calls atomic.Int32
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if r.URL.Path != "/control-center/nexus-catalog" || r.URL.RawQuery != "" {
			t.Errorf("unexpected upstream %s?%s", r.URL.Path, r.URL.RawQuery)
		}
		if got := r.Header.Get("X-Kaliv-Backend-Version"); got != config.Version {
			t.Errorf("backend version = %q", got)
		}
		observed, err := strconv.ParseFloat(r.Header.Get("X-Kaliv-Backend-Observed-At"), 64)
		if err != nil || time.Since(time.Unix(0, int64(observed*1e9))) > 5*time.Second {
			t.Errorf("invalid observation stamp %q", r.Header.Get("X-Kaliv-Backend-Observed-At"))
		}
		_, _ = w.Write([]byte(validNexusCatalogJSON()))
	}))
	defer upstream.Close()

	s := &server{Deps: Deps{Worker: proxy.New(upstream.URL, time.Second)}}
	req := httptest.NewRequest(http.MethodGet, "/api/v1/control-center/nexus-catalog?spoof=1", nil)
	req.Header.Set("X-Kaliv-Backend-Version", "client-spoof")
	rec := httptest.NewRecorder()
	s.handleControlCenterNexusCatalog(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	if calls.Load() != 1 || rec.Header().Get("Cache-Control") != "no-store" {
		t.Fatalf("calls=%d cache=%q", calls.Load(), rec.Header().Get("Cache-Control"))
	}
	var payload map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &payload); err != nil {
		t.Fatal(err)
	}
	if payload["execution"] != "none" || payload["total"] != float64(1) {
		t.Fatalf("unexpected payload %#v", payload)
	}
}

func TestControlCenterNexusCatalogAllowsLargeCatalogs(t *testing.T) {
	// Above the 1 MiB status limit, below the catalog limit.
	big := strings.Replace(validNexusCatalogJSON(), `"display_name":"Current weather"`,
		`"display_name":"`+strings.Repeat("x", 1<<20)+`"`, 1)
	upstream := nexusCatalogServer(t, http.StatusOK, big, nil)
	defer upstream.Close()
	s := &server{Deps: Deps{Worker: proxy.New(upstream.URL, time.Second)}}
	rec := httptest.NewRecorder()
	s.handleControlCenterNexusCatalog(rec, httptest.NewRequest(http.MethodGet, "/", nil))
	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d", rec.Code)
	}
}

func TestControlCenterNexusCatalogProxyFailsClosed(t *testing.T) {
	valid := validNexusCatalogJSON()
	tests := []struct {
		name   string
		status int
		body   string
		worker bool
	}{
		{name: "missing worker"},
		{name: "upstream error", worker: true, status: http.StatusInternalServerError, body: `secret worker failure`},
		{name: "malformed json", worker: true, status: http.StatusOK, body: `{not-json`},
		{name: "wrong schema", worker: true, status: http.StatusOK, body: `{"schema":"evil/v9","secret":"do not leak"}`},
		{name: "oversized", worker: true, status: http.StatusOK, body: strings.Repeat("x", maxControlCenterNexusCatalogBytes+1)},
		{name: "execution claimed", worker: true, status: http.StatusOK, body: strings.Replace(valid, `"execution":"none"`, `"execution":"allowed"`, 1)},
		{name: "execution missing", worker: true, status: http.StatusOK, body: strings.Replace(valid, `"execution":"none",`, ``, 1)},
		{name: "signed claimed", worker: true, status: http.StatusOK, body: strings.Replace(valid, `"signed":false`, `"signed":true`, 1)},
		{name: "activation claimed", worker: true, status: http.StatusOK, body: strings.Replace(valid, `"production_activation":false`, `"production_activation":true`, 1)},
		{name: "active entry", worker: true, status: http.StatusOK, body: strings.Replace(valid, `"active":false`, `"active":true`, 1)},
		{name: "entry without active", worker: true, status: http.StatusOK, body: strings.Replace(valid, `,"active":false`, ``, 1)},
		{name: "secret_ref leaked", worker: true, status: http.StatusOK, body: strings.Replace(valid, `"active":false`, `"active":false,"secret_ref":"vault://x"`, 1)},
		{name: "unknown state", worker: true, status: http.StatusOK, body: strings.Replace(valid, `"state":"imported"`, `"state":"live"`, 1)},
		{name: "other schema, otherwise valid", worker: true, status: http.StatusOK, body: mutatedNexusCatalog(t, func(p map[string]any) { p["schema"] = "kaliv-control-center-nexus-catalog/v2" })},
		{name: "capabilities not a list", worker: true, status: http.StatusOK, body: mutatedNexusCatalog(t, func(p map[string]any) { p["capabilities"] = map[string]any{} })},
		{name: "entry not an object", worker: true, status: http.StatusOK, body: mutatedNexusCatalog(t, func(p map[string]any) { p["capabilities"] = []any{"weather"} })},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			s := &server{}
			if tc.worker {
				upstream := nexusCatalogServer(t, tc.status, tc.body, nil)
				defer upstream.Close()
				s.Worker = proxy.New(upstream.URL, time.Second)
			}
			rec := httptest.NewRecorder()
			s.handleControlCenterNexusCatalog(rec, httptest.NewRequest(http.MethodGet, "/", nil))
			if rec.Code != http.StatusBadGateway {
				t.Fatalf("status = %d, want 502; body=%s", rec.Code, rec.Body.String())
			}
			got := rec.Body.String()
			if !strings.Contains(got, controlCenterNexusCatalogError) || strings.Contains(got, "secret") || strings.Contains(got, "vault") {
				t.Fatalf("unexpected error body: %s", got)
			}
		})
	}
}

func TestControlCenterNexusCatalogRouteRequiresBearerToken(t *testing.T) {
	var workerCalls atomic.Int32
	upstream := nexusCatalogServer(t, http.StatusOK, validNexusCatalogJSON(), &workerCalls)
	defer upstream.Close()

	st, err := store.Open(t.TempDir() + "/devices.json")
	if err != nil {
		t.Fatal(err)
	}
	const token = "paired-control-center-nexus-catalog-token"
	if err := st.AddDevice(store.Device{
		ID: "nexus-catalog-device", Name: "test desktop", TokenHash: auth.Hash(token),
		CreatedAt: time.Now(), LastSeen: time.Now(),
	}); err != nil {
		t.Fatal(err)
	}
	handler := New(Deps{Cfg: config.Default(), Store: st, Worker: proxy.New(upstream.URL, time.Second)})

	unauthorized := httptest.NewRecorder()
	handler.ServeHTTP(unauthorized, httptest.NewRequest(http.MethodGet, "/api/v1/control-center/nexus-catalog", nil))
	if unauthorized.Code != http.StatusUnauthorized || workerCalls.Load() != 0 {
		t.Fatalf("unauthorized status = %d, worker calls = %d", unauthorized.Code, workerCalls.Load())
	}
	req := httptest.NewRequest(http.MethodGet, "/api/v1/control-center/nexus-catalog", nil)
	req.Header.Set("Authorization", "Bearer "+token)
	authorized := httptest.NewRecorder()
	handler.ServeHTTP(authorized, req)
	if authorized.Code != http.StatusOK || workerCalls.Load() != 1 {
		t.Fatalf("authorized status = %d, worker calls = %d", authorized.Code, workerCalls.Load())
	}
	for _, method := range []string{http.MethodPost, http.MethodPut, http.MethodDelete} {
		r := httptest.NewRequest(method, "/api/v1/control-center/nexus-catalog", nil)
		r.Header.Set("Authorization", "Bearer "+token)
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, r)
		if rec.Code == http.StatusOK {
			t.Fatalf("%s must not be served", method)
		}
	}
}
