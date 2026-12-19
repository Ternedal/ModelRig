package httpapi

import (
	"encoding/json"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"

	"modelrig/internal/config"
)

// X-A05b2: the remote read-only boundary for the worker's display-only catalog
// of capabilities approved in KalivNexus (KalivNexus docs/PROPOSAL_CAPABILITY_SNAPSHOT.md,
// option A, decided by Anders 2026-12-19, ModelRig #2541).
//
// The catalog is data for the Control Center. Nothing here registers a tool or
// reaches a model. The backend re-checks the contract it forwards: a payload that
// claims anything other than "execution": "none", or any entry that is active,
// is refused rather than passed on.
const (
	controlCenterNexusCatalogSchema = "kaliv-control-center-nexus-catalog/v1"
	// A catalog holds up to 500 entries with up to 1000-character descriptions,
	// so it may exceed the 1 MiB status limit.
	maxControlCenterNexusCatalogBytes = 4 << 20
	controlCenterNexusCatalogError    = "control center nexus catalog unavailable"
)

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
	if requestID := r.Header.Get("X-Request-ID"); requestID != "" {
		req.Header.Set("X-Request-ID", requestID)
	}

	client := &http.Client{Timeout: controlCenterStatusTimeout}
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
	var payload map[string]any
	if err := json.Unmarshal(body, &payload); err != nil || !validNexusCatalogPayload(payload) {
		writeErr(w, http.StatusBadGateway, controlCenterNexusCatalogError)
		return
	}

	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusOK, payload)
}

// validNexusCatalogPayload enforces the display-only contract at the remote
// boundary: right schema, no execution, not signed (v0), not activated, and every
// entry explicitly inactive.
func validNexusCatalogPayload(payload map[string]any) bool {
	if payload["schema"] != controlCenterNexusCatalogSchema ||
		payload["execution"] != "none" ||
		payload["production_activation"] != false ||
		payload["signed"] != false {
		return false
	}
	switch payload["state"] {
	case "imported", "empty", "unavailable":
	default:
		return false
	}
	entries, ok := payload["capabilities"].([]any)
	if !ok {
		return false
	}
	for _, raw := range entries {
		entry, ok := raw.(map[string]any)
		if !ok || entry["active"] != false {
			return false
		}
		if _, leaked := entry["secret_ref"]; leaked {
			return false
		}
	}
	return true
}
