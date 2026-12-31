package httpapi

// Unified U1, slice 2 (#2541 G20-S2; owner decision O2, Anders 15/12): the rig
// records a normal chat turn in the conversation authority, so the reply is in
// the history even if it never reaches a client.
//
// Opt-in per request. A turn is recorded only when the client sends both
//
//	X-Kaliv-Conversation-ID:    <conversation id, created before with PUT>
//	X-Kaliv-Client-Message-ID:  <the user message's client id>
//
// on POST /api/v1/chat. Without the headers the route is byte-for-byte the
// existing chat path. With them it fails closed: nothing is sent to any model
// unless the user message is recorded first (or already was, by this exact
// client id and text). The reply is recorded only when the model's stream ended
// complete and 2xx; then under a client id derived from the user message's, so
// a retried turn can never record a second reply.
//
// What this does not change: the model request. The headers are not forwarded
// (the proxy copies only its fixed header set) and the body is passed on as
// received, so what reaches Ollama, and the #2248 rule that the cloud gets only
// the current message, are untouched. Recording reads nothing from the store
// into any prompt.

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"unicode/utf8"

	"modelrig/internal/conversations"
	"modelrig/internal/store"
)

const (
	conversationTurnIDHeader       = "X-Kaliv-Conversation-ID"
	conversationTurnMessageHeader  = "X-Kaliv-Client-Message-ID"
	conversationTurnUserSeqHeader  = "X-Kaliv-Conversation-User-Seq"
	conversationTurnReplyIDLabel   = "kaliv-u1-s2/assistant-reply\x00"
	conversationTurnMaxFrameBytes  = 2 << 20 // a stream:false reply of MaxContentBytes, JSON-escaped
	conversationTurnTurnAlreadyRec = "turn_already_recorded"
	conversationTurnInProgress     = "turn_in_progress"
)

// conversationTurnsInFlight holds the turns being run right now, keyed by
// store, conversation and user client id. The rig is one process, so a
// process-local claim covers every request that can reach this store.
var conversationTurnsInFlight = turnClaims{held: map[string]struct{}{}}

type turnClaims struct {
	mu   sync.Mutex
	held map[string]struct{}
}

func (c *turnClaims) claim(key string) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	if _, busy := c.held[key]; busy {
		return false
	}
	c.held[key] = struct{}{}
	return true
}

func (c *turnClaims) release(key string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	delete(c.held, key)
}

// conversationTurnStage is nil in the product. Tests set it to hold an attempt
// at a named step: "before-lookup" (the first thing after the claim) and
// "after-reply-append" (the last thing before the claim is released), so
// they can prove the claim spans everything between.
var conversationTurnStage func(step string)

func conversationTurnStep(step string) {
	if hook := conversationTurnStage; hook != nil {
		hook(step)
	}
}

func conversationTurnClaimKey(st *conversations.Store, convID, clientID string) string {
	return fmt.Sprintf("%p\x00%s\x00%s", st, convID, clientID)
}

// conversationTurnRequest reads the two headers. requested is false only when
// neither is present at all; anything else that is not exactly one valid id in
// each is a problem the caller must refuse.
func conversationTurnRequest(r *http.Request) (convID, clientID string, requested bool, problem string) {
	convs := r.Header.Values(conversationTurnIDHeader)
	msgs := r.Header.Values(conversationTurnMessageHeader)
	if len(convs) == 0 && len(msgs) == 0 {
		return "", "", false, ""
	}
	if len(convs) != 1 || len(msgs) != 1 {
		return "", "", true, "a recorded turn needs exactly one " + conversationTurnIDHeader +
			" and one " + conversationTurnMessageHeader + " header"
	}
	if !conversations.ValidID(convs[0]) || !conversations.ValidID(msgs[0]) {
		return "", "", true, "conversation and client message ids must be lowercase UUIDs"
	}
	return convs[0], msgs[0], true, ""
}

// conversationReplyClientID derives the reply's client id from the user
// message's: stable across retries, and not choosable by a client.
func conversationReplyClientID(userClientID string) string {
	sum := sha256.Sum256([]byte(conversationTurnReplyIDLabel + userClientID))
	b := sum[:16]
	b[6] = (b[6] & 0x0f) | 0x80 // version 8 (name-based, RFC 9562)
	b[8] = (b[8] & 0x3f) | 0x80 // variant 10
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[0:4], b[4:6], b[6:8], b[8:10], b[10:16])
}

