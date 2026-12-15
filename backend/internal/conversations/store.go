// Package conversations is the rig-side conversation authority (Unified U1;
// #2541 G20-S1 / journey J1). Until now every client owned its conversations
// locally and sent the history with each turn, so a conversation started on
// one device did not exist on another. This store makes the rig the single
// authority for conversation identity, ordering and history.
//
// Storage model, chosen to keep the backend dependency-free (no cgo, no module
// downloads) like the device store:
//
//   - one append-only event log per conversation, <dir>/<uuid>.jsonl;
//   - every event carries a contiguous revision (rev), and every message a
//     contiguous sequence number (seq) assigned by the rig, so clients sync with
//     "give me everything after seq N" and the order is the rig's, not a client's;
//   - every append is written in one call and fsynced before it is applied in
//     memory, so a reply is never sent for an event that is not durable;
//   - deletes are recorded in <dir>/tombstones.jsonl (fsynced) before the log is
//     removed, so an offline device that replays an old message cannot bring a
//     deleted conversation back.
//
// Recovery is deterministic. On Open, a torn last line (a crash mid-write) is
// cut back to the last complete line; any other unreadable line marks that one
// conversation unavailable. An unavailable conversation is never written to and
// its id is never reused, so unreadable data is never silently overwritten.
//
// Authorization is not decided here. The HTTP layer admits paired devices of
// this installation and records which device wrote each event (provenance).
package conversations

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"sort"
	"strings"
	"sync"
	"time"
	"unicode"
	"unicode/utf8"
)

// Schema names the wire and log contract.
const Schema = "kaliv-conversation/v1"

const (
	logVersion = 1

	MaxContentBytes            = 256 << 10
	MaxTitleRunes              = 200
	MaxLabelBytes              = 100
	MaxMediaJobs               = 32
	MaxMessagesPerConversation = 20000
	MaxConversations           = 10000
	MaxPageSize                = 500
	DefaultPageSize            = 200

	tombstoneFile = "tombstones.jsonl"
	logSuffix     = ".jsonl"
)

var (
	ErrNotFound            = errors.New("conversation not found")
	ErrGone                = errors.New("conversation deleted")
	ErrUnavailable         = errors.New("conversation log unavailable")
	ErrIdempotencyConflict = errors.New("client_message_id already used with different content")
	ErrRevisionConflict    = errors.New("revision conflict")
	ErrLimit               = errors.New("conversation limit reached")
)

// InvalidError is a rejected input field.
type InvalidError struct{ Field, Reason string }

func (e *InvalidError) Error() string { return e.Field + ": " + e.Reason }

func invalid(field, reason string) error { return &InvalidError{Field: field, Reason: reason} }

var (
	// Same canonical lowercase UUID the clients already mint per conversation
	// (#2475 conversation ref) and the worker accepts as conversation_ref.
	uuidRe   = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)
	jobIDRe  = regexp.MustCompile(`^[0-9a-f]{32}$`)
	labelRe  = regexp.MustCompile(`^[A-Za-z0-9._:/+@-]*$`)
	deviceRe = regexp.MustCompile(`^[A-Za-z0-9_-]{1,64}$`)
)

// ValidID reports whether id is a canonical lowercase UUID.
func ValidID(id string) bool { return uuidRe.MatchString(id) }

// MediaJob references a media job the worker owns (#2419/#2475).
type MediaJob struct {
	JobID string `json:"job_id"`
	Kind  string `json:"kind"`
}

// Message is one durable, rig-ordered message.
type Message struct {
	Seq             int64      `json:"seq"`
	Revision        int64      `json:"revision"`
	ClientMessageID string     `json:"client_message_id"`
	Role            string     `json:"role"`
	Content         string     `json:"content"`
	MediaJobs       []MediaJob `json:"media_jobs"`
	CreatedAt       time.Time  `json:"created_at"`
	DeviceID        string     `json:"device_id"`
}

