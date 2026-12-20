package httpapi

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"reflect"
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

const nexusMarker = "MARKER-MUST-NOT-LEAK"

// The worker's real projection of the KalivNexus fixture (tests/fixtures), shared
// with the worker and desktop tests (#2648 review N9).
func nexusProjection(t *testing.T) string {
	t.Helper()
	raw, err := os.ReadFile("../../../tests/fixtures/nexus_catalog_projection_v1.json")
	if err != nil {
		t.Fatal(err)
	}
	return string(raw)
}

// A worker-produced projection with cleaned text and review times without and
// with six fraction digits (#2648 review P2.2a).
func nexusEdgeProjection(t *testing.T) string {
	t.Helper()
	raw, err := os.ReadFile("../../../tests/fixtures/nexus_catalog_projection_v1_edge.json")
	if err != nil {
		t.Fatal(err)
	}
	return string(raw)
}

func unavailableNexusProjection(t *testing.T, reason any) string {
	return mutateNexusProjection(t, func(p map[string]any) {
		p["state"], p["reason"] = "unavailable", reason
		for _, key := range []string{"source_id", "generation", "generated_at", "imported_at", "age_seconds"} {
			p[key] = nil
		}
		p["capabilities"], p["total"] = []any{}, 0
	})
}

func mutateNexusProjection(t *testing.T, mutate func(map[string]any)) string {
	t.Helper()
	var payload map[string]any
	if err := json.Unmarshal([]byte(nexusProjection(t)), &payload); err != nil {
		t.Fatal(err)
	}
	mutate(payload)
	// Like the worker's compact JSON: no HTML escaping.
	var out bytes.Buffer
	encoder := json.NewEncoder(&out)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(payload); err != nil {
		t.Fatal(err)
	}
	return out.String()
}

func nexusEntry(p map[string]any, index int) map[string]any {
	return p["capabilities"].([]any)[index].(map[string]any)
}

func emptyNexusProjection(t *testing.T, reason any) string {
	return mutateNexusProjection(t, func(p map[string]any) {
		p["state"], p["reason"] = "empty", reason
		for _, key := range []string{"source_id", "generation", "generated_at", "imported_at", "age_seconds"} {
			p[key] = nil
		}
		p["capabilities"], p["total"] = []any{}, 0
	})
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

func callNexusCatalog(t *testing.T, status int, body string) *httptest.ResponseRecorder {
	t.Helper()
	upstream := nexusCatalogServer(t, status, body, nil)
	defer upstream.Close()
	s := &server{Deps: Deps{Worker: proxy.New(upstream.URL, time.Second)}}
	rec := httptest.NewRecorder()
	s.handleControlCenterNexusCatalog(rec, httptest.NewRequest(http.MethodGet, "/api/v1/control-center/nexus-catalog", nil))
	return rec
}

func assertNexusRefused(t *testing.T, rec *httptest.ResponseRecorder) {
	t.Helper()
	if rec.Code != http.StatusBadGateway {
		t.Fatalf("status = %d, want 502; body=%s", rec.Code, rec.Body.String())
	}
	got := rec.Body.String()
	if !strings.Contains(got, controlCenterNexusCatalogError) || strings.Contains(got, nexusMarker) ||
		strings.Contains(got, "vault") || strings.Contains(got, "RuntimeError") {
		t.Fatalf("unexpected error body: %s", got)
	}
}

func TestControlCenterNexusCatalogForwardsTheClosedProjection(t *testing.T) {
	rec := callNexusCatalog(t, http.StatusOK, nexusProjection(t))
	if rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != "no-store" {
		t.Fatalf("status = %d cache=%q body=%s", rec.Code, rec.Header().Get("Cache-Control"), rec.Body.String())
	}
	var got, want map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &got); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal([]byte(nexusProjection(t)), &want); err != nil {
		t.Fatal(err)
	}
	gotJSON, _ := json.Marshal(got)
	wantJSON, _ := json.Marshal(want)
	if !bytes.Equal(gotJSON, wantJSON) {
		t.Fatalf("projection changed in transit:\n got %s\nwant %s", gotJSON, wantJSON)
	}
}

