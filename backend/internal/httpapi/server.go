package httpapi

import (
	"context"
	"encoding/json"
	"log"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync/atomic"
	"time"

	"modelrig/internal/auth"
	"modelrig/internal/config"
	"modelrig/internal/conversations"
	"modelrig/internal/proxy"
	"modelrig/internal/store"
)

// Deps are the collaborators the HTTP layer needs.
type Deps struct {
	Media  MediaCatalog // nil until a verified installation-scoped catalog adapter is configured
	Cfg    config.Config
	Store  *store.Store
	Ollama *proxy.Client
	Worker *proxy.Client
	// WorkerSlow is the same worker upstream with a long timeout, for
	// requests that legitimately take minutes: voice turns (Whisper loads
	// into VRAM first) and large document ingest (many embedding calls).
	WorkerSlow *proxy.Client
	// Conversations is the rig-side conversation authority (Unified U1). Nil
	// unless KALIV_CONVERSATIONS_API=1 and the store opened; the routes are
	// mounted by the switch alone and answer 503 while this is nil.
	Conversations *conversations.Store
}

type server struct {
	Deps
	mux          *http.ServeMux
	claimLimiter *rateLimiter

	// Turns that are being remembered after their answer, until nothing more of them can
	// be stored, and the corrections and forgettings asked for (memory4_chat_write.go).
	memoryTurns   atomic.Int32
	memoryChanges atomic.Int64
}

// New wires routes and returns the top-level handler (logging wraps everything).
func New(d Deps) http.Handler {
	s := &server{
		Deps:         d,
		mux:          http.NewServeMux(),
		claimLimiter: newRateLimiter(d.Cfg.ClaimMax, 5*time.Minute), // per-IP claim throttle
	}
	s.routes()
	go func() {
		t := time.NewTicker(5 * time.Minute)
		defer t.Stop()
		for range t.C {
			s.claimLimiter.sweep()
		}
	}()
	return logging(s.mux)
}