// Conversation is the metadata of one conversation.
type Conversation struct {
	ID              string    `json:"id"`
	Title           string    `json:"title"`
	Source          string    `json:"source"`
	Model           string    `json:"model"`
	CreatedAt       time.Time `json:"created_at"`
	UpdatedAt       time.Time `json:"updated_at"`
	CreatedByDevice string    `json:"created_by_device"`
	Revision        int64     `json:"revision"`
	LastSeq         int64     `json:"last_seq"`
	MessageCount    int       `json:"message_count"`
	// Unavailable is set when the log on disk could not be read. Such a
	// conversation is listed (so it can be seen and deleted) but never written.
	Unavailable bool `json:"unavailable"`
}

// CreateInput is the client-supplied part of a new conversation.
type CreateInput struct {
	Title  string
	Source string
	Model  string
}

// AppendInput is the client-supplied part of a new message.
type AppendInput struct {
	ClientMessageID string
	Role            string
	Content         string
	MediaJobs       []MediaJob
}

type event struct {
	V      int       `json:"v"`
	Rev    int64     `json:"rev"`
	Type   string    `json:"type"`
	At     time.Time `json:"at"`
	Device string    `json:"device"`

	ID     string  `json:"id,omitempty"`
	Title  *string `json:"title,omitempty"`
	Source string  `json:"source,omitempty"`
	Model  string  `json:"model,omitempty"`

	Seq             int64      `json:"seq,omitempty"`
	ClientMessageID string     `json:"client_message_id,omitempty"`
	Role            string     `json:"role,omitempty"`
	Content         *string    `json:"content,omitempty"`
	MediaJobs       []MediaJob `json:"media_jobs,omitempty"`
}

type tombstone struct {
	ID     string    `json:"id"`
	At     time.Time `json:"at"`
	Device string    `json:"device"`
}

type conv struct {
	meta     Conversation
	msgs     []Message
	byClient map[string]int
	broken   error
}

// Store is the conversation authority for one installation.
type Store struct {
	mu    sync.Mutex
	dir   string
	now   func() time.Time
	convs map[string]*conv
	tombs map[string]time.Time
	// tombBroken is set when a failed tombstone write could not be undone;
	// deletes then refuse until the store is reopened.
	tombBroken error
	// fault, when set by in-package tests, injects a failure at a named
	// point of a durable write ("write", "sync", "truncate", "remove").
	fault func(op string) error
}

// Open loads (or creates) the store in dir.
func Open(dir string) (*Store, error) {
	if strings.TrimSpace(dir) == "" {
		return nil, errors.New("conversation store directory is empty")
	}
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, fmt.Errorf("conversation store directory: %w", err)
	}
	s := &Store{
		dir:   dir,
		now:   time.Now,
		convs: map[string]*conv{},
		tombs: map[string]time.Time{},
	}
	if err := s.loadTombstones(); err != nil {
		return nil, err
	}
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, fmt.Errorf("conversation store directory: %w", err)
	}
	for _, e := range entries {
		name := e.Name()
		if e.IsDir() || !strings.HasSuffix(name, logSuffix) {
			continue
		}
		id := strings.TrimSuffix(name, logSuffix)
		if !ValidID(id) {
			continue
		}
		path := filepath.Join(dir, name)
		if _, deleted := s.tombs[id]; deleted {
			// A delete that crashed after its tombstone was durable: finish it.
			if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
				return nil, fmt.Errorf("finish interrupted delete of %s: %w", id, err)
			}
			continue
		}
		c, err := loadConversation(id, path)
		if err != nil {
			return nil, err
		}
		if c != nil {
			s.convs[id] = c
		}
	}
	return s, nil
}

func (s *Store) path(id string) string { return filepath.Join(s.dir, id+logSuffix) }

func (s *Store) clock() time.Time { return s.now().UTC() }

func (s *Store) inject(op string) error {
	if s.fault != nil {
		return s.fault(op)
	}
	return nil
}