func TestControlCenterNexusCatalogAcceptsEveryWorkerProducedProjection(t *testing.T) {
	for name, body := range map[string]string{"fixture": nexusProjection(t), "edge": nexusEdgeProjection(t)} {
		t.Run(name, func(t *testing.T) {
			rec := callNexusCatalog(t, http.StatusOK, body)
			if rec.Code != http.StatusOK {
				t.Fatalf("status = %d body=%s", rec.Code, rec.Body.String())
			}
			var got, want any
			_ = json.Unmarshal(rec.Body.Bytes(), &got)
			_ = json.Unmarshal([]byte(body), &want)
			gotJSON, _ := json.Marshal(got)
			wantJSON, _ := json.Marshal(want)
			if !bytes.Equal(gotJSON, wantJSON) {
				t.Fatalf("projection changed in transit:\n got %s\nwant %s", gotJSON, wantJSON)
			}
		})
	}
}

func TestControlCenterNexusCatalogStampsTheUpstreamRequest(t *testing.T) {
	var calls atomic.Int32
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if r.URL.Path != "/control-center/nexus-catalog" || r.URL.RawQuery != "" || r.Header.Get("Authorization") != "" {
			t.Errorf("unexpected upstream %s?%s auth=%q", r.URL.Path, r.URL.RawQuery, r.Header.Get("Authorization"))
		}
		if got := r.Header.Get("X-Kaliv-Backend-Version"); got != config.Version {
			t.Errorf("backend version = %q", got)
		}
		observed, err := strconv.ParseFloat(r.Header.Get("X-Kaliv-Backend-Observed-At"), 64)
		if err != nil || time.Since(time.Unix(0, int64(observed*1e9))) > 5*time.Second {
			t.Errorf("invalid observation stamp %q", r.Header.Get("X-Kaliv-Backend-Observed-At"))
		}
		_, _ = w.Write([]byte(nexusProjection(t)))
	}))
	defer upstream.Close()
	s := &server{Deps: Deps{Worker: proxy.New(upstream.URL, time.Second)}}
	req := httptest.NewRequest(http.MethodGet, "/api/v1/control-center/nexus-catalog?spoof=1", nil)
	req.Header.Set("X-Kaliv-Backend-Version", "client-spoof")
	req.Header.Set("Authorization", "Bearer client-token")
	rec := httptest.NewRecorder()
	s.handleControlCenterNexusCatalog(rec, req)
	if rec.Code != http.StatusOK || calls.Load() != 1 {
		t.Fatalf("status = %d calls=%d", rec.Code, calls.Load())
	}
}

// P1.1: nothing outside the closed projection crosses the API boundary.
func TestControlCenterNexusCatalogNeverForwardsFieldsOutsideTheProjection(t *testing.T) {
	cases := map[string]string{
		"top-level secret_ref": mutateNexusProjection(t, func(p map[string]any) { p["secret_ref"] = nexusMarker }),
		"top-level diagnostic": mutateNexusProjection(t, func(p map[string]any) { p["debug"] = map[string]any{"x": nexusMarker} }),
		"object as description": mutateNexusProjection(t, func(p map[string]any) {
			nexusEntry(p, 0)["description"] = map[string]any{"secret_ref": nexusMarker}
		}),
		"secret_ref in a later entry":    mutateNexusProjection(t, func(p map[string]any) { nexusEntry(p, 1)["secret_ref"] = nexusMarker }),
		"extra field in a later entry":   mutateNexusProjection(t, func(p map[string]any) { nexusEntry(p, 1)["note"] = nexusMarker }),
		"missing field in a later entry": mutateNexusProjection(t, func(p map[string]any) { delete(nexusEntry(p, 1), "reviewer") }),
		"array as reviewer":              mutateNexusProjection(t, func(p map[string]any) { nexusEntry(p, 1)["reviewer"] = []any{nexusMarker} }),
		"object as a host":               mutateNexusProjection(t, func(p map[string]any) { nexusEntry(p, 1)["allowed_hosts"] = []any{map[string]any{"h": nexusMarker}} }),
		"trailing data":                  nexusProjection(t) + `{"secret_ref":"` + nexusMarker + `"}`,
	}
	for name, body := range cases {
		t.Run(name, func(t *testing.T) { assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, body)) })
	}
}

