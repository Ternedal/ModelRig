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
	// toolConfirmMax bounds the cards held at once. When it is reached, every
	// card this rig does not know is refused until the held ones can expire.
	toolConfirmMax = 4096

	toolConfirmNotBound     = "confirmation_not_bound"
	toolConfirmBoundToTurn  = "confirmation_bound_to_turn"
	toolConfirmUnverifiable = "confirmation_unverifiable"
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
	m, ok := jsonStringValue(top["message"])
	if !ok {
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
// line, any other line, a line after the result, a non-2xx status or a body
// that did not end cleanly (proxy.TransportObserver): nothing is recorded.
//
// A card the client may have seen is held from before the bytes carrying it
// are written: as retired (refused everywhere) until the turn ends complete
// and binds it to the turn. So a card from a recorded turn is never one this
// rig does not know.
type toolTurnObserver struct {
	dst     http.ResponseWriter
	stream  bool
	status  int
	invalid bool
	body    []byte // JSON mode: the whole body; stream mode: the pending line
	result  json.RawMessage
	cards   []string
	tail    []byte // the last bytes written, so a card split across writes is found
	ended   bool
	endErr  error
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
	// The card is held before the bytes that carry it reach the client.
	o.sniffCards(p)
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

// TransportEnded implements proxy.TransportObserver.
func (o *toolTurnObserver) TransportEnded(err error) {
	if !o.ended {
		o.ended, o.endErr = true, err
	}
}

func (o *toolTurnObserver) cleanEnd() bool { return o.ended && errors.Is(o.endErr, io.EOF) }

// sniffCards holds every card id in the bytes about to be written (with the
// last bytes written before them), before the client can read them: any
// lowercase UUID in a string after "confirmation_id". Holding too much is
// safe (a held id that is no card refuses nothing that exists); missing one
// is not, so the match is wide.
func (o *toolTurnObserver) sniffCards(p []byte) {
	seen := append(append([]byte(nil), o.tail...), p...)
	if keep := 256; len(seen) > keep {
		o.tail = append(o.tail[:0], seen[len(seen)-keep:]...)
	} else {
		o.tail = append(o.tail[:0], seen...)
	}
	key := []byte(`"confirmation_id"`)
	for {
		i := bytes.Index(seen, key)
		if i < 0 {
			return
		}
		seen = seen[i+len(key):]
		j := bytes.IndexByte(seen, '"')
		if j < 0 || j+37 > len(seen) {
			continue
		}
		if id := string(seen[j+1 : j+37]); conversations.ValidID(id) && !o.holds(id) {
			o.cards = append(o.cards, id)
			toolConfirmations.retire(id, time.Now())
		}
	}
}

func (o *toolTurnObserver) holds(id string) bool {
	for _, c := range o.cards {
		if c == id {
			return true
		}
	}
	return false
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
	obj, err := strictJSONObject(line, "phase", "result", "error")
	if err != nil || len(obj) != 1 {
		o.invalid = true
		return
	}
	if v, ok := obj["phase"]; ok {
		if _, ok := jsonStringValue(v); !ok {
			o.invalid = true
		}
		return
	}
	if v, ok := obj["result"]; ok && jsonIsObject(v) {
		o.result = append(json.RawMessage(nil), v...)
		return
	}
	o.invalid = true // an error line, a result that is not an object, anything unknown
}

func (o *toolTurnObserver) completed() (turnOutcome, bool) {
	if o.invalid || o.status < 200 || o.status >= 300 || !o.cleanEnd() {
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

// toolTurnOutcome reads the worker's turn result by its exact keys. Recorded:
// "answered", "executed" and "denied" with their answer and media references.
// Parked: "confirmation_required" with a confirmation id. Anything else, a
// key that differs from one of these only in case, a duplicate key, or a
// field of the wrong type (null included): nothing.
func toolTurnOutcome(raw []byte) (turnOutcome, bool) {
	top, err := strictJSONObject(raw, "status", "answer", "confirmation_id", "media_jobs")
	if err != nil {
		return turnOutcome{}, false
	}
	status, ok := jsonStringValue(top["status"])
	if !ok {
		return turnOutcome{}, false
	}
	switch status {
	case "confirmation_required":
		id, ok := jsonStringValue(top["confirmation_id"])
		if !ok || !conversations.ValidID(id) {
			return turnOutcome{}, false
		}
		return turnOutcome{confirmationID: id}, true
	case "answered", "executed", "denied":
	default:
		return turnOutcome{}, false
	}
	var out turnOutcome
	if v, present := top["answer"]; present {
		if out.content, ok = jsonStringValue(v); !ok {
			return turnOutcome{}, false
		}
	}
	if v, present := top["media_jobs"]; present {
		var jobs []json.RawMessage
		if !jsonIsArray(v) || json.Unmarshal(v, &jobs) != nil {
			return turnOutcome{}, false
		}
		for _, j := range jobs {
			ref, err := strictJSONObject(j, "job_id", "kind")
			if err != nil {
				return turnOutcome{}, false
			}
			id, ok1 := jsonStringValue(ref["job_id"])
			kind, ok2 := jsonStringValue(ref["kind"])
			if !ok1 || !ok2 {
				return turnOutcome{}, false
			}
			out.media = append(out.media, conversations.MediaJob{JobID: id, Kind: kind})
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

// ---- the cards ----

type toolTurnKey struct {
	store    *conversations.Store
	convID   string
	clientID string // the user message's client id
}

type toolCard struct {
	turn     toolTurnKey
	deviceID string
	expires  time.Time
	retired  bool // seen but not (or no longer) bound: refused everywhere
}

type toolConfirmRegistry struct {
	mu       sync.Mutex
	held     map[string]*toolCard
	openedAt time.Time // cards from before this are unknown to the rig
	fullTill time.Time // after the registry was full, unknown cards are refused until then
}

// toolConfirmations holds every card that passed through a recorded tool turn
// in this process. The worker holds its cards for 60 s; the rig holds them
// for toolConfirmTTL. A confirmation without the U1 headers is forwarded only
// for a card this rig does not hold, and only when the rig would hold it if it
// were a recorded turn's: not within toolConfirmTTL of the rig's start or of
// the registry being full.
var toolConfirmations = newToolConfirmRegistry(time.Now())

func newToolConfirmRegistry(now time.Time) *toolConfirmRegistry {
	return &toolConfirmRegistry{held: map[string]*toolCard{}, openedAt: now}
}

func (c *toolConfirmRegistry) pruneLocked(now time.Time) {
	for k, v := range c.held {
		if !now.Before(v.expires) {
			delete(c.held, k)
		}
	}
}

func (c *toolConfirmRegistry) roomLocked(id string, now time.Time) bool {
	if _, ok := c.held[id]; ok || len(c.held) < toolConfirmMax {
		return true
	}
	c.fullTill = now.Add(toolConfirmTTL)
	return false
}

// retire holds a card as refused everywhere (seen, not bound).
func (c *toolConfirmRegistry) retire(id string, now time.Time) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.pruneLocked(now)
	if v, ok := c.held[id]; ok {
		v.retired = true
		return
	}
	if c.roomLocked(id, now) {
		c.held[id] = &toolCard{retired: true, expires: now.Add(toolConfirmTTL)}
	}
}

// bind binds a card to the turn that parked on it.
func (c *toolConfirmRegistry) bind(id string, turn toolTurnKey, deviceID string, now time.Time) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.pruneLocked(now)
	if !c.roomLocked(id, now) {
		return false
	}
	c.held[id] = &toolCard{turn: turn, deviceID: deviceID, expires: now.Add(toolConfirmTTL)}
	return true
}

// matches reports whether the card is bound, unexpired, to this turn and
// device. It changes nothing.
func (c *toolConfirmRegistry) matches(id string, turn toolTurnKey, deviceID string, now time.Time) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	v, ok := c.held[id]
	return ok && !v.retired && now.Before(v.expires) && v.turn == turn && v.deviceID == deviceID
}

// take chooses this card for the turn: it is retired (single use), and so is
// every other card bound to the same turn, so only one chain of cards per turn
// can reach the worker (P2.2 on #2628). It reports false, changing nothing,
// unless the card matches.
func (c *toolConfirmRegistry) take(id string, turn toolTurnKey, deviceID string, now time.Time) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	v, ok := c.held[id]
	if !ok || v.retired || !now.Before(v.expires) || v.turn != turn || v.deviceID != deviceID {
		return false
	}
	for _, other := range c.held {
		if other.turn == turn {
			other.retired = true
		}
	}
	return true
}

// unrecordedAllowed decides a confirmation without the U1 headers: refused
// for a card this rig holds, and for any card while the rig cannot know
// whether it would hold it (after its start or while it was full).
func (c *toolConfirmRegistry) unrecordedAllowed(id string, now time.Time) (bool, string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.pruneLocked(now)
	if _, ok := c.held[id]; ok {
		return false, toolConfirmBoundToTurn
	}
	if now.Before(c.openedAt.Add(toolConfirmTTL)) || now.Before(c.fullTill) {
		return false, toolConfirmUnverifiable
	}
	return true, ""
}

// toolConfirmID reads the confirmation id the worker reads (ConfirmChatReq):
// one JSON object, no duplicate or case-folded "confirmation_id", a valid id.
func toolConfirmID(raw []byte) (string, error) {
	top, err := strictJSONObject(raw, "confirmation_id", "decision")
	if err != nil {
		return "", err
	}
	id, ok := jsonStringValue(top["confirmation_id"])
	if !ok || !conversations.ValidID(id) {
		return "", errors.New("confirmation_id is not a valid id")
	}
	return id, nil
}

func readToolConfirmBody(w http.ResponseWriter, r *http.Request) ([]byte, bool) {
	raw, err := io.ReadAll(io.LimitReader(r.Body, toolTurnMaxBody+1))
	if err != nil {
		writeErr(w, http.StatusBadRequest, "confirm request body could not be read")
		return nil, false
	}
	if len(raw) > toolTurnMaxBody {
		writeErr(w, http.StatusRequestEntityTooLarge, "confirm request body is too large")
		return nil, false
	}
	r.Body = io.NopCloser(bytes.NewReader(raw))
	r.ContentLength = int64(len(raw))
	return raw, true
}

// unrecordedToolConfirm is /api/v1/tools/confirm without the U1 headers. A
// card from a recorded turn cannot be confirmed this way (P1.1 on #2628): it
// is refused before the worker, so its write is not executed. Any other card
// is the existing forward, with the body unchanged.
func (s *server) unrecordedToolConfirm(w http.ResponseWriter, r *http.Request) {
	raw, ok := readToolConfirmBody(w, r)
	if !ok {
		return
	}
	top, err := strictJSONObject(raw, "confirmation_id")
	if err != nil {
		writeErr(w, http.StatusBadRequest, "a confirmation needs one JSON object with one confirmation_id; nothing was sent")
		return
	}
	if id, isString := jsonStringValue(top["confirmation_id"]); isString {
		if allowed, reason := toolConfirmations.unrecordedAllowed(id, time.Now()); !allowed {
			msg := "this card belongs to a recorded turn; confirm it with the turn's headers; nothing was sent"
			status := http.StatusConflict
			if reason == toolConfirmUnverifiable {
				msg = "this card cannot be checked right now; ask again; nothing was sent"
				status = http.StatusServiceUnavailable
			}
			writeJSON(w, status, map[string]string{"error": msg, "reason": reason})
			return
		}
	}
	s.forwardToolActor(w, r, "/tools/confirm/chat")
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
	raw, ok := readToolConfirmBody(w, r)
	if !ok {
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

	turn := toolTurnKey{store: st, convID: convID, clientID: clientID}
	notBound := func() {
		writeJSON(w, http.StatusConflict, map[string]string{
			"error":  "this card is not one of this turn's on this device; nothing was sent",
			"reason": toolConfirmNotBound,
		})
	}
	if !toolConfirmations.matches(confirmID, turn, dv.ID, time.Now()) {
		notBound()
		return
	}
	reply, done, err := st.MessageByClientID(convID, conversationReplyClientID(clientID))
	if err != nil {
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
	if !toolConfirmations.take(confirmID, turn, dv.ID, time.Now()) {
		notBound()
		return
	}

	obs := newToolTurnObserver(w, false)
	s.forwardToolActor(obs, r, "/tools/confirm/chat")
	s.recordTurnOutcome(obs, st, convID, clientID, dv.ID)
}
