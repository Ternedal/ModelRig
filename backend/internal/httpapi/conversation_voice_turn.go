package httpapi

// U1-S2b-3: a voice turn (/api/v1/voice/converse, /api/v1/voice/converse/stream)
// is recorded on the rig. The user's words exist only after the worker's
// speech recognition, so the user message cannot be recorded before the
// worker is reached: both messages are recorded when the turn has ended. See
// docs/system/UNIFIED_U1_CONVERSATION_AUTHORITY.md section 15.

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net/http"
	"strings"
	"unicode/utf8"

	"modelrig/internal/conversations"
	"modelrig/internal/store"
)

const (
	// voiceTurnMaxBody bounds a recorded voice request: base64 WAV audio of a
	// spoken turn (16 kHz mono, about 43 KB a second) and a short history.
	voiceTurnMaxBody = 32 << 20
	// voiceTurnMaxLine bounds one stream line or the buffered answer the
	// observer keeps: a sentence's audio, or the whole reply's audio.
	voiceTurnMaxLine = 64 << 20

	conversationTurnVoiceMismatch = "transcript_differs"
)

// voiceTurnBody accepts the body the worker reads (ConverseUploadReq) only
// when no JSON reader could read it differently: one object, no duplicate or
// case-folded "audio_base64", no trailing data, audio a non-empty string.
func voiceTurnBody(raw []byte) error {
	top, err := strictJSONObject(raw, "audio_base64")
	if err != nil {
		return err
	}
	var audio string
	if json.Unmarshal(top["audio_base64"], &audio) != nil || audio == "" {
		return errors.New("audio_base64 is not a non-empty string")
	}
	return nil
}

// voiceTurnObserver reads the worker's voice answer as it passes. Buffered
// (/voice/converse/upload): one JSON object with "transcript" and "reply".
// Stream (/voice/converse/stream): {"type": ...} lines: one "transcript"
// first, "chunk" lines, then exactly one "done" with "reply"; an "error" line,
// an unknown type, a line after "done" or a non-2xx status: nothing.
type voiceTurnObserver struct {
	dst        http.ResponseWriter
	stream     bool
	status     int
	invalid    bool
	pending    []byte
	transcript *string
	reply      *string
	done       bool
	ended      bool
	endErr     error
}

// TransportEnded implements proxy.TransportObserver: only a body that ended
// cleanly can be a complete turn (P2.3 on #2628).
func (o *voiceTurnObserver) TransportEnded(err error) {
	if !o.ended {
		o.ended, o.endErr = true, err
	}
}

func newVoiceTurnObserver(dst http.ResponseWriter, stream bool) *voiceTurnObserver {
	return &voiceTurnObserver{dst: dst, stream: stream}
}

func (o *voiceTurnObserver) Header() http.Header { return o.dst.Header() }

func (o *voiceTurnObserver) WriteHeader(status int) {
	if o.status == 0 {
		o.status = status
	}
	o.dst.WriteHeader(status)
}

func (o *voiceTurnObserver) Write(p []byte) (int, error) {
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

func (o *voiceTurnObserver) Flush() {
	if f, ok := o.dst.(http.Flusher); ok {
		f.Flush()
	}
}

func (o *voiceTurnObserver) keep(data []byte) {
	if len(o.pending)+len(data) > voiceTurnMaxLine {
		o.invalid, o.pending = true, nil
		return
	}
	o.pending = append(o.pending, data...)
}

func (o *voiceTurnObserver) observe(data []byte) {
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
		o.line(o.pending)
		o.pending = o.pending[:0]
		data = data[nl+1:]
	}
}

func (o *voiceTurnObserver) line(raw []byte) {
	line := bytes.TrimSpace(raw)
	if len(line) == 0 {
		return
	}
	if o.done || !utf8.Valid(line) {
		o.invalid = true
		return
	}
	// Exact keys (P2.4 on #2628): no duplicate, no case variant of the keys
	// read, each read field of its own type (null is none).
	ev, err := strictJSONObject(line, "type", "text", "reply", "status", "index", "audio_base64")
	if err != nil {
		o.invalid = true
		return
	}
	typ, ok := jsonStringValue(ev["type"])
	if !ok {
		o.invalid = true
		return
	}
	switch typ {
	case "transcript":
		t, ok := jsonStringValue(ev["text"])
		if o.transcript != nil || !ok {
			o.invalid = true
			return
		}
		o.transcript = &t
	case "chunk":
		// The worker's sentence (P2.4 on #2628): an integer index, its text and
		// its audio as strings (the audio may be empty when synthesis failed).
		_, okIndex := jsonIntValue(ev["index"])
		_, okText := jsonStringValue(ev["text"])
		_, okAudio := jsonStringValue(ev["audio_base64"])
		if o.transcript == nil || !okIndex || !okText || !okAudio {
			o.invalid = true
		}
	case "done":
		r, ok := jsonStringValue(ev["reply"])
		if o.transcript == nil || !ok {
			o.invalid = true
			return
		}
		o.reply, o.done = &r, true
	default: // "error" and anything unknown
		o.invalid = true
	}
}