// P1.1: external reasons are reduced to safe tokens.
func TestControlCenterNexusCatalogReducesReasonsToSafeTokens(t *testing.T) {
	accepted := map[string]string{
		"provider_error:RuntimeError":  "provider_error",
		"store_error:OperationalError": "store_error",
		"stored_state_inconsistent":    "stored_state_inconsistent",
		"stored_snapshot_invalid":      "stored_snapshot_invalid",
	}
	for raw, token := range accepted {
		rec := callNexusCatalog(t, http.StatusOK, unavailableNexusProjection(t, raw))
		if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), `"reason":"`+token+`"`) ||
			strings.Contains(rec.Body.String(), "Error\"") {
			t.Fatalf("%s: status=%d body=%s", raw, rec.Code, rec.Body.String())
		}
	}
	for _, reason := range []string{"no_snapshot_imported", "catalog_reset_or_empty"} {
		if rec := callNexusCatalog(t, http.StatusOK, emptyNexusProjection(t, reason)); rec.Code != http.StatusOK {
			t.Fatalf("empty/%s: status=%d", reason, rec.Code)
		}
	}
	// Unknown reasons, wrong JSON types, and valid tokens under the wrong state (N14).
	for _, reason := range []any{"unknown_reason", nexusMarker, nil, 7, "stored_state_inconsistent", "provider_error"} {
		assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, emptyNexusProjection(t, reason)))
	}
	for _, reason := range []any{"no_snapshot_imported", "catalog_reset_or_empty", nil} {
		assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, unavailableNexusProjection(t, reason)))
	}
}

// P2.1: duplicate keys in either order and JSON types other than the contract's.
func TestControlCenterNexusCatalogRefusesAmbiguousOrMistypedFields(t *testing.T) {
	base := nexusProjection(t)
	cases := map[string]string{
		"active true then false": strings.Replace(base, `"active": false`, `"active": true, "active": false`, 1),
		"active false then true": strings.Replace(base, `"active": false`, `"active": false, "active": true`, 1),
		"signed twice":           strings.Replace(base, `"signed": false`, `"signed": true, "signed": false`, 1),
		"execution twice":        strings.Replace(base, `"execution": "none"`, `"execution": "run", "execution": "none"`, 1),
		"signed as string":       strings.Replace(base, `"signed": false`, `"signed": "false"`, 1),
		"active as string":       strings.Replace(base, `"active": false`, `"active": "false"`, 1),
		"active as null":         strings.Replace(base, `"active": false`, `"active": null`, 1),
		"transfer as string":     strings.Replace(base, `"external_transfer": true`, `"external_transfer": "true"`, 1),
		"activation as 0":        strings.Replace(base, `"production_activation": false`, `"production_activation": 0`, 1),
		"generation as string":   strings.Replace(base, `"generation": 1`, `"generation": "1"`, 1),
		"generation as float":    strings.Replace(base, `"generation": 1`, `"generation": 1.0`, 1),
		"generation exponent":    strings.Replace(base, `"generation": 1`, `"generation": 1e0`, 1),
		"generation overflow":    strings.Replace(base, `"generation": 1`, `"generation": 9223372036854775808`, 1),
		"total as string":        strings.Replace(base, `"total": 2`, `"total": "2"`, 1),
		"signed true alone":      strings.Replace(base, `"signed": false`, `"signed": true`, 1),
		"execution other alone":  strings.Replace(base, `"execution": "none"`, `"execution": "run"`, 1),
		"activation true alone":  strings.Replace(base, `"production_activation": false`, `"production_activation": true`, 1),
	}
	for name, body := range cases {
		t.Run(name, func(t *testing.T) {
			if body == base {
				t.Fatal("mutation did not apply")
			}
			assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, body))
		})
	}
}