func (s *server) routes() {
	// Public
	s.mux.HandleFunc("GET /healthz", s.handleHealth)
	s.mux.HandleFunc("POST /api/v1/pair/start", s.handlePairStart)
	s.mux.HandleFunc("POST /api/v1/pair/claim", s.handlePairClaim)

	// A4-16 grant administration is not a paired-device capability. Exact opt-in
	// exposes only one fixed grant on a loopback + separate-admin-key boundary.
	if os.Getenv(agent4GrantAdminFlag) == "1" {
		s.mux.HandleFunc("PUT /api/v1/admin/devices/{id}/grants/agent4-read", s.handleAgent4ReadGrantAdmin)
		s.mux.HandleFunc("DELETE /api/v1/admin/devices/{id}/grants/agent4-read", s.handleAgent4ReadGrantAdmin)
	}

	// Protected (Bearer token required)
	s.registerMediaRoutes()
	s.mux.Handle("GET /api/v1/status", s.authMW(http.HandlerFunc(s.handleStatus)))
	s.mux.Handle("GET /api/v1/health/deep", s.authMW(http.HandlerFunc(s.handleHealthDeep)))
	s.mux.Handle("GET /api/v1/health/full", s.authMW(http.HandlerFunc(s.handleHealthFull)))
	s.mux.Handle("GET /api/v1/control-center/status", s.authMW(http.HandlerFunc(s.handleControlCenterStatus)))
	s.mux.Handle("GET /api/v1/control-center/schedules", s.authMW(http.HandlerFunc(s.handleControlCenterScheduleHistory)))
	if os.Getenv("KALIV_NEXUS_CATALOG_API") == "1" {
		s.mux.Handle("GET /api/v1/control-center/nexus-catalog", s.authMW(http.HandlerFunc(s.handleControlCenterNexusCatalog)))
	}

	if os.Getenv("KALIV_VISIONRIG_SENSOR_CONTROL") == "1" {
		s.mux.Handle(
			"PATCH /api/v1/control-center/vision/sensors/{sourceID}/enabled",
			s.authMW(http.HandlerFunc(s.handleControlCenterVisionSensorEnabled)),
		)
	}
	s.mux.Handle("GET /api/v1/devices", s.authMW(http.HandlerFunc(s.handleDevicesList)))
	s.mux.Handle("DELETE /api/v1/devices/{id}", s.authMW(http.HandlerFunc(s.handleDeviceRevoke)))
	s.mux.Handle("POST /api/v1/token/rotate", s.authMW(http.HandlerFunc(s.handleTokenRotate)))
	s.mux.Handle("GET /api/v1/models", s.authMW(http.HandlerFunc(s.handleModels)))
	s.mux.Handle("GET /api/v1/models/running", s.authMW(http.HandlerFunc(s.handleModelsRunning)))
	s.mux.Handle("GET /api/v1/system/status", s.authMW(http.HandlerFunc(s.handleSystemStatus)))
	s.mux.Handle("POST /api/v1/models/unload", s.authMW(http.HandlerFunc(s.handleModelsUnload)))
	s.mux.Handle("POST /api/v1/models/pull", s.authMW(http.HandlerFunc(s.handleModelsPull)))
	s.mux.Handle("DELETE /api/v1/models/delete", s.authMW(http.HandlerFunc(s.handleModelsDelete)))
	s.mux.Handle("POST /api/v1/chat", s.authMW(http.HandlerFunc(s.handleConsciousnessChat)))
	s.mux.Handle("POST /api/v1/rag/query", s.authMW(http.HandlerFunc(s.handleRagQuery)))
	s.mux.Handle("POST /api/v1/rag/ingest", s.authMW(http.HandlerFunc(s.handleRagIngest)))
	s.mux.Handle("POST /api/v1/rag/ingest/pdf", s.authMW(http.HandlerFunc(s.handleRagIngestPdf)))
	s.mux.Handle("POST /api/v1/rag/ingest/image", s.authMW(http.HandlerFunc(s.handleRagIngestImage)))
	s.mux.Handle("POST /api/v1/rag/ingest/docx", s.authMW(http.HandlerFunc(s.handleRagIngestDocx)))
	s.mux.Handle("GET /api/v1/tools", s.authMW(http.HandlerFunc(s.handleToolsList)))
	s.mux.Handle("POST /api/v1/tools/chat", s.authMW(http.HandlerFunc(s.handleToolsChat)))
	s.mux.Handle("POST /api/v1/tools/chat/stream", s.authMW(http.HandlerFunc(s.handleToolsChatStream)))
	s.mux.Handle("POST /api/v1/tools/confirm", s.authMW(http.HandlerFunc(s.handleToolsConfirm)))
	s.mux.Handle("GET /api/v1/tools/audit", s.authMW(http.HandlerFunc(s.handleToolsAudit)))
	s.mux.Handle("POST /api/v1/tools/enabled", s.authMW(http.HandlerFunc(s.handleToolsEnabled)))

	// DC-L16 product candidate. Exact opt-in mounts one read-only status route;
	// there is no DevControl import, task registry, executor or write surface.
	if devControlPilotEnabled() {
		s.mux.Handle("GET /api/v1/experimental/devcontrol-pilot/status", s.authMW(http.HandlerFunc(s.handleDevControlPilotStatus)))
	}

	// T-036/T-044 GitHub connector pilot. One default-off switch mounts both
	// worker + backend surfaces. Every backend route remains Bearer-authenticated,
	// while github_connector.go additionally refuses a non-loopback worker before
	// forwarding either an observability read or a standing-grant mutation.
	// Media generation jobs: default off, behind authMW, forwarded only to a loopback worker.
	s.registerMediaJobRoutes()

	// Unified U1 conversation authority: default off, see conversations.go.
	s.registerConversationRoutes()

	// Unified U2 personal memory: default off, see personal_memory_admin.go.
	s.registerPersonalMemoryRoutes()

	if githubConnectorPilotEnabled() {
		s.mux.Handle("GET /api/v1/github-connector/grants", s.authMW(http.HandlerFunc(s.handleGitHubConnectorGrants)))
		s.mux.Handle("POST /api/v1/github-connector/grants/preview", s.authMW(http.HandlerFunc(s.handleGitHubConnectorGrantPreview)))
		s.mux.Handle("POST /api/v1/github-connector/grants", s.authMW(http.HandlerFunc(s.handleGitHubConnectorGrants)))
		s.mux.Handle("POST /api/v1/github-connector/grants/{id}/revoke", s.authMW(http.HandlerFunc(s.handleGitHubConnectorGrantRevoke)))
		s.mux.Handle("GET /api/v1/github-connector/audit", s.authMW(http.HandlerFunc(s.handleGitHubConnectorAudit)))
	}

	// Standing grants are a stronger capability than one-shot tool calls. Starting
	// the local scheduler therefore does not automatically expose administration
	// to every paired device; the backend boundary has its own explicit opt-in.
	// Person Profile registry (#752): read and administer persons and their
	// revisions. The worker enforces atomic activation; the backend forwards a
	// closed allowlist behind the device token. Selecting a person is a
	// runtime choice, not a capability grant, so no separate opt-in flag.
	s.mux.Handle("GET /api/v1/persons", s.authMW(http.HandlerFunc(s.handlePersonsCollection)))
	s.mux.Handle("POST /api/v1/persons", s.authMW(http.HandlerFunc(s.handlePersonsCollection)))
	s.mux.Handle("GET /api/v1/persons/active", s.authMW(http.HandlerFunc(s.handlePersonsActive)))
	s.mux.Handle("POST /api/v1/persons/select", s.authMW(http.HandlerFunc(s.handlePersonsSelect)))
	s.mux.Handle("GET /api/v1/persons/{id}", s.authMW(http.HandlerFunc(s.handlePersonGet)))
	s.mux.Handle("POST /api/v1/persons/{id}/{action}", s.authMW(http.HandlerFunc(s.handlePersonAction)))

	// Body assets (renderer roadmap, slice A): the active body's validated
	// avatar, thumbnail and motions for phone/headset renderers. GET only.
	s.mux.Handle("GET /api/v1/body/active", s.authMW(http.HandlerFunc(s.handleBodyActive)))
	s.mux.Handle("GET /api/v1/body/active/avatar.vrm", s.authMW(http.HandlerFunc(s.handleBodyAvatar)))
	s.mux.Handle("GET /api/v1/body/active/bodyprint.json", s.authMW(http.HandlerFunc(s.handleBodyBodyprint)))
	s.mux.Handle("GET /api/v1/body/active/thumbnail.png", s.authMW(http.HandlerFunc(s.handleBodyThumbnail)))
	// ServeMux wildcards must be whole segments: the ".vrma" suffix is part of
	// the {file} value and is validated in the handler.
	s.mux.Handle("GET /api/v1/body/active/motions/{file}", s.authMW(http.HandlerFunc(s.handleBodyMotion)))
	// Live frames (slice B).
	s.mux.Handle("GET /api/v1/body/state", s.authMW(http.HandlerFunc(s.handleBodyState)))
	s.mux.Handle("GET /api/v1/body/frames", s.authMW(http.HandlerFunc(s.handleBodyFrames)))
	s.mux.Handle("POST /api/v1/body/interrupt", s.authMW(http.HandlerFunc(s.handleBodyInterrupt)))
	s.mux.Handle("POST /api/v1/body/state/{name}", s.authMW(http.HandlerFunc(s.handleBodySetState)))
	s.mux.Handle("POST /api/v1/body/speech/{utterance}/{event}", s.authMW(http.HandlerFunc(s.handleBodySpeech)))

	if os.Getenv("KALIV_SCHEDULER_API") == "1" {
		// Human schedule administration. The Bearer-authenticated backend is the
		// remote boundary; schedules.go additionally refuses a non-loopback worker
		// upstream before forwarding any body. Write approvals use a separate
		// confirm endpoint that mints a short-lived, device-bound, single-use token.
		s.mux.Handle("GET /api/v1/schedules/status", s.authMW(http.HandlerFunc(s.handleSchedulesStatus)))
		s.mux.Handle("POST /api/v1/schedules/preview", s.authMW(http.HandlerFunc(s.handleSchedulesPreview)))
		s.mux.Handle("POST /api/v1/schedules/approve", s.authMW(http.HandlerFunc(s.handleScheduleApproval)))
		s.mux.Handle("GET /api/v1/schedules", s.authMW(http.HandlerFunc(s.handleSchedulesCollection)))
		s.mux.Handle("POST /api/v1/schedules", s.authMW(http.HandlerFunc(s.handleSchedulesCollection)))
		s.mux.Handle("GET /api/v1/schedules/{id}", s.authMW(http.HandlerFunc(s.handleScheduleGet)))
		s.mux.Handle("POST /api/v1/schedules/{id}/enabled", s.authMW(http.HandlerFunc(s.handleScheduleEnabled)))
		s.mux.Handle("POST /api/v1/schedules/{id}/renew/preview", s.authMW(http.HandlerFunc(s.handleScheduleRenewPreview)))
		s.mux.Handle("POST /api/v1/schedules/{id}/renew/approve", s.authMW(http.HandlerFunc(s.handleScheduleRenewApproval)))
		s.mux.Handle("POST /api/v1/schedules/{id}/renew", s.authMW(http.HandlerFunc(s.handleScheduleRenew)))
	}

	s.mux.Handle("POST /api/v1/rag/ingest/pptx", s.authMW(http.HandlerFunc(s.handleRagIngestPptx)))
	s.mux.Handle("POST /api/v1/rag/ingest/html", s.authMW(http.HandlerFunc(s.handleRagIngestHtml)))
	s.mux.Handle("POST /api/v1/rag/chat", s.authMW(http.HandlerFunc(s.handleRagChat)))
	s.mux.Handle("GET /api/v1/rag/sources", s.authMW(http.HandlerFunc(s.handleRagSources)))
	s.mux.Handle("POST /api/v1/rag/source/enabled", s.authMW(http.HandlerFunc(s.handleRagSourceEnabled)))
	s.mux.Handle("GET /api/v1/rag/stats", s.authMW(http.HandlerFunc(s.handleRagStats)))
	s.mux.Handle("DELETE /api/v1/rag/source", s.authMW(http.HandlerFunc(s.handleRagSourceDelete)))
	s.mux.Handle("GET /api/v1/voice/status", s.authMW(http.HandlerFunc(s.handleVoiceStatus)))
	s.mux.Handle("POST /api/v1/voice/converse", s.authMW(http.HandlerFunc(s.handleVoiceConverse)))
	s.mux.Handle("POST /api/v1/voice/converse/stream", s.authMW(http.HandlerFunc(s.handleVoiceConverseStream)))

	// Agent 4 operator reads (ADR-A4-007): default-off, GET-only, proxied to
	// the loopback worker, and additionally gated by the explicit per-device
	// ``agent4:read`` grant inside the handler. Same env switch as the worker
	// mount, so one flag governs both processes.
	if os.Getenv("KALIV_AGENT4_OPERATOR_API") == "1" {
		s.mux.Handle("GET /api/v1/experimental/agent4/operator/campaigns", s.authMW(http.HandlerFunc(s.handleAgent4OperatorRead)))
		s.mux.Handle("GET /api/v1/experimental/agent4/operator/campaigns/{id}", s.authMW(http.HandlerFunc(s.handleAgent4OperatorRead)))
		s.mux.Handle("GET /api/v1/experimental/agent4/operator/campaigns/{id}/timeline", s.authMW(http.HandlerFunc(s.handleAgent4OperatorRead)))
		s.mux.Handle("GET /api/v1/experimental/agent4/operator/campaigns/{id}/evidence", s.authMW(http.HandlerFunc(s.handleAgent4OperatorRead)))
		s.mux.Handle("GET /api/v1/experimental/agent4/operator/campaigns/{id}/evidence/verification", s.authMW(http.HandlerFunc(s.handleAgent4OperatorRead)))
		s.mux.Handle("GET /api/v1/experimental/agent4/operator/campaigns/{id}/evidence/{evidenceID}", s.authMW(http.HandlerFunc(s.handleAgent4OperatorRead)))
	}

	// Agent 3.0 is deliberately absent from the normal API surface unless the
	// operator opts into the experimental worker and backend together. Even when
	// enabled, every route remains behind the same Bearer-token middleware.
	if os.Getenv("KALIV_AGENT3_ENABLED") == "1" {
		s.mux.Handle("GET /api/v1/experimental/agent3/status", s.authMW(http.HandlerFunc(s.handleAgent3Status)))
		s.mux.Handle("GET /api/v1/experimental/agent3/task-readiness", s.authMW(http.HandlerFunc(s.handleAgent3TaskReadiness)))
		s.mux.Handle("POST /api/v1/experimental/agent3/task/plan", s.authMW(http.HandlerFunc(s.handleAgent3TaskPlan)))
		s.mux.Handle("POST /api/v1/experimental/agent3/task/plans/{id}/start", s.authMW(http.HandlerFunc(s.handleAgent3TaskPlanStart)))
		s.mux.Handle("GET /api/v1/experimental/agent3/task/runs/{id}", s.authMW(http.HandlerFunc(s.handleAgent3TaskRunGet)))
		s.mux.Handle("POST /api/v1/experimental/agent3/task/runs/{id}/cancel", s.authMW(http.HandlerFunc(s.handleAgent3TaskRunCancel)))
		s.mux.Handle("GET /api/v1/experimental/agent3/capabilities", s.authMW(http.HandlerFunc(s.handleAgent3Capabilities)))
		s.mux.Handle("POST /api/v1/experimental/agent3/plan", s.authMW(http.HandlerFunc(s.handleAgent3Plan)))
		s.mux.Handle("POST /api/v1/experimental/agent3/plans/{id}/start", s.authMW(http.HandlerFunc(s.handleAgent3PlanStart)))
		s.mux.Handle("/api/v1/experimental/agent3/memory", s.authMW(http.HandlerFunc(s.handleAgent3Memory)))
		s.mux.Handle("/api/v1/experimental/agent3/memory/{rest...}", s.authMW(http.HandlerFunc(s.handleAgent3Memory)))
		s.mux.Handle("GET /api/v1/experimental/agent3/runs", s.authMW(http.HandlerFunc(s.handleAgent3RunsList)))
		s.mux.Handle("GET /api/v1/experimental/agent3/runs/{id}", s.authMW(http.HandlerFunc(s.handleAgent3RunGet)))
		s.mux.Handle("POST /api/v1/experimental/agent3/runs/{id}/retry", s.authMW(http.HandlerFunc(s.handleAgent3RunRetry)))
		s.mux.Handle("GET /api/v1/experimental/agent3/runs/{id}/events", s.authMW(http.HandlerFunc(s.handleAgent3RunEvents)))
		s.mux.Handle("GET /api/v1/experimental/agent3/runs/{id}/capability-receipt", s.authMW(http.HandlerFunc(s.handleAgent3RunCapabilityReceipt)))
		s.mux.Handle("GET /api/v1/experimental/agent3/runs/{id}/replans", s.authMW(http.HandlerFunc(s.handleAgent3RunReplans)))
		// POST .../runs/{id}/replan is gone (F-608): it carried a
		// client-authored replacement plan, and the worker now only mounts it
		// behind the same test fixture flag as explicit start. Proxying a route
		// the worker does not serve is an API surface that lies about itself.
		// Production replanning is replan-preview + a single-use apply, which is
		// what both clients already call.
		s.mux.Handle("POST /api/v1/experimental/agent3/runs/{id}/replan-preview", s.authMW(http.HandlerFunc(s.handleAgent3RunReplanPreview)))
		s.mux.Handle("POST /api/v1/experimental/agent3/runs/{id}/answer-preview", s.authMW(http.HandlerFunc(s.handleAgent3RunAnswerPreview)))
		s.mux.Handle("POST /api/v1/experimental/agent3/replan-previews/{id}/apply", s.authMW(http.HandlerFunc(s.handleAgent3ReplanPreviewApply)))
		s.mux.Handle("POST /api/v1/experimental/agent3/runs/{id}/confirm", s.authMW(http.HandlerFunc(s.handleAgent3RunConfirm)))
		s.mux.Handle("POST /api/v1/experimental/agent3/runs/{id}/resume", s.authMW(http.HandlerFunc(s.handleAgent3RunResume)))
		s.mux.Handle("POST /api/v1/experimental/agent3/runs/{id}/cancel", s.authMW(http.HandlerFunc(s.handleAgent3RunCancel)))
	}
}

