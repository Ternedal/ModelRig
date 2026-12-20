package httpapi

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"modelrig/internal/config"
)

// X-A05b2: the remote read-only boundary for the worker's display-only catalog
// of capabilities approved in KalivNexus (KalivNexus docs/PROPOSAL_CAPABILITY_SNAPSHOT.md,
// option A, decided by Anders 2026-12-19, ModelRig #2541).
//
// The backend never forwards the worker's bytes. It parses them strictly
// (duplicate keys refused, exact fields and JSON types at every level, lossless
// integers), validates every value by the producer's rules, and writes a NEW
// closed v1 projection built only from those validated fields. Anything else is
// a generic 502. Nothing here registers a tool or reaches a model.
const (
	controlCenterNexusCatalogSchema = "kaliv-control-center-nexus-catalog/v1"
	// A catalog holds up to 500 entries with up to 1000-character descriptions,
	// so it may exceed the 1 MiB status limit.
	maxControlCenterNexusCatalogBytes   = 4 << 20
	maxControlCenterNexusCatalogEntries = 500
	controlCenterNexusCatalogError      = "control center nexus catalog unavailable"
)

var (
	nexusCatalogTopKeys = []string{
		"schema", "state", "reason", "execution", "signed", "source_id", "generation",
		"generated_at", "imported_at", "age_seconds", "total", "capabilities", "production_activation",
	}
	nexusCatalogEntryKeys = []string{
		"capability_id", "display_name", "description", "provider_id", "operation", "approval",
		"data_classification", "external_transfer", "allowed_hosts", "manifest_sha256",
		"reviewer", "reviewed_at", "active",
	}
	// Producer rules: the worker's vendored manifest v0.1 validator and its projection.
	nexusCapabilityIDPattern = regexp.MustCompile(`^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)+$`)
	nexusProviderIDPattern   = regexp.MustCompile(`^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$`)
	nexusHostPattern         = regexp.MustCompile(`^[a-z0-9-]+(?:\.[a-z0-9-]+)+$`)
	nexusIPv4Pattern         = regexp.MustCompile(`^[0-9]+(?:\.[0-9]+){3}$`)
	nexusSHA256Pattern       = regexp.MustCompile(`^[0-9a-f]{64}$`)
	nexusUUIDPattern         = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)
	nexusUTCSecondsPattern   = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$`)
	nexusReviewedAtPattern   = regexp.MustCompile(`^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d{1,6})?Z$`)
	// External reasons are reduced to these tokens, per state, exactly as the
	// worker produces them (#2648 review N14); "store_error:<Type>" and
	// "provider_error:<Type>" lose their exception type name here.
	nexusCatalogReasons = map[string]map[string]bool{
		"empty":       {"no_snapshot_imported": true, "catalog_reset_or_empty": true},
		"unavailable": {"stored_snapshot_invalid": true, "stored_state_inconsistent": true, "store_error": true, "provider_error": true},
	}
	errNexusCatalog = errors.New("nexus catalog contract violated")
)

type nexusCatalogEntry struct {
	CapabilityID       string   `json:"capability_id"`
	DisplayName        string   `json:"display_name"`
	Description        string   `json:"description"`
	ProviderID         string   `json:"provider_id"`
	Operation          string   `json:"operation"`
	Approval           string   `json:"approval"`
	DataClassification string   `json:"data_classification"`
	ExternalTransfer   bool     `json:"external_transfer"`
	AllowedHosts       []string `json:"allowed_hosts"`
	ManifestSHA256     string   `json:"manifest_sha256"`
	Reviewer           string   `json:"reviewer"`
	ReviewedAt         string   `json:"reviewed_at"`
	Active             bool     `json:"active"`
}

type nexusCatalog struct {
	Schema               string              `json:"schema"`
	State                string              `json:"state"`
	Reason               *string             `json:"reason"`
	Execution            string              `json:"execution"`
	Signed               bool                `json:"signed"`
	SourceID             *string             `json:"source_id"`
	Generation           *int64              `json:"generation"`
	GeneratedAt          *string             `json:"generated_at"`
	ImportedAt           *string             `json:"imported_at"`
	AgeSeconds           *int64              `json:"age_seconds"`
	Total                int64               `json:"total"`
	Capabilities         []nexusCatalogEntry `json:"capabilities"`
	ProductionActivation bool                `json:"production_activation"`
}

func (s *server) handleControlCenterNexusCatalog(w http.ResponseWriter, r *http.Request) {
	if s.Worker == nil || strings.TrimSpace(s.Worker.BaseURL) == "" {
		writeErr(w, http.StatusBadGateway, controlCenterNexusCatalogError)
		return
	}

	target := strings.TrimRight(s.Worker.BaseURL, "/") + "/control-center/nexus-catalog"
	req, err := http.NewRequestWithContext(r.Context(), http.MethodGet, target, nil)
	if err != nil {
		writeErr(w, http.StatusBadGateway, controlCenterNexusCatalogError)
		return
	}
	req.Header.Set(
		"X-Kaliv-Backend-Observed-At",
		strconv.FormatFloat(float64(time.Now().UnixNano())/1e9, 'f', 6, 64),
	)
	req.Header.Set("X-Kaliv-Backend-Version", config.Version)
	req.Header.Set("X-Kaliv-Backend-Status", "ok")
	// Like the status route, only the request id is passed on; never the query,
	// the Bearer token or other client headers.
	if requestID := r.Header.Get("X-Request-ID"); requestID != "" {
		req.Header.Set("X-Request-ID", requestID)
	}

	client := &http.Client{
		Timeout: controlCenterStatusTimeout,
		// The answer must come from the configured worker and nowhere else: a
		// redirect is returned as-is (3xx), which is then refused below.
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	resp, err := client.Do(req)
	if err != nil {
		writeErr(w, http.StatusBadGateway, controlCenterNexusCatalogError)
		return
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		writeErr(w, http.StatusBadGateway, controlCenterNexusCatalogError)
		return
	}

	body, err := io.ReadAll(io.LimitReader(resp.Body, maxControlCenterNexusCatalogBytes+1))
	if err != nil || len(body) > maxControlCenterNexusCatalogBytes {
		writeErr(w, http.StatusBadGateway, controlCenterNexusCatalogError)
		return
	}
	catalog, err := parseNexusCatalog(body)
	if err != nil {
		writeErr(w, http.StatusBadGateway, controlCenterNexusCatalogError)
		return
	}

	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusOK, catalog)
}

// parseNexusCatalog returns the closed v1 projection, or errNexusCatalog for any
// deviation from the worker's contract.
func parseNexusCatalog(body []byte) (*nexusCatalog, error) {
	// rejectDuplicateKeys (local_model_guard.go, #2546) refuses a repeated key at
	// any level; json.Unmarshal in exactObject refuses trailing data.
	if !utf8.Valid(body) || rejectDuplicateKeys(body) != nil {
		return nil, errNexusCatalog
	}
	top, err := exactObject(body, nexusCatalogTopKeys)
	if err != nil {
		return nil, err
	}
	c := &nexusCatalog{}
	var ok bool
	if c.Schema, ok = jsonString(top["schema"]); !ok || c.Schema != controlCenterNexusCatalogSchema {
		return nil, errNexusCatalog
	}
	if c.State, ok = jsonString(top["state"]); !ok || (c.State != "imported" && c.State != "empty" && c.State != "unavailable") {
		return nil, errNexusCatalog
	}
	if c.Execution, ok = jsonString(top["execution"]); !ok || c.Execution != "none" {
		return nil, errNexusCatalog
	}
	if c.Signed, ok = jsonBool(top["signed"]); !ok || c.Signed {
		return nil, errNexusCatalog
	}
	if c.ProductionActivation, ok = jsonBool(top["production_activation"]); !ok || c.ProductionActivation {
		return nil, errNexusCatalog
	}
	if c.Total, ok = jsonInt64(top["total"]); !ok || c.Total < 0 {
		return nil, errNexusCatalog
	}
	reason, okReason := nullableString(top["reason"])
	sourceID, ok1 := nullableString(top["source_id"])
	generation, ok2 := nullableInt64(top["generation"])
	generatedAt, ok3 := nullableString(top["generated_at"])
	importedAt, ok4 := nullableString(top["imported_at"])
	age, ok5 := nullableInt64(top["age_seconds"])
	if !(okReason && ok1 && ok2 && ok3 && ok4 && ok5) {
		return nil, errNexusCatalog
	}

	rawEntries, ok := jsonArray(top["capabilities"])
	if !ok || len(rawEntries) > maxControlCenterNexusCatalogEntries || int64(len(rawEntries)) != c.Total {
		return nil, errNexusCatalog
	}
	if c.State == "imported" {
		if reason != nil || sourceID == nil || generation == nil || generatedAt == nil || importedAt == nil || age == nil {
			return nil, errNexusCatalog
		}
		if !nexusUUIDPattern.MatchString(*sourceID) || *generation < 1 || *age < 0 ||
			!validUTCSeconds(*generatedAt) || !validUTCSeconds(*importedAt) {
			return nil, errNexusCatalog
		}
		c.SourceID, c.Generation, c.GeneratedAt, c.ImportedAt, c.AgeSeconds = sourceID, generation, generatedAt, importedAt, age
	} else {
		if sourceID != nil || generation != nil || generatedAt != nil || importedAt != nil || age != nil || len(rawEntries) != 0 || reason == nil {
			return nil, errNexusCatalog
		}
		token, _, _ := strings.Cut(*reason, ":")
		if !nexusCatalogReasons[c.State][token] {
			return nil, errNexusCatalog
		}
		c.Reason = &token
	}

	c.Capabilities = make([]nexusCatalogEntry, 0, len(rawEntries))
	previous := ""
	for _, raw := range rawEntries {
		entry, err := parseNexusCatalogEntry(raw)
		if err != nil || entry.CapabilityID <= previous {
			return nil, errNexusCatalog // also refuses duplicate and unsorted IDs
		}
		previous = entry.CapabilityID
		c.Capabilities = append(c.Capabilities, *entry)
	}
	return c, nil
}

func parseNexusCatalogEntry(raw json.RawMessage) (*nexusCatalogEntry, error) {
	fields, err := exactObject(raw, nexusCatalogEntryKeys)
	if err != nil {
		return nil, err
	}
	e := &nexusCatalogEntry{}
	var ok bool
	text := func(key string, limit int) (string, bool) {
		value, ok := jsonString(fields[key])
		return value, ok && plainDisplayText(value, limit)
	}
	if e.CapabilityID, ok = jsonString(fields["capability_id"]); !ok || len(e.CapabilityID) > 120 || !nexusCapabilityIDPattern.MatchString(e.CapabilityID) {
		return nil, errNexusCatalog
	}
	if e.ProviderID, ok = jsonString(fields["provider_id"]); !ok || len(e.ProviderID) > 80 || !nexusProviderIDPattern.MatchString(e.ProviderID) {
		return nil, errNexusCatalog
	}
	if e.DisplayName, ok = text("display_name", 100); !ok || e.DisplayName == "" {
		return nil, errNexusCatalog
	}
	if e.Description, ok = text("description", 1000); !ok || e.Description == "" {
		return nil, errNexusCatalog
	}
	if e.Reviewer, ok = text("reviewer", 100); !ok || strings.TrimSpace(e.Reviewer) == "" {
		return nil, errNexusCatalog
	}
	if e.ReviewedAt, ok = jsonString(fields["reviewed_at"]); !ok || !validReviewedAt(e.ReviewedAt) {
		return nil, errNexusCatalog
	}
	if e.Operation, ok = jsonString(fields["operation"]); !ok || (e.Operation != "read" && e.Operation != "write" && e.Operation != "destructive") {
		return nil, errNexusCatalog
	}
	if e.Approval, ok = jsonString(fields["approval"]); !ok || (e.Approval != "modelrig_policy" && e.Approval != "explicit_user_confirmation") {
		return nil, errNexusCatalog
	}
	if e.Operation != "read" && e.Approval != "explicit_user_confirmation" {
		return nil, errNexusCatalog
	}
	switch e.DataClassification, ok = jsonString(fields["data_classification"]); {
	case !ok:
		return nil, errNexusCatalog
	case e.DataClassification == "public", e.DataClassification == "location",
		e.DataClassification == "personal", e.DataClassification == "sensitive":
	default:
		return nil, errNexusCatalog
	}
	if e.ExternalTransfer, ok = jsonBool(fields["external_transfer"]); !ok {
		return nil, errNexusCatalog
	}
	if e.ManifestSHA256, ok = jsonString(fields["manifest_sha256"]); !ok || !nexusSHA256Pattern.MatchString(e.ManifestSHA256) {
		return nil, errNexusCatalog
	}
	if e.Active, ok = jsonBool(fields["active"]); !ok || e.Active {
		return nil, errNexusCatalog
	}
	hosts, ok := jsonArray(fields["allowed_hosts"])
	if !ok || len(hosts) < 1 || len(hosts) > 10 {
		return nil, errNexusCatalog
	}
	seen := map[string]bool{}
	for _, rawHost := range hosts {
		host, ok := jsonString(rawHost)
		if !ok || !validNexusHost(host) || seen[host] {
			return nil, errNexusCatalog
		}
		seen[host] = true
		e.AllowedHosts = append(e.AllowedHosts, host)
	}
	return e, nil
}

// --- strict JSON helpers -------------------------------------------------------

func exactObject(raw []byte, keys []string) (map[string]json.RawMessage, error) {
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(raw, &fields); err != nil || fields == nil || len(fields) != len(keys) {
		return nil, errNexusCatalog
	}
	for _, key := range keys {
		if _, ok := fields[key]; !ok {
			return nil, errNexusCatalog
		}
	}
	return fields, nil
}

func jsonString(raw json.RawMessage) (string, bool) {
	var value string
	if len(raw) == 0 || raw[0] != '"' || json.Unmarshal(raw, &value) != nil {
		return "", false
	}
	return value, true
}

func jsonBool(raw json.RawMessage) (bool, bool) {
	switch string(raw) {
	case "true":
		return true, true
	case "false":
		return false, true
	}
	return false, false
}

// jsonInt64 accepts only an integer literal and parses it without going through
// float64, so every value up to 2^63-1 survives unchanged.
func jsonInt64(raw json.RawMessage) (int64, bool) {
	text := string(raw)
	if text == "" || strings.ContainsAny(text, ".eE+") {
		return 0, false
	}
	value, err := strconv.ParseInt(text, 10, 64)
	return value, err == nil
}

func jsonArray(raw json.RawMessage) ([]json.RawMessage, bool) {
	var items []json.RawMessage
	if len(raw) == 0 || raw[0] != '[' || json.Unmarshal(raw, &items) != nil {
		return nil, false
	}
	return items, true
}

func nullableString(raw json.RawMessage) (*string, bool) {
	if string(raw) == "null" {
		return nil, true
	}
	value, ok := jsonString(raw)
	return &value, ok
}

func nullableInt64(raw json.RawMessage) (*int64, bool) {
	if string(raw) == "null" {
		return nil, true
	}
	value, ok := jsonInt64(raw)
	return &value, ok
}

func validUTCSeconds(value string) bool {
	if !nexusUTCSecondsPattern.MatchString(value) {
		return false
	}
	_, err := time.Parse("2006-01-02T15:04:05Z", value)
	return err == nil
}

// validReviewedAt: KalivNexus' review time (SQLite '%Y-%m-%dT%H:%M:%fZ'), a real UTC date.
func validReviewedAt(value string) bool {
	match := nexusReviewedAtPattern.FindStringSubmatch(value)
	return match != nil && validUTCSeconds(match[1]+"Z")
}

func validNexusHost(host string) bool {
	if len(host) > 253 || host == "localhost" || !nexusHostPattern.MatchString(host) || nexusIPv4Pattern.MatchString(host) {
		return false
	}
	for _, suffix := range []string{".localhost", ".internal", ".test", ".local"} {
		if strings.HasSuffix(host, suffix) {
			return false
		}
	}
	for _, label := range strings.Split(host, ".") {
		if strings.HasPrefix(label, "-") || strings.HasSuffix(label, "-") {
			return false
		}
	}
	return true
}

// plainDisplayText: the worker removes control and format characters
// (including bidi overrides) from free text, so any that arrive here mean the
// payload did not come from that projection.
func plainDisplayText(value string, limit int) bool {
	if utf8.RuneCountInString(value) > limit {
		return false
	}
	for _, r := range value {
		if unicode.Is(unicode.Cc, r) || unicode.Is(unicode.Cf, r) {
			return false
		}
	}
	return true
}