// P2.2: identifiers, times and text follow the producer's rules, in every entry.
func TestControlCenterNexusCatalogValidatesDisplayedFields(t *testing.T) {
	cases := map[string]func(map[string]any){
		"bidi in capability_id":    func(p map[string]any) { nexusEntry(p, 1)["capability_id"] = "weather.current\u202e.read" },
		"tag char in provider_id":  func(p map[string]any) { nexusEntry(p, 1)["provider_id"] = "example-weather\U000E0001" },
		"tab in imported_at":       func(p map[string]any) { p["imported_at"] = "2026-12-19T17:00:00Z\t" },
		"offset generated_at":      func(p map[string]any) { p["generated_at"] = "2026-12-19T16:30:00+00:00" },
		"invalid date":             func(p map[string]any) { p["imported_at"] = "2026-02-30T10:00:00Z" },
		"bidi in reviewer":         func(p map[string]any) { nexusEntry(p, 1)["reviewer"] = "anders\u202e" },
		"bidi in description":      func(p map[string]any) { nexusEntry(p, 1)["description"] = "Aktuelt \u202evejr" },
		"impossible reviewed_at":   func(p map[string]any) { nexusEntry(p, 1)["reviewed_at"] = "2026-99-99T99:99:99Z" },
		"reviewed_at 30 February":  func(p map[string]any) { nexusEntry(p, 1)["reviewed_at"] = "2026-02-30T10:00:00.000Z" },
		"reviewed_at as text":      func(p map[string]any) { nexusEntry(p, 1)["reviewed_at"] = "ordinary text" },
		"tag char in display_name": func(p map[string]any) { nexusEntry(p, 1)["display_name"] = "Vejr\U000E0001" },
		"control char in reviewed_at": func(p map[string]any) {
			nexusEntry(p, 1)["reviewed_at"] = "2026-12-19T16:28:33.711Z\n"
		},
		"uppercase source_id": func(p map[string]any) { p["source_id"] = strings.ToUpper(p["source_id"].(string)) },
		"localhost host":      func(p map[string]any) { nexusEntry(p, 1)["allowed_hosts"] = []any{"localhost"} },
		"ip host":             func(p map[string]any) { nexusEntry(p, 1)["allowed_hosts"] = []any{"10.0.0.1"} },
		"duplicate hosts": func(p map[string]any) {
			nexusEntry(p, 1)["allowed_hosts"] = []any{"a.example.invalid", "a.example.invalid"}
		},
		"later entry active":    func(p map[string]any) { nexusEntry(p, 1)["active"] = true },
		"write without confirm": func(p map[string]any) { nexusEntry(p, 0)["approval"] = "modelrig_policy" },
		"bad manifest hash":     func(p map[string]any) { nexusEntry(p, 1)["manifest_sha256"] = strings.Repeat("A", 64) },
		"unsorted ids": func(p map[string]any) {
			caps := p["capabilities"].([]any)
			caps[0], caps[1] = caps[1], caps[0]
		},
		"total mismatch":     func(p map[string]any) { p["total"] = 3 },
		"imported reason":    func(p map[string]any) { p["reason"] = "no_snapshot_imported" },
		"imported no source": func(p map[string]any) { p["source_id"] = nil },
	}
	for name, mutate := range cases {
		t.Run(name, func(t *testing.T) {
			assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, mutateNexusProjection(t, mutate)))
		})
	}
	t.Run("empty state with entries", func(t *testing.T) {
		body := mutateNexusProjection(t, func(p map[string]any) {
			p["state"], p["reason"] = "empty", "no_snapshot_imported"
		})
		assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, body))
	})
}

