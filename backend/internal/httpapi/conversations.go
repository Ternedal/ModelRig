package httpapi

// Unified U1, slice 1: the rig as conversation authority (#2541 G20-S1, J1).
//
// Default off. Only KALIV_CONVERSATIONS_API=1 exactly mounts the routes, and
// only then does the server open (and create) the store directory, so an
// appliance without the switch is byte-for-byte unchanged on disk and on the
// wire. Every conversation route is behind authMW: a paired, unrevoked device
// of this installation, which by default must also hold the per-device
// "conversations" grant (O1, #2541; installation scope only as the pilot on
// KALIV_CONVERSATIONS_SCOPE=installation). The scope in force is reported in
// every response ("access_scope"). The only routes without authMW are the two
// grant-administration routes (exact opt-in, loopback, separate admin key),
// recorded in docs/devcontrol/dc-l16/conversation-grant-admin-route-transition.json.
//
// Nothing here talks to the worker, Ollama or the cloud. Storing a
// conversation does not change what a chat turn sends anywhere: the #2248
// rule (only the current message may go to the cloud) is untouched.

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"modelrig/internal/config"
	"modelrig/internal/conversations"
	"modelrig/internal/store"
)

const (
	conversationsAPIFlag       = "KALIV_CONVERSATIONS_API"
	conversationsDirEnv        = "MODELRIG_CONVERSATIONS_DIR"
	conversationsScopeEnv      = "KALIV_CONVERSATIONS_SCOPE"
	conversationsGrantAdmin    = "KALIV_CONVERSATIONS_GRANT_ADMIN"
	conversationsScopeGrant    = "device_grant"
	conversationsScopeInstall  = "installation"
	conversationsSmallBodyMax  = 16 << 10
	conversationsAppendBodyMax = 2 << 20 // JSON escaping can grow 256 KiB of content
)

// conversationsAccessScope is who may use the conversation authority (owner
// decision O1, #2541). By default a paired device needs the explicit
// per-device "conversations" grant (default deny). Installation scope -- every
// paired device -- is the controlled pilot, and only on the exact opt-in
// KALIV_CONVERSATIONS_SCOPE=installation; any other value is the grant.
func conversationsAccessScope() string {
	if os.Getenv(conversationsScopeEnv) == conversationsScopeInstall {
		return conversationsScopeInstall
	}
	return conversationsScopeGrant
}

// conversationsAllowed reports whether this authenticated device may use the
// conversation authority under the current scope.
func conversationsAllowed(dv store.Device) bool {
	return conversationsAccessScope() == conversationsScopeInstall || dv.HasGrant(store.ConversationsGrant)
}

// writeConversationsGrantRequired answers a device without the grant. Nothing
// about any conversation is revealed, and nothing is sent anywhere.
func writeConversationsGrantRequired(w http.ResponseWriter) {
	writeJSON(w, http.StatusForbidden, map[string]string{
		"error":  "this device has no conversations grant; nothing was sent",
		"reason": "conversations_grant_required",
	})
}

// ConversationsAPIEnabled reports whether the conversation authority is switched on.
func ConversationsAPIEnabled() bool { return os.Getenv(conversationsAPIFlag) == "1" }

// ConversationsDir is MODELRIG_CONVERSATIONS_DIR, or "conversations" next to
// the device store.
func ConversationsDir(cfg config.Config) string {
	if v := strings.TrimSpace(os.Getenv(conversationsDirEnv)); v != "" {
		return v
	}
	return filepath.Join(filepath.Dir(cfg.DataPath), "conversations")
}

// OpenConversationsFromEnv opens the store only when the switch is on. A store
// that fails to open is returned as nil with the error: the routes then answer
// 503 instead of the server refusing to start.
func OpenConversationsFromEnv(cfg config.Config) (*conversations.Store, error) {
	if !ConversationsAPIEnabled() {
		return nil, nil
	}
	return conversations.Open(ConversationsDir(cfg))
}

func (s *server) registerConversationRoutes() {
	// O1 grant administration: not a paired-device capability (a device must
	// never grant itself). Exact opt-in, loopback only, separate admin key, like
	// A4-16's agent4:read. Independent of the API switch, so devices can be
	// granted before the authority is switched on.
	if os.Getenv(conversationsGrantAdmin) == "1" {
		s.mux.HandleFunc("PUT /api/v1/admin/devices/{id}/grants/conversations", s.handleConversationsGrantAdmin)
		s.mux.HandleFunc("DELETE /api/v1/admin/devices/{id}/grants/conversations", s.handleConversationsGrantAdmin)
	}
	if !ConversationsAPIEnabled() {
		return
	}
	s.mux.Handle("GET /api/v1/conversations", s.authMW(http.HandlerFunc(s.handleConversationsList)))
	s.mux.Handle("PUT /api/v1/conversations/{id}", s.authMW(http.HandlerFunc(s.handleConversationPut)))
	s.mux.Handle("GET /api/v1/conversations/{id}", s.authMW(http.HandlerFunc(s.handleConversationGet)))
	s.mux.Handle("PATCH /api/v1/conversations/{id}", s.authMW(http.HandlerFunc(s.handleConversationPatch)))
	s.mux.Handle("DELETE /api/v1/conversations/{id}", s.authMW(http.HandlerFunc(s.handleConversationDelete)))
	s.mux.Handle("GET /api/v1/conversations/{id}/messages", s.authMW(http.HandlerFunc(s.handleConversationMessages)))
	s.mux.Handle("POST /api/v1/conversations/{id}/messages", s.authMW(http.HandlerFunc(s.handleConversationAppend)))
}

