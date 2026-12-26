package httpapi

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net/http"
	"os"
	"strings"
	"time"
	"unicode/utf8"
)

const (
	memory4ChatWriteFlag              = "KALIV_MEMORY4_CHAT_WRITE_ENABLED"
	memory4PrepareTurnPath            = "/experimental/memory4/prepare-completed-turn"
	memory4CommitPreparedPath         = "/experimental/memory4/commit-prepared-turn"
	memory4SettlePreparedPath         = "/experimental/memory4/settle-prepared-turn"
	memory4SettledTurnSchema          = "kaliv-memory-settled-turn/v1"
	memory4PreparedTurnSchema         = "kaliv-memory-prepared-turn/v1"
	memory4TurnWriteReceiptSchema     = "kaliv-memory-completed-turn-write-receipt/v1"
	memory4MaxCompletedTurnCharacters = 16_000
	memory4MaxWriteResponseBytes      = 64 << 10
	memory4MaxObservedFrameBytes      = 256 << 10
	memory4MaxDurableIDBytes          = 100
)

// How long the backend waits for one answer, no proof of anything: the worker may still
// be storing when it runs out. Only its own answer ends the use of the grant.
var (
	memory4CommitTimeout = 15 * time.Second
	memory4SettleTimeout = 5 * time.Second
	memory4SettlePause   = 250 * time.Millisecond // doubled up to memory4SettleTimeout
)

type memory4CompletedTurnWriteRequest struct {
	UserText      string `json:"user_text"`
	AssistantText string `json:"assistant_text"`
	SourceRef     string `json:"source_ref"`
}

type memory4CompletedTurnWriteReceipt struct {
	Schema          string   `json:"schema"`
	CandidateCount  int      `json:"candidate_count"`
	ConsideredCount int      `json:"considered_count"`
	CreatedCount    int      `json:"created_count"`
	SupersededCount int      `json:"superseded_count"`
	DedupedCount    int      `json:"deduped_count"`
	SkippedCount    int      `json:"skipped_count"`
	CreatedIDs      []string `json:"created_ids"`
	SupersededIDs   []string `json:"superseded_ids"`
	SupersedingIDs  []string `json:"superseding_ids"`
	DedupedIDs      []string `json:"deduped_ids"`
	Replayed        bool     `json:"replayed"`
	SentToStore     bool     `json:"sent_to_store"`
}

type memory4OllamaChatFrame struct {
	Message *struct {
		Role    string `json:"role"`
		Content string `json:"content"`
	} `json:"message"`
	Done  *bool           `json:"done"`
	Error json.RawMessage `json:"error"`
}

// handleMemory4ChatWrite preserves the existing R05/read handler as the owner of
// model request semantics. It only probes the original bounded request to retain
// the current user text, then observes the already-streamed model response. Any
// memory failure is secondary and cannot rewrite an HTTP response that the chat
// path already emitted.
//
// U2-M1d: the W04-A call is made after a valid terminal frame, but not on the
// client's time. It takes a whole model call, and the clients read an answer to
// the end of the connection: they would show it as unfinished until then, and one
// that left would have made the rig forget. There is still one try, no queue and
// no retry, and the grant decides at the commit, as before.
func (s *server) handleMemory4ChatWrite(w http.ResponseWriter, r *http.Request) {
	originalLength := r.ContentLength
	probe, err := io.ReadAll(io.LimitReader(r.Body, memory4MaxChatProbeBytes+1))
	if err != nil {
		memory4RestorePartialProbe(r, probe, originalLength)
		s.handleMemory4ChatRead(w, r)
		return
	}
	if len(probe) > memory4MaxChatProbeBytes {
		memory4RestorePartialProbe(r, probe, originalLength)
		s.handleMemory4ChatRead(w, r)
		return
	}

	userText, ok := memory4WriteUserForTurn(probe)
	restoreMemory4ChatBody(r, probe, originalLength)
	if !ok || s.Worker == nil || !scheduleWorkerIsLoopback(s.Worker.BaseURL) {
		s.handleMemory4ChatRead(w, r)
		return
	}

	observer := newMemory4ChatWriteObserver(w)
	s.handleMemory4ChatRead(observer, r)
	assistantText, ok := observer.completedAssistant()
	if !ok {
		return
	}
	if !s.memory4Allowed(r) { // revoked while the model answered: the worker is not told of the turn
		return
	}
	sourceRef, err := memory4NewChatSourceRef()
	if err != nil {
		return
	}
	turn := memory4CompletedTurnWriteRequest{
		UserText:      userText,
		AssistantText: assistantText,
		SourceRef:     sourceRef,
	}
	r = r.WithContext(context.WithoutCancel(r.Context()))
	memory4AfterAnswer(func() { _ = s.requestMemory4CompletedTurnWrite(r, turn) })
}