// readCompleteLines returns the file's complete lines. A torn last line (no
// trailing newline: a crash mid-write) is cut off on disk too, so the next
// append starts on a clean line boundary.
func readCompleteLines(path string) ([][]byte, error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	cut := bytes.LastIndexByte(b, '\n') + 1
	if cut < len(b) {
		if err := os.Truncate(path, int64(cut)); err != nil {
			return nil, fmt.Errorf("cut torn tail: %w", err)
		}
		b = b[:cut]
	}
	if len(b) == 0 {
		return nil, nil
	}
	return bytes.Split(b[:len(b)-1], []byte{'\n'}), nil
}

func decodeStrict(line []byte, v any) error {
	dec := json.NewDecoder(bytes.NewReader(line))
	dec.DisallowUnknownFields()
	if err := dec.Decode(v); err != nil {
		return err
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		return errors.New("trailing data")
	}
	return nil
}

func (s *Store) loadTombstones() error {
	path := filepath.Join(s.dir, tombstoneFile)
	lines, err := readCompleteLines(path)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return fmt.Errorf("tombstones: %w", err)
	}
	for i, line := range lines {
		var t tombstone
		if err := decodeStrict(line, &t); err != nil || !ValidID(t.ID) || t.At.IsZero() {
			// Without a readable tombstone list a deleted id could be reused or
			// a stale replay accepted. Refuse to serve rather than guess.
			return fmt.Errorf("tombstones line %d unreadable", i+1)
		}
		s.tombs[t.ID] = t.At
	}
	return nil
}

func newConv(id string) *conv {
	return &conv{meta: Conversation{ID: id}, byClient: map[string]int{}}
}

// loadConversation replays one log. It returns (nil, nil) for a log that holds
// no complete event (a create that never became durable), which is removed.
func loadConversation(id, path string) (*conv, error) {
	lines, err := readCompleteLines(path)
	if err != nil {
		c := newConv(id)
		c.broken = err
		c.meta.Unavailable = true
		return c, nil
	}
	if len(lines) == 0 {
		if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
			return nil, fmt.Errorf("remove empty log %s: %w", id, err)
		}
		return nil, nil
	}
	c := newConv(id)
	for i, line := range lines {
		var ev event
		if err := decodeStrict(line, &ev); err != nil {
			return brokenConv(id, fmt.Errorf("line %d: %w", i+1, err)), nil
		}
		if err := c.apply(ev); err != nil {
			return brokenConv(id, fmt.Errorf("line %d: %w", i+1, err)), nil
		}
	}
	return c, nil
}

func brokenConv(id string, err error) *conv {
	c := newConv(id)
	c.broken = err
	c.meta.Unavailable = true
	return c
}

// check validates one event against the current state without changing it.
func (c *conv) check(ev event) error {
	if ev.V != logVersion {
		return fmt.Errorf("unsupported log version %d", ev.V)
	}
	if ev.Rev != c.meta.Revision+1 {
		return fmt.Errorf("revision %d does not follow %d", ev.Rev, c.meta.Revision)
	}
	if ev.At.IsZero() {
		return errors.New("event time missing")
	}
	if !deviceRe.MatchString(ev.Device) {
		return errors.New("event device invalid")
	}
	if (ev.Type == "created") != (ev.Rev == 1) {
		return errors.New("created must be exactly the first event")
	}
	switch ev.Type {
	case "created":
		if ev.ID != c.meta.ID {
			return errors.New("created id does not match log name")
		}
		title := ""
		if ev.Title != nil {
			title = *ev.Title
		}
		return validateCreate(CreateInput{Title: title, Source: ev.Source, Model: ev.Model})
	case "message":
		if ev.Seq != c.meta.LastSeq+1 {
			return fmt.Errorf("seq %d does not follow %d", ev.Seq, c.meta.LastSeq)
		}
		if ev.Content == nil {
			return errors.New("message content missing")
		}
		in := AppendInput{ClientMessageID: ev.ClientMessageID, Role: ev.Role, Content: *ev.Content, MediaJobs: ev.MediaJobs}
		if err := validateAppend(in); err != nil {
			return err
		}
		if _, dup := c.byClient[ev.ClientMessageID]; dup {
			return errors.New("duplicate client_message_id in log")
		}
		return nil
	case "title":
		if ev.Title == nil {
			return errors.New("title missing")
		}
		return validateTitle(*ev.Title)
	default:
		return fmt.Errorf("unknown event type %q", ev.Type)
	}
}