// conversationCaller returns the store and the authenticated device, or
// answers the request itself.
func (s *server) conversationCaller(w http.ResponseWriter, r *http.Request) (*conversations.Store, string, bool) {
	dv, ok := r.Context().Value(deviceKey).(store.Device)
	if !ok || dv.ID == "" {
		writeErr(w, http.StatusUnauthorized, "no authenticated device")
		return nil, "", false
	}
	if !conversationsAllowed(dv) {
		writeConversationsGrantRequired(w)
		return nil, "", false
	}
	if s.Conversations == nil {
		writeErr(w, http.StatusServiceUnavailable, "conversation store unavailable")
		return nil, "", false
	}
	return s.Conversations, dv.ID, true
}

func conversationBody(w http.ResponseWriter, r *http.Request, max int64, v any) bool {
	r.Body = http.MaxBytesReader(w, r.Body, max)
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(v); err != nil {
		var tooBig *http.MaxBytesError
		if errors.As(err, &tooBig) {
			writeErr(w, http.StatusRequestEntityTooLarge, "request body too large")
			return false
		}
		writeErr(w, http.StatusBadRequest, "invalid JSON body")
		return false
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		writeErr(w, http.StatusBadRequest, "invalid JSON body")
		return false
	}
	return true
}

func writeConversationErr(w http.ResponseWriter, err error, current *conversations.Conversation) {
	var bad *conversations.InvalidError
	switch {
	case errors.As(err, &bad):
		writeErr(w, http.StatusBadRequest, bad.Error())
	case errors.Is(err, conversations.ErrNotFound):
		writeErr(w, http.StatusNotFound, "unknown conversation")
	case errors.Is(err, conversations.ErrGone):
		writeErr(w, http.StatusGone, "conversation deleted")
	case errors.Is(err, conversations.ErrUnavailable):
		writeErr(w, http.StatusServiceUnavailable, "conversation log unavailable")
	case errors.Is(err, conversations.ErrIdempotencyConflict):
		writeErr(w, http.StatusConflict, err.Error())
	case errors.Is(err, conversations.ErrRevisionConflict):
		body := map[string]any{"error": err.Error()}
		if current != nil {
			body["current_revision"] = current.Revision
			body["conversation"] = *current
		}
		writeJSON(w, http.StatusConflict, body)
	case errors.Is(err, conversations.ErrLimit):
		writeErr(w, http.StatusInsufficientStorage, err.Error())
	default:
		writeErr(w, http.StatusInternalServerError, "conversation write failed")
	}
}

func conversationEnvelope(extra map[string]any) map[string]any {
	out := map[string]any{"schema": conversations.Schema, "access_scope": conversationsAccessScope()}
	for k, v := range extra {
		out[k] = v
	}
	return out
}

// queryInt parses a non-negative decimal query parameter; absent means def.
func queryInt(r *http.Request, name string, def int64) (int64, bool) {
	raw, present := r.URL.Query()[name]
	if !present {
		return def, true
	}
	if len(raw) != 1 || raw[0] == "" || len(raw[0]) > 18 {
		return 0, false
	}
	for _, ch := range raw[0] {
		if ch < '0' || ch > '9' {
			return 0, false
		}
	}
	n, err := strconv.ParseInt(raw[0], 10, 64)
	return n, err == nil
}

func (s *server) handleConversationsList(w http.ResponseWriter, r *http.Request) {
	st, _, ok := s.conversationCaller(w, r)
	if !ok {
		return
	}
	limit, ok := queryInt(r, "limit", conversations.DefaultPageSize)
	if !ok || limit < 1 || limit > conversations.MaxPageSize {
		writeErr(w, http.StatusBadRequest, "limit must be 1-500")
		return
	}
	cursor := r.URL.Query().Get("cursor")
	if len(r.URL.Query()["cursor"]) > 1 || len(cursor) > 100 {
		writeErr(w, http.StatusBadRequest, "cursor: malformed")
		return
	}
	list, next, more, err := st.List(int(limit), cursor)
	if err != nil {
		writeConversationErr(w, err, nil)
		return
	}
	writeJSON(w, http.StatusOK, conversationEnvelope(map[string]any{
		"conversations": list, "next_cursor": next, "has_more": more,
	}))
}

type conversationPutRequest struct {
	Title  string `json:"title"`
	Source string `json:"source"`
	Model  string `json:"model"`
}