// #2648 P2.2a round 3: one display-text rule in all three layers.
func TestControlCenterNexusCatalogDisplayTextRule(t *testing.T) {
	refused := map[string]func(map[string]any){
		"reviewer 100 spaces then x":     func(p map[string]any) { nexusEntry(p, 1)["reviewer"] = strings.Repeat(" ", 100) + "x" },
		"reviewer only separators":       func(p map[string]any) { nexusEntry(p, 1)["reviewer"] = "\u00a0\u2003 " },
		"reviewer with line separator":   func(p map[string]any) { nexusEntry(p, 1)["reviewer"] = "anders\u2028x" },
		"description with paragraph sep": func(p map[string]any) { nexusEntry(p, 1)["description"] = "Vejr\u2029nu" },
		"empty display_name":             func(p map[string]any) { nexusEntry(p, 1)["display_name"] = "" },
		"display_name over 100":          func(p map[string]any) { nexusEntry(p, 1)["display_name"] = strings.Repeat("\U0001d538", 101) },
	}
	for name, mutate := range refused {
		t.Run(name, func(t *testing.T) {
			assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, mutateNexusProjection(t, mutate)))
		})
	}
	for _, reviewer := range []string{"x" + strings.Repeat(" ", 99), "\u00a0anders\u00a0", strings.Repeat("\U0001d538", 100)} {
		body := mutateNexusProjection(t, func(p map[string]any) { nexusEntry(p, 1)["reviewer"] = reviewer })
		if rec := callNexusCatalog(t, http.StatusOK, body); rec.Code != http.StatusOK {
			t.Fatalf("reviewer %q: status %d", reviewer, rec.Code)
		}
	}
}

// #2648 P2.2b: ASCII digits, years 0001-9999, real dates and times.
func TestControlCenterNexusCatalogTimeRule(t *testing.T) {
	for _, value := range []string{"2026-12-19T16:28:33.\u0661Z", "\uff12\uff10\uff12\uff16-12-19T16:28:33Z",
		"0000-01-01T00:00:00.000Z", "2026-02-29T00:00:00Z", "2026-12-19T16:28:60Z", "2026-12-19T16:28:33.1234567Z"} {
		body := mutateNexusProjection(t, func(p map[string]any) { nexusEntry(p, 1)["reviewed_at"] = value })
		assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, body))
	}
	for _, key := range []string{"imported_at", "generated_at"} {
		for _, value := range []string{"0000-12-19T16:30:00Z", "\uff12\uff10\uff12\uff16-12-19T16:30:00Z"} {
			body := mutateNexusProjection(t, func(p map[string]any) { p[key] = value })
			assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, body))
		}
	}
	for _, value := range []string{"0001-01-01T00:00:00Z", "9999-12-31T23:59:59.999999Z", "2028-02-29T12:00:00.5Z"} {
		body := mutateNexusProjection(t, func(p map[string]any) { nexusEntry(p, 1)["reviewed_at"] = value })
		if rec := callNexusCatalog(t, http.StatusOK, body); rec.Code != http.StatusOK {
			t.Fatalf("reviewed_at %q: status %d", value, rec.Code)
		}
	}
}

// nearLimitNexusProjection: 500 entries, every text at its limit in 4-byte
// characters or HTML-special characters, ten long hosts each (#2648 P2.2c).
func nearLimitNexusProjection(t *testing.T) string {
	return mutateNexusProjection(t, func(p map[string]any) {
		template := nexusEntry(p, 1)
		label := strings.Repeat("a", 63)
		entries := make([]any, 0, 500)
		for n := 0; n < 500; n++ {
			entry := map[string]any{}
			for k, v := range template {
				entry[k] = v
			}
			entry["capability_id"] = fmt.Sprintf("cap.x%04d", n)
			entry["display_name"] = strings.Repeat("\U0001d538", 100)
			entry["description"] = strings.Repeat("<&>", 333) + "\U0001d538"
			entry["reviewer"] = strings.Repeat("\U0001d538", 100)
			hosts := []any{}
			for i := 0; i < 10; i++ {
				hosts = append(hosts, fmt.Sprintf("%s.%s.%s.h%03d.example.com", label, label, label, i))
			}
			entry["allowed_hosts"] = hosts
			entries = append(entries, entry)
		}
		p["capabilities"], p["total"] = entries, len(entries)
	})
}

func TestControlCenterNexusCatalogSizeContract(t *testing.T) {
	body := nearLimitNexusProjection(t)
	if len(body) < 2<<20 {
		t.Fatalf("near-limit projection is only %d bytes", len(body))
	}
	rec := callNexusCatalog(t, http.StatusOK, body)
	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d", rec.Code)
	}
	if rec.Body.Len() > maxControlCenterNexusCatalogBytes || rec.Body.Len() > len(body)+1 {
		t.Fatalf("output %d bytes for %d bytes in", rec.Body.Len(), len(body))
	}
	if strings.Contains(rec.Body.String(), `\u003c`) || strings.Contains(rec.Body.String(), `\u0026`) {
		t.Fatal("output is HTML-escaped, so it can grow past the desktop's limit")
	}
	saved := nexusCatalogOutputLimit
	nexusCatalogOutputLimit = rec.Body.Len() - 1
	defer func() { nexusCatalogOutputLimit = saved }()
	assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, body))
}