// commit applies an event that check accepted. It cannot fail.
func (c *conv) commit(ev event) {
	switch ev.Type {
	case "created":
		title := ""
		if ev.Title != nil {
			title = *ev.Title
		}
		c.meta.Title, c.meta.Source, c.meta.Model = title, ev.Source, ev.Model
		c.meta.CreatedAt, c.meta.CreatedByDevice = ev.At, ev.Device
	case "message":
		c.byClient[ev.ClientMessageID] = len(c.msgs)
		c.msgs = append(c.msgs, Message{
			Seq: ev.Seq, Revision: ev.Rev, ClientMessageID: ev.ClientMessageID,
			Role: ev.Role, Content: *ev.Content, MediaJobs: cloneJobs(ev.MediaJobs),
			CreatedAt: ev.At, DeviceID: ev.Device,
		})
		c.meta.LastSeq = ev.Seq
		c.meta.MessageCount = len(c.msgs)
	case "title":
		c.meta.Title = *ev.Title
	}
	c.meta.Revision = ev.Rev
	c.meta.UpdatedAt = ev.At
}

// apply is check followed by commit; replay uses it.
func (c *conv) apply(ev event) error {
	if err := c.check(ev); err != nil {
		return err
	}
	c.commit(ev)
	return nil
}

func cloneJobs(in []MediaJob) []MediaJob {
	out := make([]MediaJob, len(in))
	copy(out, in)
	return out
}

func cleanText(field, v string, maxBytes int) error {
	if !utf8.ValidString(v) {
		return invalid(field, "not valid UTF-8")
	}
	if len(v) > maxBytes {
		return invalid(field, fmt.Sprintf("longer than %d bytes", maxBytes))
	}
	return nil
}

func validateTitle(t string) error {
	if err := cleanText("title", t, MaxTitleRunes*4); err != nil {
		return err
	}
	if utf8.RuneCountInString(t) > MaxTitleRunes {
		return invalid("title", fmt.Sprintf("longer than %d characters", MaxTitleRunes))
	}
	for _, r := range t {
		if unicode.IsControl(r) {
			return invalid("title", "contains control characters")
		}
	}
	return nil
}

func validateLabel(field, v string) error {
	if len(v) > MaxLabelBytes || !labelRe.MatchString(v) {
		return invalid(field, "must be at most 100 characters of A-Z a-z 0-9 . _ : / + @ -")
	}
	return nil
}

func validateCreate(in CreateInput) error {
	if err := validateTitle(in.Title); err != nil {
		return err
	}
	if err := validateLabel("source", in.Source); err != nil {
		return err
	}
	return validateLabel("model", in.Model)
}

func validateAppend(in AppendInput) error {
	if !ValidID(in.ClientMessageID) {
		return invalid("client_message_id", "must be a lowercase UUID")
	}
	if in.Role != "user" && in.Role != "assistant" {
		return invalid("role", "must be user or assistant")
	}
	if err := cleanText("content", in.Content, MaxContentBytes); err != nil {
		return err
	}
	if len(in.MediaJobs) > MaxMediaJobs {
		return invalid("media_jobs", fmt.Sprintf("more than %d entries", MaxMediaJobs))
	}
	seen := map[string]bool{}
	for _, j := range in.MediaJobs {
		if !jobIDRe.MatchString(j.JobID) {
			return invalid("media_jobs", "job_id must be 32 lowercase hex characters")
		}
		if j.Kind != "image" && j.Kind != "video" {
			return invalid("media_jobs", "kind must be image or video")
		}
		if seen[j.JobID] {
			return invalid("media_jobs", "duplicate job_id")
		}
		seen[j.JobID] = true
	}
	if in.Content == "" && len(in.MediaJobs) == 0 {
		return invalid("content", "empty message without media")
	}
	return nil
}