func (s *server) handleConversationPut(w http.ResponseWriter, r *http.Request) {
	st, device, ok := s.conversationCaller(w, r)
	if !ok {
		return
	}
	id := r.PathValue("id")
	if !conversations.ValidID(id) {
		writeErr(w, http.StatusNotFound, "unknown conversation")
		return
	}
	var req conversationPutRequest
	if !conversationBody(w, r, conversationsSmallBodyMax, &req) {
		return
	}
	c, created, err := st.Create(id, conversations.CreateInput{Title: req.Title, Source: req.Source, Model: req.Model}, device)
	if err != nil {
		writeConversationErr(w, err, nil)
		return
	}
	code := http.StatusOK
	if created {
		code = http.StatusCreated
	}
	writeJSON(w, code, conversationEnvelope(map[string]any{"conversation": c, "created": created}))
}

func (s *server) handleConversationGet(w http.ResponseWriter, r *http.Request) {
	st, _, ok := s.conversationCaller(w, r)
	if !ok {
		return
	}
	c, err := st.Get(r.PathValue("id"))
	if err != nil {
		writeConversationErr(w, err, nil)
		return
	}
	writeJSON(w, http.StatusOK, conversationEnvelope(map[string]any{"conversation": c}))
}

type conversationPatchRequest struct {
	Title        *string `json:"title"`
	BaseRevision int64   `json:"base_revision"`
}

func (s *server) handleConversationPatch(w http.ResponseWriter, r *http.Request) {
	st, device, ok := s.conversationCaller(w, r)
	if !ok {
		return
	}
	id := r.PathValue("id")
	if !conversations.ValidID(id) {
		writeErr(w, http.StatusNotFound, "unknown conversation")
		return
	}
	var req conversationPatchRequest
	if !conversationBody(w, r, conversationsSmallBodyMax, &req) {
		return
	}
	if req.Title == nil {
		writeErr(w, http.StatusBadRequest, "title: required")
		return
	}
	c, err := st.SetTitle(id, *req.Title, req.BaseRevision, device)
	if err != nil {
		writeConversationErr(w, err, &c)
		return
	}
	writeJSON(w, http.StatusOK, conversationEnvelope(map[string]any{"conversation": c}))
}

func (s *server) handleConversationDelete(w http.ResponseWriter, r *http.Request) {
	st, device, ok := s.conversationCaller(w, r)
	if !ok {
		return
	}
	purged, already, err := st.Delete(r.PathValue("id"), device)
	if err != nil {
		writeConversationErr(w, err, nil)
		return
	}
	writeJSON(w, http.StatusOK, conversationEnvelope(map[string]any{
		"deleted": true, "purged": purged, "already_deleted": already,
	}))
}

func (s *server) handleConversationMessages(w http.ResponseWriter, r *http.Request) {
	st, _, ok := s.conversationCaller(w, r)
	if !ok {
		return
	}
	after, ok := queryInt(r, "after_seq", 0)
	if !ok {
		writeErr(w, http.StatusBadRequest, "after_seq must be a non-negative integer")
		return
	}
	limit, ok := queryInt(r, "limit", conversations.DefaultPageSize)
	if !ok || limit < 1 || limit > conversations.MaxPageSize {
		writeErr(w, http.StatusBadRequest, "limit must be 1-500")
		return
	}
	msgs, c, more, err := st.Messages(r.PathValue("id"), after, int(limit))
	if err != nil {
		writeConversationErr(w, err, nil)
		return
	}
	next := after
	if len(msgs) > 0 {
		next = msgs[len(msgs)-1].Seq
	}
	writeJSON(w, http.StatusOK, conversationEnvelope(map[string]any{
		"conversation": c, "messages": msgs, "next_after_seq": next, "has_more": more,
	}))
}

type conversationAppendRequest struct {
	ClientMessageID string                   `json:"client_message_id"`
	Role            string                   `json:"role"`
	Content         *string                  `json:"content"`
	MediaJobs       []conversations.MediaJob `json:"media_jobs"`
}

func (s *server) handleConversationAppend(w http.ResponseWriter, r *http.Request) {
	st, device, ok := s.conversationCaller(w, r)
	if !ok {
		return
	}
	id := r.PathValue("id")
	if !conversations.ValidID(id) {
		writeErr(w, http.StatusNotFound, "unknown conversation")
		return
	}
	var req conversationAppendRequest
	if !conversationBody(w, r, conversationsAppendBodyMax, &req) {
		return
	}
	if req.Content == nil {
		writeErr(w, http.StatusBadRequest, "content: required")
		return
	}
	m, c, replayed, err := st.Append(id, conversations.AppendInput{
		ClientMessageID: req.ClientMessageID, Role: req.Role, Content: *req.Content, MediaJobs: req.MediaJobs,
	}, device)
	if err != nil {
		writeConversationErr(w, err, nil)
		return
	}
	code := http.StatusCreated
	if replayed {
		code = http.StatusOK
	}
	writeJSON(w, code, conversationEnvelope(map[string]any{
		"message": m, "conversation": c, "replayed": replayed,
	}))
}