// P2.3: generations survive unchanged up to 2^63-1.
func TestControlCenterNexusCatalogKeepsGenerationsLossless(t *testing.T) {
	for _, generation := range []string{"9007199254740993", "9223372036854775807"} {
		t.Run(generation, func(t *testing.T) {
			body := strings.Replace(nexusProjection(t), `"generation": 1`, `"generation": `+generation, 1)
			rec := callNexusCatalog(t, http.StatusOK, body)
			if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), `"generation":`+generation+`,`) {
				t.Fatalf("status=%d body=%s", rec.Code, rec.Body.String())
			}
		})
	}
}

// P2.4: the answer comes from the configured worker or not at all.
func TestControlCenterNexusCatalogDoesNotFollowRedirects(t *testing.T) {
	var destinationCalls atomic.Int32
	destination := nexusCatalogServer(t, http.StatusOK, nexusProjection(t), &destinationCalls)
	defer destination.Close()
	for _, status := range []int{http.StatusMovedPermanently, http.StatusFound, http.StatusTemporaryRedirect, http.StatusPermanentRedirect} {
		t.Run(strconv.Itoa(status), func(t *testing.T) {
			worker := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				http.Redirect(w, r, destination.URL+"/control-center/nexus-catalog", status)
			}))
			defer worker.Close()
			s := &server{Deps: Deps{Worker: proxy.New(worker.URL, time.Second)}}
			rec := httptest.NewRecorder()
			s.handleControlCenterNexusCatalog(rec, httptest.NewRequest(http.MethodGet, "/", nil))
			assertNexusRefused(t, rec)
		})
	}
	if destinationCalls.Load() != 0 {
		t.Fatalf("redirect destination was contacted %d times", destinationCalls.Load())
	}
}

// N9: a valid body with a non-200 status, and the size limit with valid JSON.
func TestControlCenterNexusCatalogStatusAndSizeLimits(t *testing.T) {
	valid := nexusProjection(t)
	for _, status := range []int{http.StatusInternalServerError, http.StatusAccepted, http.StatusNoContent + 0} {
		assertNexusRefused(t, callNexusCatalog(t, status, valid))
	}
	padded := func(size int) string { return valid + strings.Repeat(" ", size-len(valid)) }
	if rec := callNexusCatalog(t, http.StatusOK, padded(maxControlCenterNexusCatalogBytes)); rec.Code != http.StatusOK {
		t.Fatalf("exactly at the limit: status %d", rec.Code)
	}
	assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, padded(maxControlCenterNexusCatalogBytes+1)))
}

func TestControlCenterNexusCatalogFailsClosedOnTransportErrors(t *testing.T) {
	assertNexusRefused(t, func() *httptest.ResponseRecorder {
		rec := httptest.NewRecorder()
		(&server{}).handleControlCenterNexusCatalog(rec, httptest.NewRequest(http.MethodGet, "/", nil))
		return rec
	}())
	assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, `{not-json`))
	assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, `[]`))
	assertNexusRefused(t, callNexusCatalog(t, http.StatusOK, "\xff\xfe"))
}

