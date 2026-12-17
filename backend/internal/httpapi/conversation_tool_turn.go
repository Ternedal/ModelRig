package httpapi

// U1-S2b-2: a tool turn (/api/v1/tools/chat, /api/v1/tools/chat/stream) is
// recorded on the rig like a chat turn, and a turn parked on a confirmation
// card is finished by /api/v1/tools/confirm. See
// docs/system/UNIFIED_U1_CONVERSATION_AUTHORITY.md section 14.

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strings"
	"sync"
	"time"
	"unicode/utf8"

	"modelrig/internal/conversations"
	"modelrig/internal/store"
)

const (
	// toolTurnMaxBody bounds a recorded tool request: the message, a capped
	// history and at most one image (the worker caps the history itself).
	toolTurnMaxBody = 16 << 20
	// toolTurnMaxResult bounds the worker's answer the observer keeps: the
	// result carries the tool's output and any document context.
	toolTurnMaxResult = 4 << 20
	// toolConfirmTTL outlives the worker's own (60 s): the worker decides
	// whether a confirmation has expired; the rig only must not hold it forever.
	toolConfirmTTL = 2 * time.Minute
	// toolConfirmMax bounds the bindings held at once.
	toolConfirmMax = 1024

	toolConfirmNotBound = "confirmation_not_bound"
)

// ---- the request ----

// toolTurnUserText returns the tool turn's message exactly as the worker reads
// it (ToolChatReq.message): one JSON object, no duplicate keys, no key that is
// "message" only case-insensitively, no trailing data, a non-blank string.
func toolTurnUserText(raw []byte) (string, error) {
	top, err := strictJSONObject(raw, "message")
	if err != nil {
		return "", err
	}
	v, ok := top["message"]
	if !ok {
		return "", errors.New("no message")
	}
	var m string
	if json.Unmarshal(v, &m) != nil {
		return "", errors.New("message is not a string")
	}
	if strings.TrimSpace(m) == "" {
		return "", errors.New("message is empty")
	}
	return m, nil
}

func (s *server) toolTurnKind(workerPath string, stream bool) recordedTurnKind {
	return recordedTurnKind{
		maxBody:  toolTurnMaxBody,
		userText: toolTurnUserText,
		observer: func(w http.ResponseWriter) turnObserver { return newToolTurnObserver(w, stream) },
		run:      func(w http.ResponseWriter, r *http.Request) { s.forwardToolActor(w, r, workerPath) },
	}
}

// ---- the answer ----

// toolTurnObserver reads the worker's tool answer as it passes: one JSON
// object (/tools/chat, /tools/confirm) or NDJSON (/tools/chat/stream): only
// {"phase": string} lines, then exactly one {"result": {...}} line. An error
// line, any other line, a line after the result or a non-2xx status: nothing.
type toolTurnObserver struct {
	dst     http.ResponseWriter
	stream  bool
	status  int
	invalid bool
	body    []byte // JSON mode: the whole body; stream mode: the pending line
	result  json.RawMessage
}

func newToolTurnObserver(dst http.ResponseWriter, stream bool) *toolTurnObserver {
	return &toolTurnObserver{dst: dst, stream: stream}
}

func (o *toolTurnObserver) Header() http.Header { return o.dst.Header() }

func (o *toolTurnObserver) WriteHeader(status int) {
	if o.status == 0 {
		o.status = status
	}
	o.dst.WriteHeader(status)
}

func (o *toolTurnObserver) Write(p []byte) (int, error) {
	if o.status == 0 {
		o.status = http.StatusOK
	}
	n, err := o.dst.Write(p)
	if n > 0 {
		o.observe(p[:n])
	}
	if err != nil || n != len(p) {
		o.invalid = true
	}
	return n, err
}

func (o *toolTurnObserver) Flush() {
	if f, ok := o.dst.(http.Flusher); ok {
		f.Flush()
	}
}

func (o *toolTurnObserver) keep(data []byte) {
	if len(o.body)+len(data) > toolTurnMaxResult {
		o.invalid, o.body = true, nil
		return
	}
	o.body = append(o.body, data...)
}

func (o *toolTurnObserver) observe(data []byte) {
	if o.invalid {
		return
	}
	if !o.stream {
		o.keep(data)
		return
	}
	for len(data) > 0 && !o.invalid {
		nl := bytes.IndexByte(data, '\n')
		if nl < 0 {
			o.keep(data)
			return
		}
		o.keep(data[:nl])
		if o.invalid {
			return
		}
		o.line(o.body)
		o.body = o.body[:0]
		data = data[nl+1:]
	}
}