// memory4AfterAnswer runs what is left of a turn when the client has its answer. A panic
// there ends that turn, as net/http does for a request, not the backend.
var memory4AfterAnswer = func(rest func()) {
	go func() {
		defer func() {
			if recover() != nil {
				log.Printf("memory completed-turn write ended in a panic")
			}
		}()
		rest()
	}()
}

func memory4RestorePartialProbe(r *http.Request, probe []byte, originalLength int64) {
	r.Body = io.NopCloser(io.MultiReader(bytes.NewReader(probe), r.Body))
	r.ContentLength = originalLength
}

func memory4WriteUserForTurn(raw []byte) (string, bool) {
	var probe memory4ChatProbe
	if err := json.Unmarshal(raw, &probe); err != nil || len(probe.Messages) == 0 {
		return "", false
	}
	turn := probe.Messages[len(probe.Messages)-1]
	if turn.Role != "user" {
		return "", false
	}
	var content string
	if err := json.Unmarshal(turn.Content, &content); err != nil {
		return "", false
	}
	canonical := strings.TrimSpace(content)
	if canonical == "" || utf8.RuneCountInString(canonical) > memory4MaxCompletedTurnCharacters {
		return "", false
	}
	return canonical, true
}

func memory4NewChatSourceRef() (string, error) {
	var nonce [16]byte
	if _, err := rand.Read(nonce[:]); err != nil {
		return "", err
	}
	return "chat:" + hex.EncodeToString(nonce[:]), nil
}

type memory4ChatWriteObserver struct {
	dst            http.ResponseWriter
	status         int
	invalid        bool
	terminal       bool
	finalized      bool
	pending        []byte
	assistant      strings.Builder
	assistantRunes int
}

func newMemory4ChatWriteObserver(dst http.ResponseWriter) *memory4ChatWriteObserver {
	return &memory4ChatWriteObserver{dst: dst}
}

func (o *memory4ChatWriteObserver) Header() http.Header {
	return o.dst.Header()
}

func (o *memory4ChatWriteObserver) WriteHeader(status int) {
	if o.status == 0 {
		o.status = status
	}
	o.dst.WriteHeader(status)
}