// conversationTurnUserText returns the final user message's text exactly as the
// model will read it, refusing any body another JSON reader could read
// differently: duplicate keys, a key that differs from "messages", "role" or
// "content" only in case (Go's decoder, and so Ollama, folds case), trailing
// data, a final message that is not a user message, or non-string content.
func conversationTurnUserText(raw []byte) (string, error) {
	top, err := strictJSONObject(raw, "messages")
	if err != nil {
		return "", err
	}
	var msgs []json.RawMessage
	if err := json.Unmarshal(top["messages"], &msgs); err != nil || len(msgs) == 0 {
		return "", errors.New("messages is not a non-empty array")
	}
	last, err := strictJSONObject(msgs[len(msgs)-1], "role", "content")
	if err != nil {
		return "", err
	}
	var role, content string
	if json.Unmarshal(last["role"], &role) != nil || role != "user" {
		return "", errors.New("the final message is not a user message")
	}
	if json.Unmarshal(last["content"], &content) != nil {
		return "", errors.New("the final message's content is not a string")
	}
	if strings.TrimSpace(content) == "" {
		return "", errors.New("the final message is empty")
	}
	return content, nil
}

// strictJSONObject decodes one JSON object, refusing duplicate keys, a key that
// matches one of canonical only case-insensitively, and trailing data.
func strictJSONObject(raw []byte, canonical ...string) (map[string]json.RawMessage, error) {
	// encoding/json would read malformed UTF-8 as U+FFFD: the text recorded
	// would then differ from the bytes forwarded (P2.4 on #2628).
	if !utf8.Valid(raw) {
		return nil, errors.New("not valid UTF-8")
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	if tok, err := dec.Token(); err != nil || tok != json.Delim('{') {
		return nil, errors.New("not a JSON object")
	}
	out := map[string]json.RawMessage{}
	for dec.More() {
		keyTok, err := dec.Token()
		if err != nil {
			return nil, err
		}
		key, ok := keyTok.(string)
		if !ok {
			return nil, errors.New("invalid key")
		}
		if _, dup := out[key]; dup {
			return nil, errors.New("duplicate key " + strconv.Quote(key))
		}
		for _, c := range canonical {
			if key != c && strings.EqualFold(key, c) {
				return nil, errors.New("key " + strconv.Quote(key) + " differs from " + strconv.Quote(c) + " only in case")
			}
		}
		var value json.RawMessage
		if err := dec.Decode(&value); err != nil {
			return nil, err
		}
		out[key] = value
	}
	if tok, err := dec.Token(); err != nil || tok != json.Delim('}') {
		return nil, errors.New("unterminated object")
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		return nil, errors.New("trailing data")
	}
	return out, nil
}

// jsonStringValue reads a JSON string exactly: null, a number or anything
// else is not one (encoding/json would turn null into "" silently).
func jsonStringValue(raw json.RawMessage) (string, bool) {
	t := bytes.TrimSpace(raw)
	if len(t) == 0 || t[0] != '"' {
		return "", false
	}
	var v string
	if json.Unmarshal(t, &v) != nil {
		return "", false
	}
	return v, true
}

// jsonIntValue reads a JSON integer exactly (no null, string, or fraction).
func jsonIntValue(raw json.RawMessage) (int64, bool) {
	t := bytes.TrimSpace(raw)
	if len(t) == 0 || (t[0] != '-' && (t[0] < '0' || t[0] > '9')) {
		return 0, false
	}
	var v int64
	if json.Unmarshal(t, &v) != nil {
		return 0, false
	}
	return v, true
}

// jsonBoolValue reads exactly true or false.
func jsonBoolValue(raw json.RawMessage) (bool, bool) {
	switch string(bytes.TrimSpace(raw)) {
	case "true":
		return true, true
	case "false":
		return false, true
	}
	return false, false
}

func jsonIsArray(raw json.RawMessage) bool {
	t := bytes.TrimSpace(raw)
	return len(t) > 0 && t[0] == '[' && json.Valid(t)
}

func jsonIsObject(raw json.RawMessage) bool {
	t := bytes.TrimSpace(raw)
	return len(t) > 0 && t[0] == '{' && json.Valid(t)
}

// handleConsciousnessChat is the /api/v1/chat entry: a turn without the
// recording headers takes the existing path. Both kinds speak as the person chosen
// on the rig (chatTurnAsPerson).
func (s *server) handleConsciousnessChat(w http.ResponseWriter, r *http.Request) {
	convID, clientID, requested, problem := conversationTurnRequest(r)
	if !requested {
		s.chatTurnAsPerson(w, r)
		return
	}
	s.recordedChatTurn(w, r, convID, clientID, problem)
}

// recordedTurnKind is what differs between the routes a turn can be recorded on
// (U1-S2 chat, U1-S2b document chat): how the request body names the user's
// text, how big it may be, which reply stream comes back, and the unchanged
// handler that runs the turn. Everything else -- grant, store, claim, user
// message first, reply only when complete -- is the same recordedTurn.
type recordedTurnKind struct {
	maxBody  int64
	userText func(raw []byte) (string, error)
	// blocked, when set, refuses the turn before the worker even though it is
	// not answered yet (U1-S2b-2: a confirmation chain of it is under way).
	blocked  func(st *conversations.Store, convID, clientID string, seen bool) bool
	observer func(w http.ResponseWriter) turnObserver
	run      func(w http.ResponseWriter, r *http.Request)
}

// turnObserver passes the response through unchanged and says afterwards what
// the turn ended in: a complete reply to record, a parked tool confirmation
// (U1-S2b-2), or nothing (refused, failed, cut off, not understood).
type turnObserver interface {
	http.ResponseWriter
	http.Flusher
	completed() (turnOutcome, bool)
}

type turnOutcome struct {
	content        string
	media          []conversations.MediaJob
	confirmationID string // set: the turn is parked on a confirmation card
}

func (s *server) chatTurnKind() recordedTurnKind {
	return recordedTurnKind{
		maxBody:  chatGuardMaxBody,
		userText: conversationTurnUserText,
		observer: func(w http.ResponseWriter) turnObserver { return newConversationReplyObserver(w) },
		run:      s.chatTurnAsPerson,
	}
}

func (s *server) recordedChatTurn(w http.ResponseWriter, r *http.Request, convID, clientID, problem string) {
	s.recordedTurn(w, r, convID, clientID, problem, s.chatTurnKind())
}

func (s *server) recordedTurn(w http.ResponseWriter, r *http.Request, convID, clientID, problem string, kind recordedTurnKind) {
	if problem != "" {
		writeErr(w, http.StatusBadRequest, problem+"; nothing was sent")
		return
	}
	dv, ok := r.Context().Value(deviceKey).(store.Device)
	if !ok || dv.ID == "" {
		writeErr(w, http.StatusUnauthorized, "no authenticated device")
		return
	}
	// O1: a recorded turn is a use of the conversation authority; without the
	// grant it is refused before the body is read and before any model call.
	if !conversationsAllowed(dv) {
		writeConversationsGrantRequired(w)
		return
	}
	st := s.Conversations
	if st == nil {
		writeErr(w, http.StatusServiceUnavailable, "conversation store unavailable; nothing was sent")
		return
	}
	raw, err := io.ReadAll(io.LimitReader(r.Body, kind.maxBody+1))
	if err != nil {
		writeErr(w, http.StatusBadRequest, "chat request body could not be read")
		return
	}
	if int64(len(raw)) > kind.maxBody {
		writeErr(w, http.StatusRequestEntityTooLarge, "chat request body is too large")
		return
	}
	userText, err := kind.userText(raw)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{
			"error":  "a recorded turn needs one unambiguous final user message; nothing was sent",
			"reason": "unrecordable_turn",
			"detail": err.Error(),
		})
		return
	}
	replyID := conversationReplyClientID(clientID)

	// One attempt per turn at a time (Codex/ChatGPT on #2603): the claim covers
	// the lookup, the model call and the reply append, so an overlapping retry
	// cannot run the model a second time and deliver a reply the history does
	// not hold. It is released however the attempt ends, so a retry after a
	// failed attempt still runs.
	claim := conversationTurnClaimKey(st, convID, clientID)
	if !conversationTurnsInFlight.claim(claim) {
		writeJSON(w, http.StatusConflict, map[string]string{
			"error":  "this turn is already running; wait for it and read the conversation",
			"reason": conversationTurnInProgress,
		})
		return
	}
	defer conversationTurnsInFlight.release(claim)
	// The store stays owned until this turn is over: Close waits for it.
	endTurn, err := st.BeginTurn()
	if err != nil {
		writeConversationErr(w, err, nil)
		return
	}
	defer endTurn()

	// Before any model call: a new turn records the user message; a retried turn
	// is recognised by its client id and text; a completed one is not run again.
	conversationTurnStep("before-lookup")
	prior, seen, err := st.MessageByClientID(convID, clientID)
	if err != nil {
		writeConversationErr(w, err, nil)
		return
	}
	userSeq := prior.Seq
	if seen {
		if prior.Role != "user" || prior.Content != userText || len(prior.MediaJobs) != 0 {
			writeConversationErr(w, conversations.ErrIdempotencyConflict, nil)
			return
		}
		reply, done, err := st.MessageByClientID(convID, replyID)
		if err != nil {
			writeConversationErr(w, err, nil)
			return
		}
		if done {
			writeJSON(w, http.StatusConflict, map[string]any{
				"error":         "this turn is already recorded; read the conversation instead of running it again",
				"reason":        conversationTurnTurnAlreadyRec,
				"user_seq":      prior.Seq,
				"assistant_seq": reply.Seq,
			})
			return
		}
	} else {
		m, _, _, err := st.Append(convID, conversations.AppendInput{
			ClientMessageID: clientID, Role: "user", Content: userText,
		}, dv.ID)
		if err != nil {
			writeConversationErr(w, err, nil)
			return
		}
		userSeq = m.Seq
	}

	if kind.blocked != nil && kind.blocked(st, convID, clientID, seen) {
		writeJSON(w, http.StatusConflict, map[string]string{
			"error":  "a confirmation of this turn is under way; finish it or wait for it to expire; nothing was sent",
			"reason": toolConfirmChainActive,
		})
		return
	}
	r.Body = io.NopCloser(bytes.NewReader(raw))
	r.ContentLength = int64(len(raw))
	w.Header().Set(conversationTurnUserSeqHeader, strconv.FormatInt(userSeq, 10))
	obs := kind.observer(w)
	kind.run(obs, r)
	s.recordTurnOutcome(obs, st, convID, clientID, dv.ID, false)
}