func (o *toolTurnObserver) line(raw []byte) {
	line := bytes.TrimSpace(raw)
	if len(line) == 0 {
		return
	}
	if o.result != nil || !utf8.Valid(line) {
		o.invalid = true // nothing may follow the result
		return
	}
	obj, err := strictJSONObject(line)
	if err != nil || len(obj) != 1 {
		o.invalid = true
		return
	}
	if v, ok := obj["phase"]; ok {
		var phase string
		if json.Unmarshal(v, &phase) != nil {
			o.invalid = true
		}
		return
	}
	if v, ok := obj["result"]; ok {
		o.result = append(json.RawMessage(nil), v...)
		return
	}
	o.invalid = true // an error line or anything unknown
}

func (o *toolTurnObserver) completed() (turnOutcome, bool) {
	if o.invalid || o.status < 200 || o.status >= 300 {
		return turnOutcome{}, false
	}
	result := o.result
	if o.stream {
		if len(bytes.TrimSpace(o.body)) != 0 {
			o.line(o.body)
			result = o.result
		}
		if o.invalid || result == nil {
			return turnOutcome{}, false
		}
	} else {
		if !utf8.Valid(o.body) {
			return turnOutcome{}, false
		}
		result = o.body
	}
	return toolTurnOutcome(result)
}

// toolTurnOutcome reads the worker's turn result. Recorded: "answered",
// "executed" and "denied" with their answer and media references. Parked:
// "confirmation_required" with a confirmation id. Anything else: nothing.
func toolTurnOutcome(raw []byte) (turnOutcome, bool) {
	var r struct {
		Status         *string `json:"status"`
		Answer         *string `json:"answer"`
		ConfirmationID *string `json:"confirmation_id"`
		MediaJobs      *[]struct {
			JobID *string `json:"job_id"`
			Kind  *string `json:"kind"`
		} `json:"media_jobs"`
	}
	if _, err := strictJSONObject(raw); err != nil {
		return turnOutcome{}, false
	}
	if json.Unmarshal(raw, &r) != nil || r.Status == nil {
		return turnOutcome{}, false
	}
	switch *r.Status {
	case "confirmation_required":
		if r.ConfirmationID == nil || !conversations.ValidID(*r.ConfirmationID) {
			return turnOutcome{}, false
		}
		return turnOutcome{confirmationID: *r.ConfirmationID}, true
	case "answered", "executed", "denied":
	default:
		return turnOutcome{}, false
	}
	var out turnOutcome
	if r.Answer != nil {
		out.content = *r.Answer
	}
	if r.MediaJobs != nil {
		for _, j := range *r.MediaJobs {
			if j.JobID == nil || j.Kind == nil {
				return turnOutcome{}, false
			}
			out.media = append(out.media, conversations.MediaJob{JobID: *j.JobID, Kind: *j.Kind})
		}
	}
	if strings.TrimSpace(out.content) == "" && len(out.media) == 0 {
		return turnOutcome{}, false
	}
	if strings.TrimSpace(out.content) == "" {
		out.content = ""
	}
	return out, true
}

// ---- the confirmation ----

type toolConfirmBinding struct {
	store    *conversations.Store
	convID   string
	clientID string // the user message's client id
	deviceID string
	expires  time.Time
}

type toolConfirmRegistry struct {
	mu   sync.Mutex
	held map[string]toolConfirmBinding
}

// toolConfirmations holds the cards a recorded tool turn is parked on. It is
// process-local like the worker's own pending confirmations: a restart of
// either forgets them, and a confirmation then runs unrecorded or not at all.
var toolConfirmations = toolConfirmRegistry{held: map[string]toolConfirmBinding{}}

func (c *toolConfirmRegistry) bind(id string, b toolConfirmBinding, now time.Time) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	for k, v := range c.held {
		if !now.Before(v.expires) {
			delete(c.held, k)
		}
	}
	if _, ok := c.held[id]; !ok && len(c.held) >= toolConfirmMax {
		return false
	}
	b.expires = now.Add(toolConfirmTTL)
	c.held[id] = b
	return true
}