func TestControlCenterNexusCatalogRouteRequiresBearerToken(t *testing.T) {
	t.Setenv("KALIV_NEXUS_CATALOG_API", "1")
	var workerCalls atomic.Int32
	upstream := nexusCatalogServer(t, http.StatusOK, nexusProjection(t), &workerCalls)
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

	for _, header := range []string{"", "Bearer wrong-token", "Basic " + token} {
		req := httptest.NewRequest(http.MethodGet, "/api/v1/control-center/nexus-catalog", nil)
		if header != "" {
			req.Header.Set("Authorization", header)
		}
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if rec.Code != http.StatusUnauthorized {
			t.Fatalf("%q: status = %d", header, rec.Code)
		}
	}
	if workerCalls.Load() != 0 {
		t.Fatalf("worker contacted %d times without a valid token", workerCalls.Load())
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

// Default-off (Anders 2026-12-20, #2541; DC-L16 nexus-catalog-route-transition.json):
// the route exists only with the exact opt-in "1". Any other value, unset included,
// answers 404 even for a valid paired token, and the worker is never contacted.
func TestControlCenterNexusCatalogRouteIsExactDefaultOff(t *testing.T) {
	var workerCalls atomic.Int32
	upstream := nexusCatalogServer(t, http.StatusOK, nexusProjection(t), &workerCalls)
	defer upstream.Close()

	st, err := store.Open(t.TempDir() + "/devices.json")
	if err != nil {
		t.Fatal(err)
	}
	const token = "paired-control-center-nexus-catalog-off-token"
	if err := st.AddDevice(store.Device{
		ID: "nexus-catalog-off-device", Name: "test desktop", TokenHash: auth.Hash(token),
		CreatedAt: time.Now(), LastSeen: time.Now(),
	}); err != nil {
		t.Fatal(err)
	}
	for _, value := range []string{"", "0", "true", "TRUE", "yes", " 1", "1 ", "01", "on"} {
		t.Setenv("KALIV_NEXUS_CATALOG_API", value)
		handler := New(Deps{Cfg: config.Default(), Store: st, Worker: proxy.New(upstream.URL, time.Second)})
		req := httptest.NewRequest(http.MethodGet, "/api/v1/control-center/nexus-catalog", nil)
		req.Header.Set("Authorization", "Bearer "+token)
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if rec.Code != http.StatusNotFound {
			t.Fatalf("KALIV_NEXUS_CATALOG_API=%q: status = %d, want 404", value, rec.Code)
		}
	}
	if workerCalls.Load() != 0 {
		t.Fatalf("worker contacted %d times with the route off", workerCalls.Load())
	}
}

// X-A05c N19: the middle of the worker -> Go -> desktop chain. The worker's exact
// near-limit, multibyte projection (pinned by the worker test) is relayed, and the
// backend's exact output is pinned for the desktop test to parse. Set
// KALIV_REGENERATE_NEXUS_FIXTURES=1 to rewrite the backend file.
func TestControlCenterNexusCatalogNearLimitChain(t *testing.T) {
	in := readGzipFixture(t, "../../../tests/fixtures/nexus_catalog_projection_v1_near_limit.json.gz")
	if len(in) < 2<<20 {
		t.Fatalf("worker fixture is only %d bytes", len(in))
	}
	rec := callNexusCatalog(t, http.StatusOK, string(in))
	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d; body=%.200s", rec.Code, rec.Body.String())
	}
	out := rec.Body.Bytes()
	if len(out) > maxControlCenterNexusCatalogBytes {
		t.Fatalf("output %d bytes exceeds the desktop's limit", len(out))
	}
	// Same values in and out: the typed projection loses nothing on the way.
	var a, b any
	if err := json.Unmarshal(in, &a); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(out, &b); err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(a, b) {
		t.Fatal("the backend changed a value of the worker's projection")
	}
	const backendFixture = "../../../tests/fixtures/nexus_catalog_backend_v1_near_limit.json.gz"
	if os.Getenv("KALIV_REGENERATE_NEXUS_FIXTURES") == "1" {
		var buf bytes.Buffer
		zw, err := gzip.NewWriterLevel(&buf, gzip.BestCompression)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := zw.Write(out); err != nil {
			t.Fatal(err)
		}
		if err := zw.Close(); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(backendFixture, buf.Bytes(), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	if !bytes.Equal(readGzipFixture(t, backendFixture), out) {
		t.Fatal("backend output differs from the pinned fixture the desktop test parses")
	}
}

func readGzipFixture(t *testing.T, path string) []byte {
	t.Helper()
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	zr, err := gzip.NewReader(f)
	if err != nil {
		t.Fatal(err)
	}
	defer zr.Close()
	raw, err := io.ReadAll(io.LimitReader(zr, 8<<20))
	if err != nil {
		t.Fatal(err)
	}
	return raw
}