// recordTurnOutcome records what a turn ended in: the reply under the derived
// id, or (a tool turn parked on a card) the binding that lets the confirmation
// record the reply later. A refused, failed or cut-off turn records nothing:
// the user message stays unanswered.
func (s *server) recordTurnOutcome(obs turnObserver, st *conversations.Store, convID, clientID, deviceID string, continuation bool) {
	turn := toolTurnKey{store: st, convID: convID, clientID: clientID}
	out, ok := obs.completed()
	if !ok {
		// Any card it showed stays held as retired (toolTurnObserver). A chosen
		// confirmation that ended so leaves its write's fate unknown.
		if continuation {
			toolConfirmations.settleChain(turn, false, toolCardNow())
		}
		return
	}
	if out.confirmationID != "" {
		if !toolConfirmations.bind(out.confirmationID, turn, deviceID, continuation, toolCardNow()) {
			log.Printf("conversation turn: confirmation not bound (full)")
			if continuation {
				toolConfirmations.settleChain(turn, false, toolCardNow())
			}
		}
		return
	}
	_, _, _, err := st.Append(convID, conversations.AppendInput{
		ClientMessageID: conversationReplyClientID(clientID), Role: "assistant",
		Content: out.content, MediaJobs: out.media,
	}, deviceID)
	if err != nil {
		// The reply has reached the client already; say only that it is not in
		// the history and why, in a fixed word: no id from the request headers,
		// no text and no error string (which can carry a path) reach the log.
		log.Printf("conversation turn: reply not recorded (%s)", conversationErrKind(err))
	}
	if continuation {
		toolConfirmations.settleChain(turn, err == nil, toolCardNow())
	}
	conversationTurnStep("after-reply-append")
}