func (o *memory4ChatWriteObserver) Write(p []byte) (int, error) {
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

func (o *memory4ChatWriteObserver) Flush() {
	if flusher, ok := o.dst.(http.Flusher); ok {
		flusher.Flush()
	}
}

func (o *memory4ChatWriteObserver) observe(data []byte) {
	if o.invalid || o.finalized {
		return
	}
	for len(data) > 0 {
		newline := bytes.IndexByte(data, '\n')
		if newline < 0 {
			o.appendPending(data)
			return
		}
		o.appendPending(data[:newline])
		if o.invalid {
			return
		}
		o.processFrame(o.pending)
		o.pending = o.pending[:0]
		if o.invalid {
			return
		}
		data = data[newline+1:]
	}
}

func (o *memory4ChatWriteObserver) appendPending(data []byte) {
	if len(o.pending)+len(data) > memory4MaxObservedFrameBytes {
		o.invalid = true
		o.pending = nil
		return
	}
	o.pending = append(o.pending, data...)
}

func (o *memory4ChatWriteObserver) processFrame(raw []byte) {
	line := bytes.TrimSpace(raw)
	if len(line) == 0 {
		return
	}
	if o.terminal || !utf8.Valid(line) {
		o.invalid = true
		return
	}
	var frame memory4OllamaChatFrame
	if err := json.Unmarshal(line, &frame); err != nil || frame.Done == nil {
		o.invalid = true
		return
	}
	if len(frame.Error) != 0 && !bytes.Equal(bytes.TrimSpace(frame.Error), []byte("null")) {
		o.invalid = true
		return
	}
	if frame.Message == nil {
		if !*frame.Done {
			o.invalid = true
			return
		}
	} else {
		if frame.Message.Role != "assistant" {
			o.invalid = true
			return
		}
		if frame.Message.Content != "" {
			added := utf8.RuneCountInString(frame.Message.Content)
			if o.assistantRunes+added > memory4MaxCompletedTurnCharacters {
				o.invalid = true
				return
			}
			o.assistant.WriteString(frame.Message.Content)
			o.assistantRunes += added
		}
	}
	if *frame.Done {
		o.terminal = true
	}
}

func (o *memory4ChatWriteObserver) completedAssistant() (string, bool) {
	if !o.finalized {
		o.finalized = true
		if !o.invalid && len(bytes.TrimSpace(o.pending)) != 0 {
			o.processFrame(o.pending)
		}
		o.pending = nil
	}
	if o.invalid || !o.terminal || o.status < 200 || o.status >= 300 {
		return "", false
	}
	assistant := strings.TrimSpace(o.assistant.String())
	if assistant == "" || utf8.RuneCountInString(assistant) > memory4MaxCompletedTurnCharacters {
		return "", false
	}
	return assistant, true
}

// requestMemory4CompletedTurnWrite stores one finished turn in two steps. First the
// worker proposes what to remember, which takes a model call and stores nothing. Then
// the proposal is committed under the device's grant. This is the authority boundary for
// writing memory: ending the device's access succeeds only when the worker has said that
// the commit is over, so nothing more from that device is stored after it has.
func (s *server) requestMemory4CompletedTurnWrite(
	r *http.Request,
	turn memory4CompletedTurnWriteRequest,
) error {
	if s.Worker == nil || !scheduleWorkerIsLoopback(s.Worker.BaseURL) {
		return errors.New("memory completed-turn write requires loopback worker")
	}
	timeout := s.Cfg.RequestTimeout
	if timeout <= 0 {
		timeout = 30 * time.Second
	}
	body, err := s.postMemory4Worker(r.Context(), r, memory4PrepareTurnPath, turn, timeout)
	if err != nil {
		return err
	}
	ticket, err := memory4PreparedTicket(body)
	if err != nil || ticket == "" { // nothing worth remembering
		return err
	}
	body, allowed, err := s.commitMemory4Ticket(r, memory4CommitPreparedPath, ticket)
	if !allowed {
		return errors.New("memory access ended before the turn was stored")
	}
	if err != nil {
		return err
	}
	if err := requireMemory4WriteReceiptFields(body); err != nil {
		return err
	}
	var receipt memory4CompletedTurnWriteReceipt
	dec := json.NewDecoder(bytes.NewReader(body))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&receipt); err != nil {
		return err
	}
	if err := ensureMemory4JSONEOF(dec); err != nil {
		return err
	}
	return validateMemory4WriteReceipt(receipt)
}

// commitMemory4Ticket has the worker carry out what it prepared under ticket, and gives its
// answer; allowed is false when the device's access had ended, and then nothing was asked for.
// An error is no answer: what was asked for may have been done, or be done still, and the use
// of the grant lasts until the worker has said that it is over.
func (s *server) commitMemory4Ticket(r *http.Request, path, ticket string) (body []byte, allowed bool, err error) {
	allowed = s.whileMemory4Allowed(r, ticket, func(ended func()) {
		answered := false
		defer func() {
			if answered {
				ended()
				return
			}
			timeout, pause := memory4SettleTimeout, memory4SettlePause
			go func() {
				s.settleMemory4Turn(r, ticket, timeout, pause)
				ended()
			}()
		}()
		// Not the client's context: if it left now, the worker could still commit after
		// the grant was let go.
		body, err = s.postMemory4Worker(context.WithoutCancel(r.Context()), r, path, map[string]string{"ticket": ticket}, memory4CommitTimeout)
		answered = err == nil
	})
	return body, allowed, err
}