// errPoisoned marks a failed write whose partial line could not be removed.
var errPoisoned = errors.New("log could not be restored after a failed write")

// appendLine durably appends one line. On any failure it restores the file to
// its previous length (or removes a file it created); if that also fails it
// returns errPoisoned and the caller must stop writing to this log.
func (s *Store) appendLine(path string, line []byte, create bool) error {
	flags := os.O_WRONLY | os.O_APPEND
	if create {
		flags |= os.O_CREATE | os.O_EXCL
	}
	f, err := os.OpenFile(path, flags, 0o600)
	if err != nil {
		return err
	}
	var prev int64
	if !create {
		st, err := f.Stat()
		if err != nil {
			_ = f.Close()
			return err
		}
		prev = st.Size()
	}
	werr := s.inject("write")
	if werr == nil {
		_, werr = f.Write(line)
	}
	if werr == nil {
		werr = s.inject("sync")
	}
	if werr == nil {
		werr = f.Sync()
	}
	if cerr := f.Close(); werr == nil {
		werr = cerr
	}
	if werr == nil {
		if create {
			syncDir(s.dir)
		}
		return nil
	}
	if create {
		if err := s.inject("remove"); err != nil {
			return errors.Join(werr, errPoisoned, err)
		}
		if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
			return errors.Join(werr, errPoisoned, err)
		}
		return werr
	}
	if err := s.inject("truncate"); err != nil {
		return errors.Join(werr, errPoisoned, err)
	}
	if err := os.Truncate(path, prev); err != nil {
		return errors.Join(werr, errPoisoned, err)
	}
	return werr
}

// syncDir makes a newly created file's directory entry durable where the OS
// supports it. Windows cannot fsync a directory; NTFS journals the entry.
func syncDir(dir string) {
	if runtime.GOOS == "windows" {
		return
	}
	if d, err := os.Open(dir); err == nil {
		_ = d.Sync()
		_ = d.Close()
	}
}

func encodeLine(v any) ([]byte, error) {
	b, err := json.Marshal(v)
	if err != nil {
		return nil, err
	}
	return append(b, '\n'), nil
}

// lookup returns the live conversation or the error that explains its absence.
// Callers hold s.mu.
func (s *Store) lookup(id string) (*conv, error) {
	if _, deleted := s.tombs[id]; deleted {
		return nil, ErrGone
	}
	c, ok := s.convs[id]
	if !ok {
		return nil, ErrNotFound
	}
	if c.broken != nil {
		return nil, ErrUnavailable
	}
	return c, nil
}

// writeEvent makes ev durable and then applies it: an event that check
// rejects never reaches disk, and state changes only after fsync. Callers
// hold s.mu.
func (s *Store) writeEvent(c *conv, ev event, create bool) error {
	if err := c.check(ev); err != nil {
		return err
	}
	line, err := encodeLine(ev)
	if err != nil {
		return err
	}
	if err := s.appendLine(s.path(c.meta.ID), line, create); err != nil {
		if errors.Is(err, errPoisoned) {
			c.broken = err
			c.meta.Unavailable = true
		}
		return err
	}
	c.commit(ev)
	return nil
}

func checkDevice(device string) error {
	if !deviceRe.MatchString(device) {
		return invalid("device", "not an authenticated device")
	}
	return nil
}