// completedVoice returns the transcript and the reply of a turn that ended
// complete; ok is false otherwise.
func (o *voiceTurnObserver) completedVoice() (transcript, reply string, ok bool) {
	if o.invalid || o.status < 200 || o.status >= 300 || !o.ended || !errors.Is(o.endErr, io.EOF) {
		return "", "", false
	}
	if o.stream {
		if len(bytes.TrimSpace(o.pending)) != 0 {
			o.line(o.pending)
		}
		if o.invalid || !o.done {
			return "", "", false
		}
	} else {
		if !utf8.Valid(o.pending) {
			return "", "", false
		}
		res, err := strictJSONObject(o.pending, "transcript", "reply")
		if err != nil {
			return "", "", false
		}
		t, ok1 := jsonStringValue(res["transcript"])
		r, ok2 := jsonStringValue(res["reply"])
		if !ok1 || !ok2 {
			return "", "", false
		}
		o.transcript, o.reply = &t, &r
	}
	if strings.TrimSpace(*o.transcript) == "" || strings.TrimSpace(*o.reply) == "" {
		return "", "", false
	}
	return *o.transcript, *o.reply, true
}

// recordedVoiceTurn records a voice turn. Everything that can be checked
// without the user's words is checked before the worker is reached: headers,
// device, grant, store, body, the conversation, the claim, and whether the
// turn is already answered. The two messages are recorded after the turn, the
// user's (the transcript) first, and only when the turn ended complete.
func (s *server) recordedVoiceTurn(w http.ResponseWriter, r *http.Request, convID, clientID, problem, workerPath string, stream bool) {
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
	raw, err := io.ReadAll(io.LimitReader(r.Body, voiceTurnMaxBody+1))
	if err != nil {
		writeErr(w, http.StatusBadRequest, "voice request body could not be read")
		return
	}
	if len(raw) > voiceTurnMaxBody {
		writeErr(w, http.StatusRequestEntityTooLarge, "voice request body is too large")
		return
	}
	if err := voiceTurnBody(raw); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{
			"error":  "a recorded voice turn needs one unambiguous audio_base64; nothing was sent",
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

	// The conversation must exist and be writable before anything is sent: a
	// read of the reply id answers 404/410/503 as an append would.
	replyID := conversationReplyClientID(clientID)
	prior, seen, err := st.MessageByClientID(convID, clientID)
	if err != nil {
		writeConversationErr(w, err, nil)
		return
	}
	if seen {
		if prior.Role != "user" || len(prior.MediaJobs) != 0 {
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
	}

	r.Body = io.NopCloser(bytes.NewReader(raw))
	r.ContentLength = int64(len(raw))
	obs := newVoiceTurnObserver(w, stream)
	s.WorkerSlow.Forward(obs, r, workerPath)

	transcript, reply, ok := obs.completedVoice()
	if !ok {
		return // refused, failed or cut off: nothing is recorded
	}
	conversationTurnStep("voice-before-record")
	if seen && prior.Content != transcript {
		// A retry: the earlier attempt recorded what was heard then. A
		// different transcript is a different turn; its reply is not added.
		log.Printf("conversation turn: voice reply not recorded (%s)", conversationTurnVoiceMismatch)
		return
	}
	// Both in one write, or neither (a retry whose transcript an earlier
	// attempt recorded adds the reply alone).
	if _, _, err := st.AppendPair(convID,
		conversations.AppendInput{ClientMessageID: clientID, Role: "user", Content: transcript},
		conversations.AppendInput{ClientMessageID: replyID, Role: "assistant", Content: reply},
		dv.ID); err != nil {
		log.Printf("conversation turn: voice turn not recorded (%s)", conversationErrKind(err))
		return
	}
	conversationTurnStep("after-reply-append")
}