// settleMemory4Turn returns when the worker has said that nothing more of the ticket can be
// stored: its commit is over, whatever came of it, or can no longer begin. A timeout, a
// refused connection or any other answer proves neither, so it asks again. It can take as
// long as the worker is away; the device's access is already closed to new writes when ended.
func (s *server) settleMemory4Turn(r *http.Request, ticket string, timeout, pause time.Duration) {
	for {
		body, err := s.postMemory4Worker(context.WithoutCancel(r.Context()), r, memory4SettlePreparedPath, map[string]string{"ticket": ticket}, timeout)
		if err == nil && memory4Settled(body, ticket) {
			return
		}
		time.Sleep(pause)
		pause = min(2*pause, timeout)
	}
}

// settleEarlierMemory4Writes takes up what a previous process of the backend did not see the
// end of. Called before a device's access is ended, which waits for them.
func (s *server) settleEarlierMemory4Writes(r *http.Request, deviceID string) {
	if s.Worker == nil || !scheduleWorkerIsLoopback(s.Worker.BaseURL) {
		return // nobody to ask: the end of access says that it is not known
	}
	timeout, pause := memory4SettleTimeout, memory4SettlePause
	for ticket, ended := range s.Store.EarlierMemoryWrites(deviceID) {
		go func() {
			s.settleMemory4Turn(r, ticket, timeout, pause)
			ended()
		}()
	}
}

func memory4Settled(body []byte, ticket string) bool {
	var settled struct {
		Schema string `json:"schema"`
		Ticket string `json:"ticket"`
	}
	dec := json.NewDecoder(bytes.NewReader(body))
	dec.DisallowUnknownFields()
	return dec.Decode(&settled) == nil && ensureMemory4JSONEOF(dec) == nil &&
		settled.Schema == memory4SettledTurnSchema && settled.Ticket == ticket
}

func (s *server) postMemory4Worker(ctx context.Context, r *http.Request, path string, payload any, timeout time.Duration) ([]byte, error) {
	return s.postMemory4WorkerUpTo(ctx, r, path, payload, timeout, memory4MaxWriteResponseBytes)
}

func (s *server) postMemory4WorkerUpTo(ctx context.Context, r *http.Request, path string, payload any, timeout time.Duration, most int64) ([]byte, error) {
	raw, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, s.Worker.BaseURL+path, bytes.NewReader(raw))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	if rid := r.Header.Get("X-Request-ID"); rid != "" {
		req.Header.Set("X-Request-ID", rid)
	}
	resp, err := memory4WorkerHTTPClient(timeout).Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 4096))
		return nil, errors.New("memory completed-turn write worker refused request")
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, most+1))
	if err != nil {
		return nil, err
	}
	if int64(len(body)) > most {
		return nil, errors.New("memory completed-turn write response exceeds bound")
	}
	return body, nil
}

// memory4PreparedTicket reads the worker's answer to a prepared turn: the ticket that
// commits it, or "" when there is nothing to store.
func memory4PreparedTicket(body []byte) (string, error) {
	var prepared struct {
		Schema         string `json:"schema"`
		CandidateCount int    `json:"candidate_count"`
		Ticket         string `json:"ticket"`
	}
	dec := json.NewDecoder(bytes.NewReader(body))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&prepared); err != nil {
		return "", err
	}
	if err := ensureMemory4JSONEOF(dec); err != nil {
		return "", err
	}
	if prepared.Schema != memory4PreparedTurnSchema || prepared.CandidateCount < 0 ||
		(prepared.CandidateCount == 0) != (prepared.Ticket == "") || len(prepared.Ticket) > memory4MaxDurableIDBytes {
		return "", errors.New("memory prepared-turn answer is invalid")
	}
	return prepared.Ticket, nil
}

func requireMemory4WriteReceiptFields(raw []byte) error {
	var top map[string]json.RawMessage
	if err := json.Unmarshal(raw, &top); err != nil {
		return err
	}
	required := []string{
		"schema",
		"candidate_count",
		"considered_count",
		"created_count",
		"superseded_count",
		"deduped_count",
		"skipped_count",
		"created_ids",
		"superseded_ids",
		"superseding_ids",
		"deduped_ids",
		"replayed",
		"sent_to_store",
	}
	if len(top) != len(required) {
		return errors.New("memory completed-turn write receipt fields mismatch")
	}
	for _, name := range required {
		if _, ok := top[name]; !ok {
			return errors.New("memory completed-turn write receipt missing required field")
		}
	}
	return nil
}

