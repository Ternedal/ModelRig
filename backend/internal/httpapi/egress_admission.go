package httpapi

// #2554 (decision F option A): before the backend forwards a chat to Ollama
// itself, the worker's admission must cover THIS backend's Ollama endpoint. The
// worker owns the one implementation (worker/app/ollama_egress_lock.py: a fresh,
// SYSTEM-protected attestation, bound live to the daemon's PID, creation time and
// the installation fingerprint). The backend passes the endpoint it forwards to;
// the answer must name the same canonical endpoint, in the same mode.
//
// With the backend "required", a worker answering "off" refuses (mode mismatch).
// The mode is "required" when the env says so OR the watchdog is installed (its
// protected directory exists), in BOTH processes: an installed lock cannot be
// switched off by one process's environment, so they cannot silently diverge.
// With no watchdog and the env unset/"off", the path is what it was before #2554:
// no worker call (2.0.21 freeze).
// Fail closed: an unreachable or non-loopback worker, a malformed answer or any
// other mode refuses.

import (
	"context"
	"net/url"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"time"
)

const (
	egressLockEnv          = "KALIV_OLLAMA_EGRESS_LOCK"
	egressAdmissionPath    = "/internal/ollama-egress/admission"
	egressAdmissionSchema  = "kaliv-ollama-egress-admission/v2"
	egressAdmissionTimeout = 5 * time.Second
)

// egressAttestationDir mirrors ollama_egress_lock.attestation_path()'s directory.
func egressAttestationDir() string {
	if p := strings.TrimSpace(os.Getenv("KALIV_OLLAMA_EGRESS_ATTESTATION")); p != "" {
		return filepath.Dir(p)
	}
	base := os.Getenv("ProgramData")
	if base == "" {
		base = `C:\ProgramData`
	}
	return filepath.Join(base, "Kaliv", "ollama-egress-lock")
}

// egressWatchdogInstalled mirrors ollama_egress_lock.watchdog_installed(): on Windows,
// the watchdog's directory exists. An installed lock cannot be switched off by a
// process's own environment, so the backend and the worker cannot diverge.
func egressWatchdogInstalled() bool {
	if runtime.GOOS != "windows" {
		return false
	}
	info, err := os.Stat(egressAttestationDir())
	return err == nil && info.IsDir()
}

// egressLockMode mirrors ollama_egress_lock.mode(): "off", "required" or "invalid".
func egressLockMode() string {
	switch strings.ToLower(strings.TrimSpace(os.Getenv(egressLockEnv))) {
	case "required":
		return "required"
	case "", "off":
		if egressWatchdogInstalled() {
			return "required"
		}
		return "off"
	default:
		return "invalid"
	}
}

// canonicalOllamaEndpoint mirrors ollama_egress_lock.canonical_endpoint: exactly
// http://127.0.0.1:<port> with an explicit port 1-65535 and no path, else "".
func canonicalOllamaEndpoint(raw string) string {
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil || u.Scheme != "http" || u.User != nil || u.RawQuery != "" || u.Fragment != "" || u.Opaque != "" {
		return ""
	}
	if u.Path != "" && u.Path != "/" {
		return ""
	}
	host, port := u.Hostname(), u.Port()
	if host != "127.0.0.1" || u.Host != host+":"+port {
		return ""
	}
	n, err := strconv.Atoi(port)
	if err != nil || n < 1 || n > 65535 || strconv.Itoa(n) != port {
		return ""
	}
	return "http://127.0.0.1:" + port
}

func loopbackHTTP(raw string) bool {
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "http" {
		return false
	}
	switch u.Hostname() {
	case "127.0.0.1", "::1", "localhost":
		return true
	}
	return false
}

type egressAdmission struct {
	Schema   string `json:"schema"`
	Admitted bool   `json:"admitted"`
	Mode     string `json:"mode"`
	Reason   string `json:"reason"`
	Endpoint string `json:"endpoint"`
}

// admitEgress returns ("", true) when a conversation may go to Ollama now,
// otherwise a reason and false.
func (s *server) admitEgress(ctx context.Context) (string, bool) {
	mode := egressLockMode()
	if mode == "invalid" {
		return egressLockEnv + " must be 'required' or 'off'", false
	}
	if mode == "off" {
		return "", true
	}
	if s.Worker == nil {
		return "no worker to verify the egress lock", false
	}
	ollamaURL := ""
	if s.Ollama != nil {
		ollamaURL = s.Ollama.BaseURL
	}
	own := canonicalOllamaEndpoint(ollamaURL)
	if own == "" {
		return "the backend's Ollama endpoint is not http://127.0.0.1:<port>; the barrier cannot cover it", false
	}
	if !loopbackHTTP(s.Worker.BaseURL) {
		return "the worker that verifies the egress lock is not on loopback", false
	}
	ctx, cancel := context.WithTimeout(ctx, egressAdmissionTimeout)
	defer cancel()
	var got egressAdmission
	if err := s.Worker.GetJSON(ctx, egressAdmissionPath+"?backend_endpoint="+url.QueryEscape(ollamaURL), &got); err != nil {
		return "the egress lock could not be verified (worker unreachable or refused)", false
	}
	if got.Schema != egressAdmissionSchema || got.Mode != "required" {
		return "the worker does not enforce the egress lock", false
	}
	if got.Endpoint != own {
		return "the worker's admission covers " + strconv.Quote(got.Endpoint) + ", the backend uses " + own, false
	}
	if !got.Admitted {
		if got.Reason == "" {
			return "egress lock not verified", false
		}
		return got.Reason, false
	}
	return "", true
}