// ---- middleware ----

type ctxKey string

const deviceKey ctxKey = "device"
const requestIDKey ctxKey = "request_id"

// statusRecorder captures the status code and forwards Flush for streaming.
type statusRecorder struct {
	http.ResponseWriter
	status int
}

func (r *statusRecorder) WriteHeader(c int) {
	r.status = c
	r.ResponseWriter.WriteHeader(c)
}

func (r *statusRecorder) Flush() {
	if f, ok := r.ResponseWriter.(http.Flusher); ok {
		f.Flush()
	}
}

// logging assigns (or accepts) a request ID, propagates it downstream and back to
// the client via X-Request-ID, and emits one structured key=value line per
// request. The same ID is forwarded to upstreams by the proxy, so a single
// request can be traced across backend + worker logs.
func logging(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		id := r.Header.Get("X-Request-ID")
		if id == "" {
			if v, err := auth.NewID(); err == nil {
				id = v
			} else {
				id = "req-" + strconv.FormatInt(time.Now().UnixNano(), 16)
			}
		}
		r.Header.Set("X-Request-ID", id) // so handlers + proxy can read/forward it
		w.Header().Set("X-Request-ID", id)
		ctx := context.WithValue(r.Context(), requestIDKey, id)
		rec := &statusRecorder{ResponseWriter: w, status: http.StatusOK}
		next.ServeHTTP(rec, r.WithContext(ctx))
		log.Printf("level=info req=%s ip=%s method=%s path=%s status=%d dur_ms=%d",
			id, clientIP(r), r.Method, r.URL.Path, rec.status, time.Since(start).Milliseconds())
	})
}

// authMW enforces a valid Bearer token on every request.
//
// Loopback-free by design: there is NO localhost/loopback bypass. A request
// from 127.0.0.1 must present a valid token exactly like a LAN client. This
// prevents other local processes (or a mis-scoped reverse proxy) from calling
// protected endpoints unauthenticated.
func (s *server) authMW(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		const prefix = "Bearer "
		h := r.Header.Get("Authorization")
		if len(h) <= len(prefix) || !strings.EqualFold(h[:len(prefix)], prefix) {
			writeErr(w, http.StatusUnauthorized, "missing bearer token")
			return
		}
		token := strings.TrimSpace(h[len(prefix):])
		dv, ok := s.Store.TouchByTokenHash(auth.Hash(token), time.Now())
		if !ok {
			writeErr(w, http.StatusUnauthorized, "invalid token")
			return
		}
		ctx := context.WithValue(r.Context(), deviceKey, dv)
		next.ServeHTTP(w, r.WithContext(ctx))
	})
}

// ---- helpers ----

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

func writeErr(w http.ResponseWriter, code int, msg string) {
	writeJSON(w, code, map[string]string{"error": msg})
}