func validateMemory4WriteReceipt(receipt memory4CompletedTurnWriteReceipt) error {
	if receipt.Schema != memory4TurnWriteReceiptSchema {
		return errors.New("memory completed-turn write receipt schema mismatch")
	}
	if receipt.CandidateCount < 0 || receipt.ConsideredCount < 0 ||
		receipt.CreatedCount < 0 || receipt.SupersededCount < 0 ||
		receipt.DedupedCount < 0 || receipt.SkippedCount < 0 {
		return errors.New("memory completed-turn write receipt has negative counts")
	}
	if receipt.CandidateCount != receipt.ConsideredCount ||
		receipt.CreatedCount != len(receipt.CreatedIDs) ||
		receipt.SupersededCount != len(receipt.SupersededIDs) ||
		receipt.SupersededCount != len(receipt.SupersedingIDs) ||
		receipt.DedupedCount != len(receipt.DedupedIDs) {
		return errors.New("memory completed-turn write receipt count mismatch")
	}
	if receipt.CreatedCount+receipt.DedupedCount+receipt.SkippedCount != receipt.CandidateCount {
		return errors.New("memory completed-turn write receipt action partition mismatch")
	}
	if receipt.SupersededCount > receipt.CreatedCount {
		return errors.New("memory completed-turn write receipt supersede count mismatch")
	}
	created, err := memory4ValidatedReceiptIDs(receipt.CreatedIDs)
	if err != nil {
		return err
	}
	superseded, err := memory4ValidatedReceiptIDs(receipt.SupersededIDs)
	if err != nil {
		return err
	}
	superseding, err := memory4ValidatedReceiptIDs(receipt.SupersedingIDs)
	if err != nil {
		return err
	}
	deduped, err := memory4ValidatedReceiptIDs(receipt.DedupedIDs)
	if err != nil {
		return err
	}
	for id := range superseding {
		if _, ok := created[id]; !ok {
			return errors.New("memory completed-turn write receipt superseding id is not created")
		}
	}
	if memory4IDSetOverlap(created, superseded) ||
		memory4IDSetOverlap(created, deduped) ||
		memory4IDSetOverlap(superseded, deduped) {
		return errors.New("memory completed-turn write receipt id roles overlap")
	}
	if receipt.Replayed && (receipt.CreatedCount != 0 || receipt.SupersededCount != 0) {
		return errors.New("memory completed-turn write replay receipt reports mutations")
	}
	if receipt.CandidateCount == 0 {
		if receipt.SentToStore || receipt.Replayed || receipt.SkippedCount != 0 ||
			len(created) != 0 || len(superseded) != 0 || len(superseding) != 0 || len(deduped) != 0 {
			return errors.New("memory completed-turn zero receipt is invalid")
		}
		return nil
	}
	if !receipt.SentToStore {
		return errors.New("memory completed-turn nonempty receipt did not reach store")
	}
	return nil
}

func memory4ValidatedReceiptIDs(ids []string) (map[string]struct{}, error) {
	seen := make(map[string]struct{}, len(ids))
	for _, id := range ids {
		if id == "" || strings.TrimSpace(id) != id || strings.ContainsRune(id, '\x00') || len(id) > memory4MaxDurableIDBytes {
			return nil, errors.New("memory completed-turn write receipt contains invalid id")
		}
		if _, exists := seen[id]; exists {
			return nil, errors.New("memory completed-turn write receipt contains duplicate id")
		}
		seen[id] = struct{}{}
	}
	return seen, nil
}

func memory4IDSetOverlap(left, right map[string]struct{}) bool {
	for id := range left {
		if _, ok := right[id]; ok {
			return true
		}
	}
	return false
}

func memory4ChatWriteEnabled() bool {
	return os.Getenv(memory4ChatWriteFlag) == "1"
}