func conversationErrKind(err error) string {
	switch {
	case errors.Is(err, conversations.ErrLimit):
		return "budget"
	case errors.Is(err, conversations.ErrGone):
		return "deleted"
	case errors.Is(err, conversations.ErrNotFound):
		return "not found"
	case errors.Is(err, conversations.ErrUnavailable):
		return "log unavailable"
	case errors.Is(err, conversations.ErrIdempotencyConflict):
		return "idempotency conflict"
	default:
		return "write failed"
	}
}

// conversationReplyObserver passes the model's response through unchanged and
// collects the assistant text of an Ollama chat response (NDJSON frames, or one
// object for stream:false). A response it cannot read completely is not
// recorded.
type conversationReplyObserver struct {
	// rag: the worker's document-chat stream (U1-S2b): its own {"phase"} and
	// {"sources"} lines may come before the model's frames, and its "nothing
	// relevant found" answer is one Ollama-shaped frame without a role.
	rag bool
	// The rag route reaches the worker through the proxy, which says how the
	// body ended (proxy.TransportObserver); only a clean end is complete.
	ended     bool
	endErr    error
	sawFrame  bool
	dst       http.ResponseWriter
	status    int
	invalid   bool
	terminal  bool
	finalized bool
	pending   []byte
	reply     strings.Builder
}