// take removes and returns the binding when it is this turn's, from this
// device, and not expired. A binding that does not match is left in place.
func (c *toolConfirmRegistry) take(id string, want toolConfirmBinding, now time.Time) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	b, ok := c.held[id]
	if !ok {
		return false
	}
	if !now.Before(b.expires) {
		delete(c.held, id)
		return false
	}
	if b.store != want.store || b.convID != want.convID || b.clientID != want.clientID || b.deviceID != want.deviceID {
		return false
	}
	delete(c.held, id)
	return true
}

func (c *toolConfirmRegistry) put(id string, b toolConfirmBinding) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.held[id] = b
}

// toolConfirmID reads the confirmation id the worker reads (ConfirmChatReq):
// one JSON object, no duplicate or case-folded "confirmation_id", a valid id.
func toolConfirmID(raw []byte) (string, error) {
	top, err := strictJSONObject(raw, "confirmation_id", "decision")
	if err != nil {
		return "", err
	}
	var id string
	if json.Unmarshal(top["confirmation_id"], &id) != nil || !conversations.ValidID(id) {
		return "", errors.New("confirmation_id is not a valid id")
	}
	return id, nil
}

// recordedToolConfirm finishes a recorded tool turn parked on a card. The two
// U1 headers name the turn (the conversation and the user message's client
// id); the card must be that turn's, parked by this device. Everything is
// checked before the worker is reached; a refusal sends nothing, so the write
// on the card is not executed.
func (s *server) recordedToolConfirm(w http.ResponseWriter, r *http.Request, convID, clientID, problem string) {
	if problem != "" {
		writeErr(w, http.StatusBadRequest, problem+"; nothing was sent")
		return
	}
	dv, ok := r.Context().Value(deviceKey).(store.Device)
	if !ok || dv.ID == "" {
		writeErr(w, http.StatusUnauthorized, "no authenticated device")
		return
	}
	if !conversationsAllowed(dv) {
		writeConversationsGrantRequired(w)
		return
	}
	st := s.Conversations
	if st == nil {
		writeErr(w, http.StatusServiceUnavailable, "conversation store unavailable; nothing was sent")
		return
	}
	raw, err := io.ReadAll(io.LimitReader(r.Body, toolTurnMaxBody+1))
	if err != nil {
		writeErr(w, http.StatusBadRequest, "confirm request body could not be read")
		return
	}
	if len(raw) > toolTurnMaxBody {
		writeErr(w, http.StatusRequestEntityTooLarge, "confirm request body is too large")
		return
	}
	confirmID, err := toolConfirmID(raw)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{
			"error":  "a recorded confirmation needs one unambiguous confirmation_id; nothing was sent",
			"reason": "unrecordable_turn",
		})
		return
	}
	claim := conversationTurnClaimKey(st, convID, clientID)
	if !conversationTurnsInFlight.claim(claim) {
		writeJSON(w, http.StatusConflict, map[string]string{
			"error":  "this turn is already running; wait for it and read the conversation",
			"reason": conversationTurnInProgress,
		})
		return
	}
	defer conversationTurnsInFlight.release(claim)
	endTurn, err := st.BeginTurn()
	if err != nil {
		writeConversationErr(w, err, nil)
		return
	}
	defer endTurn()

	want := toolConfirmBinding{store: st, convID: convID, clientID: clientID, deviceID: dv.ID}
	if !toolConfirmations.take(confirmID, want, time.Now()) {
		writeJSON(w, http.StatusConflict, map[string]string{
			"error":  "this card is not one of this turn's on this device; nothing was sent",
			"reason": toolConfirmNotBound,
		})
		return
	}
	reply, done, err := st.MessageByClientID(convID, conversationReplyClientID(clientID))
	if err != nil {
		toolConfirmations.put(confirmID, withExpiry(want))
		writeConversationErr(w, err, nil)
		return
	}
	if done {
		writeJSON(w, http.StatusConflict, map[string]any{
			"error":         "this turn is already recorded; read the conversation instead of running it again",
			"reason":        conversationTurnTurnAlreadyRec,
			"assistant_seq": reply.Seq,
		})
		return
	}

	r.Body = io.NopCloser(bytes.NewReader(raw))
	r.ContentLength = int64(len(raw))
	obs := newToolTurnObserver(w, false)
	s.forwardToolActor(obs, r, "/tools/confirm/chat")
	s.recordTurnOutcome(obs, st, convID, clientID, dv.ID)
}

func withExpiry(b toolConfirmBinding) toolConfirmBinding {
	b.expires = time.Now().Add(toolConfirmTTL)
	return b
}