// Create makes the conversation id if it does not exist. Creating an existing
// conversation returns it unchanged with created=false (idempotent: a client
// that lost the reply can repeat the call). A deleted id is never reused.
func (s *Store) Create(id string, in CreateInput, device string) (Conversation, bool, error) {
	if !ValidID(id) {
		return Conversation{}, false, invalid("id", "must be a lowercase UUID")
	}
	if err := checkDevice(device); err != nil {
		return Conversation{}, false, err
	}
	if err := validateCreate(in); err != nil {
		return Conversation{}, false, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, deleted := s.tombs[id]; deleted {
		return Conversation{}, false, ErrGone
	}
	if c, ok := s.convs[id]; ok {
		if c.broken != nil {
			return Conversation{}, false, ErrUnavailable
		}
		return c.meta, false, nil
	}
	if len(s.convs) >= MaxConversations {
		return Conversation{}, false, ErrLimit
	}
	title := in.Title
	ev := event{V: logVersion, Rev: 1, Type: "created", At: s.clock(), Device: device,
		ID: id, Title: &title, Source: in.Source, Model: in.Model}
	c := newConv(id)
	if err := s.writeEvent(c, ev, true); err != nil {
		if c.broken != nil {
			s.convs[id] = c // keep the id reserved: a partial file may remain
		}
		return Conversation{}, false, err
	}
	s.convs[id] = c
	return c.meta, true, nil
}

// Get returns one conversation's metadata.
func (s *Store) Get(id string) (Conversation, error) {
	if !ValidID(id) {
		return Conversation{}, ErrNotFound
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	c, err := s.lookup(id)
	if err != nil {
		return Conversation{}, err
	}
	return c.meta, nil
}

// List returns up to limit conversations, most recently updated first.
// Unavailable conversations are included and marked.
func (s *Store) List(limit int) []Conversation {
	if limit <= 0 || limit > MaxPageSize {
		limit = DefaultPageSize
	}
	s.mu.Lock()
	out := make([]Conversation, 0, len(s.convs))
	for _, c := range s.convs {
		out = append(out, c.meta)
	}
	s.mu.Unlock()
	sort.Slice(out, func(i, j int) bool {
		if !out[i].UpdatedAt.Equal(out[j].UpdatedAt) {
			return out[i].UpdatedAt.After(out[j].UpdatedAt)
		}
		return out[i].ID < out[j].ID
	})
	if len(out) > limit {
		out = out[:limit]
	}
	return out
}

// Messages returns up to limit messages with seq > afterSeq, in rig order,
// and whether more follow.
func (s *Store) Messages(id string, afterSeq int64, limit int) ([]Message, Conversation, bool, error) {
	if !ValidID(id) {
		return nil, Conversation{}, false, ErrNotFound
	}
	if afterSeq < 0 {
		return nil, Conversation{}, false, invalid("after_seq", "must not be negative")
	}
	if limit <= 0 || limit > MaxPageSize {
		limit = DefaultPageSize
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	c, err := s.lookup(id)
	if err != nil {
		return nil, Conversation{}, false, err
	}
	// seq is contiguous from 1, so message seq n sits at index n-1.
	start := afterSeq
	if start > int64(len(c.msgs)) {
		start = int64(len(c.msgs))
	}
	end := start + int64(limit)
	if end > int64(len(c.msgs)) {
		end = int64(len(c.msgs))
	}
	page := make([]Message, 0, end-start)
	for _, m := range c.msgs[start:end] {
		m.MediaJobs = cloneJobs(m.MediaJobs)
		page = append(page, m)
	}
	return page, c.meta, end < int64(len(c.msgs)), nil
}

func sameMessage(m Message, in AppendInput) bool {
	if m.Role != in.Role || m.Content != in.Content || len(m.MediaJobs) != len(in.MediaJobs) {
		return false
	}
	for i := range m.MediaJobs {
		if m.MediaJobs[i] != in.MediaJobs[i] {
			return false
		}
	}
	return true
}

// Append adds a message. The rig assigns seq and revision. Repeating an append
// with the same client_message_id and the same content returns the stored
// message with replayed=true and writes nothing; the same id with different
// content is ErrIdempotencyConflict.
func (s *Store) Append(id string, in AppendInput, device string) (Message, Conversation, bool, error) {
	if !ValidID(id) {
		return Message{}, Conversation{}, false, ErrNotFound
	}
	if err := checkDevice(device); err != nil {
		return Message{}, Conversation{}, false, err
	}
	if in.MediaJobs == nil {
		in.MediaJobs = []MediaJob{}
	}
	if err := validateAppend(in); err != nil {
		return Message{}, Conversation{}, false, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	c, err := s.lookup(id)
	if err != nil {
		return Message{}, Conversation{}, false, err
	}
	if idx, ok := c.byClient[in.ClientMessageID]; ok {
		m := c.msgs[idx]
		if !sameMessage(m, in) {
			return Message{}, c.meta, false, ErrIdempotencyConflict
		}
		m.MediaJobs = cloneJobs(m.MediaJobs)
		return m, c.meta, true, nil
	}
	if len(c.msgs) >= MaxMessagesPerConversation {
		return Message{}, c.meta, false, ErrLimit
	}
	content := in.Content
	ev := event{V: logVersion, Rev: c.meta.Revision + 1, Type: "message", At: s.clock(), Device: device,
		Seq: c.meta.LastSeq + 1, ClientMessageID: in.ClientMessageID, Role: in.Role,
		Content: &content, MediaJobs: cloneJobs(in.MediaJobs)}
	if err := s.writeEvent(c, ev, false); err != nil {
		return Message{}, Conversation{}, false, err
	}
	m := c.msgs[len(c.msgs)-1]
	m.MediaJobs = cloneJobs(m.MediaJobs)
	return m, c.meta, false, nil
}

// SetTitle renames a conversation if baseRevision is its current revision;
// otherwise it returns ErrRevisionConflict with the current metadata, so the
// client can show the newer state instead of overwriting it.
func (s *Store) SetTitle(id, title string, baseRevision int64, device string) (Conversation, error) {
	if !ValidID(id) {
		return Conversation{}, ErrNotFound
	}
	if err := checkDevice(device); err != nil {
		return Conversation{}, err
	}
	if baseRevision < 1 {
		return Conversation{}, invalid("base_revision", "required")
	}
	if err := validateTitle(title); err != nil {
		return Conversation{}, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	c, err := s.lookup(id)
	if err != nil {
		return Conversation{}, err
	}
	if baseRevision != c.meta.Revision {
		return c.meta, ErrRevisionConflict
	}
	ev := event{V: logVersion, Rev: c.meta.Revision + 1, Type: "title", At: s.clock(), Device: device, Title: &title}
	if err := s.writeEvent(c, ev, false); err != nil {
		return Conversation{}, err
	}
	return c.meta, nil
}

// Delete removes a conversation and all its messages. The tombstone is made
// durable first; purged reports whether the log file is already gone (if not,
// the next Open removes it). Deleting a deleted conversation is a no-op with
// alreadyDeleted=true. An unavailable conversation can be deleted.
func (s *Store) Delete(id, device string) (purged, alreadyDeleted bool, err error) {
	if !ValidID(id) {
		return false, false, ErrNotFound
	}
	if err := checkDevice(device); err != nil {
		return false, false, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, deleted := s.tombs[id]; deleted {
		return true, true, nil
	}
	if _, ok := s.convs[id]; !ok {
		return false, false, ErrNotFound
	}
	if s.tombBroken != nil {
		return false, false, ErrUnavailable
	}
	at := s.clock()
	line, err := encodeLine(tombstone{ID: id, At: at, Device: device})
	if err != nil {
		return false, false, err
	}
	tpath := filepath.Join(s.dir, tombstoneFile)
	_, statErr := os.Stat(tpath)
	if err := s.appendLine(tpath, line, errors.Is(statErr, os.ErrNotExist)); err != nil {
		if errors.Is(err, errPoisoned) {
			s.tombBroken = err
		}
		return false, false, err
	}
	s.tombs[id] = at
	delete(s.convs, id)
	if err := s.inject("remove"); err != nil {
		return false, false, nil
	}
	if err := os.Remove(s.path(id)); err != nil && !errors.Is(err, os.ErrNotExist) {
		return false, false, nil
	}
	return true, false, nil
}