func newConversationReplyObserver(dst http.ResponseWriter) *conversationReplyObserver {
	return &conversationReplyObserver{dst: dst}
}

func (o *conversationReplyObserver) Header() http.Header { return o.dst.Header() }

func (o *conversationReplyObserver) WriteHeader(status int) {
	if o.status == 0 {
		o.status = status
	}
	o.dst.WriteHeader(status)
}

func (o *conversationReplyObserver) Write(p []byte) (int, error) {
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

func (o *conversationReplyObserver) Flush() {
	if f, ok := o.dst.(http.Flusher); ok {
		f.Flush()
	}
}

func (o *conversationReplyObserver) observe(data []byte) {
	if o.invalid || o.finalized {
		return
	}
	for len(data) > 0 {
		nl := bytes.IndexByte(data, '\n')
		if nl < 0 {
			o.appendPending(data)
			return
		}
		o.appendPending(data[:nl])
		if o.invalid {
			return
		}
		o.frame(o.pending)
		o.pending = o.pending[:0]
		if o.invalid {
			return
		}
		data = data[nl+1:]
	}
}

func (o *conversationReplyObserver) appendPending(data []byte) {
	if len(o.pending)+len(data) > conversationTurnMaxFrameBytes {
		o.invalid = true
		o.pending = nil
		return
	}
	o.pending = append(o.pending, data...)
}

func (o *conversationReplyObserver) frame(raw []byte) {
	line := bytes.TrimSpace(raw)
	if len(line) == 0 {
		return
	}
	if o.terminal || !utf8.Valid(line) {
		o.invalid = true // nothing may follow the final frame
		return
	}
	if o.rag && ragStatusLine(line) {
		return // the worker's own phase / sources line: not part of the reply
	}
	f, ok := strictChatFrame(line)
	if !ok {
		o.invalid = true
		return
	}
	first := !o.sawFrame
	o.sawFrame = true
	if f.hasMessage {
		// Only the worker's exact no-match frame may come without a role, and
		// only as the document route's first and only frame.
		roleless := o.rag && first && f.noMatchShape
		if f.role != "assistant" && !roleless {
			o.invalid = true
			return
		}
		if o.reply.Len()+len(f.content) > conversations.MaxContentBytes {
			o.invalid = true
			return
		}
		o.reply.WriteString(f.content)
	} else if !f.done {
		o.invalid = true
		return
	}
	if f.done {
		o.terminal = true
	}
}

type chatFrame struct {
	done         bool
	hasMessage   bool
	role         string
	content      string
	noMatchShape bool // exactly {"message": {"content": string}, "done": true}
}

// strictChatFrame reads one Ollama chat frame by its exact keys: one object,
// no duplicate key, no key that differs from "message", "done", "error",
// "role" or "content" only in case; "done" exactly true or false; "error"
// absent or null; "message", when present, an object whose "role" and
// "content" are strings when present. encoding/json would match keys case-
// insensitively and read null as a zero value (P2.4 on #2628).
func strictChatFrame(line []byte) (chatFrame, bool) {
	top, err := strictJSONObject(line, "message", "done", "error")
	if err != nil {
		return chatFrame{}, false
	}
	var f chatFrame
	var ok bool
	if f.done, ok = jsonBoolValue(top["done"]); !ok {
		return chatFrame{}, false
	}
	if e, present := top["error"]; present && string(bytes.TrimSpace(e)) != "null" {
		return chatFrame{}, false
	}
	m, present := top["message"]
	if !present {
		return f, true
	}
	msg, err := strictJSONObject(m, "role", "content")
	if err != nil {
		return chatFrame{}, false
	}
	f.hasMessage = true
	if v, present := msg["role"]; present {
		if f.role, ok = jsonStringValue(v); !ok {
			return chatFrame{}, false
		}
	}
	if v, present := msg["content"]; present {
		if f.content, ok = jsonStringValue(v); !ok {
			return chatFrame{}, false
		}
	}
	_, hasRole := msg["role"]
	_, hasContent := msg["content"]
	f.noMatchShape = len(top) == 2 && f.done && len(msg) == 1 && hasContent && !hasRole
	return f, true
}

// TransportEnded implements proxy.TransportObserver.
func (o *conversationReplyObserver) TransportEnded(err error) {
	if !o.ended {
		o.ended, o.endErr = true, err
	}
}

func (o *conversationReplyObserver) completed() (turnOutcome, bool) {
	if o.rag && !(o.ended && errors.Is(o.endErr, io.EOF)) {
		return turnOutcome{}, false // the body did not end cleanly
	}
	reply, ok := o.completedReply()
	return turnOutcome{content: reply}, ok
}

func (o *conversationReplyObserver) completedReply() (string, bool) {
	if !o.finalized {
		o.finalized = true
		if !o.invalid && len(bytes.TrimSpace(o.pending)) != 0 {
			o.frame(o.pending)
		}
		o.pending = nil
	}
	if o.invalid || !o.terminal || o.status < 200 || o.status >= 300 {
		return "", false
	}
	reply := o.reply.String()
	if strings.TrimSpace(reply) == "" {
		return "", false
	}
	return reply, true
}

// ---- U1-S2b: document chat (/api/v1/rag/chat) ----

// ragStatusLine reports whether a line of the worker's document-chat stream is
// one of its own status lines: an object whose only key is "phase" (a string)
// or "sources" (an array). Anything else is a model frame or invalid.
func ragStatusLine(line []byte) bool {
	obj, err := strictJSONObject(line)
	if err != nil || len(obj) != 1 {
		return false
	}
	if v, ok := obj["phase"]; ok {
		_, isString := jsonStringValue(v)
		return isString
	}
	if v, ok := obj["sources"]; ok {
		return jsonIsArray(v)
	}
	return false
}

// ragTurnUserText returns the document-chat question exactly as the worker
// reads it (QueryReq.query): one JSON object, no duplicate keys, no key that is
// "query" only case-insensitively, no trailing data, "query" a non-blank string.
// The other fields (top_k, source, ...) are the worker's to validate.
func ragTurnUserText(raw []byte) (string, error) {
	top, err := strictJSONObject(raw, "query")
	if err != nil {
		return "", err
	}
	v, ok := top["query"]
	if !ok {
		return "", errors.New("no query")
	}
	var q string
	if json.Unmarshal(v, &q) != nil {
		return "", errors.New("query is not a string")
	}
	if strings.TrimSpace(q) == "" {
		return "", errors.New("query is empty")
	}
	return q, nil
}

const ragTurnMaxBody = 1 << 20

func (s *server) ragTurnKind() recordedTurnKind {
	return recordedTurnKind{
		maxBody:  ragTurnMaxBody,
		userText: ragTurnUserText,
		observer: func(w http.ResponseWriter) turnObserver {
			o := newConversationReplyObserver(w)
			o.rag = true
			return o
		},
		run: func(w http.ResponseWriter, r *http.Request) { s.Worker.Forward(w, r, "/rag/chat") },
	}
}
