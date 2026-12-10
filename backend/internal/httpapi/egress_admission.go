package httpapi

// #2554 (decision F option A): when KALIV_OLLAMA_EGRESS_LOCK=required, the
// backend forwards a chat to Ollama only after the worker's admission says the
// firewall barrier is verified for Kaliv's endpoint. The worker owns the one
// implementation (worker/app/ollama_egress_lock.py: a fresh attestation written
// by the SYSTEM watchdog, readable but not writable by Kaliv), so both paths
// that send a conversation to Ollama share it. Fail closed: an unreachable
// worker, a malformed answer, a mode mismatch or any other mode refuses.

import (
	"context"
	"os"
	"strings"
	"time"
)

const (
	egressLockEnv          = "KALIV_OLLAMA_EGRESS_LOCK"
	egressAdmissionPath    = "/internal/ollama-egress/admission"
	egressAdmissionSchema  = "kaliv-ollama-egress-admission/v1"
	egressAdmissionTimeout = 5 * time.Second
)

// egressLockMode mirrors ollama_egress_lock.mode(): "off", "required" or "invalid".
func egressLockMode() string {
	switch strings.ToLower(strings.TrimSpace(os.Getenv(egressLockEnv))) {
	case "", "off":
		return "off"
	case "required":
		return "required"
	default:
		return "invalid"
	}
}

type egressAdmission struct {
	Schema   string `json:"schema"`
	Admitted bool   `json:"admitted"`
	Mode     string `json:"mode"`
	Reason   string `json:"reason"`
}

// admitEgress returns ("", true) when a conversation may go to Ollama now,
// otherwise a reason and false.
func (s *server) admitEgress(ctx context.Context) (string, bool) {
	switch egressLockMode() {
	case "off":
		return "", true
	case "invalid":
		return egressLockEnv + " must be 'required' or 'off'", false
	}
	if s.Worker == nil {
		return "no worker to verify the egress lock", false
	}
	ctx, cancel := context.WithTimeout(ctx, egressAdmissionTimeout)
	defer cancel()
	var got egressAdmission
	if err := s.Worker.GetJSON(ctx, egressAdmissionPath, &got); err != nil {
		return "the egress lock could not be verified (worker unreachable or refused)", false
	}
	if got.Schema != egressAdmissionSchema || got.Mode != "required" {
		return "the worker does not enforce the egress lock", false
	}
	if !got.Admitted {
		if got.Reason == "" {
			return "egress lock not verified", false
		}
		return got.Reason, false
	}
	return "", true
}
