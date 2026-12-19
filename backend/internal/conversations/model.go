package conversations

// The pure part of the store: the wire/log model, input validation and the
// event state machine. Nothing in this file touches the file system.

import (
	"errors"
	"fmt"
	"regexp"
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
	// MaxConversationIDs bounds every id ever created, live or deleted. A
	// deleted id is remembered forever (never reused), so this is also the
	// bound on the delete list on disk and in memory (about 120 bytes per
	// line). When it is reached, creating fails (507) and deleting still
	// works; lifting it needs a new representation of deleted ids.
	MaxConversationIDs = 200000
	MaxPageSize        = 500
	DefaultPageSize    = 200

	// Byte budgets (review 6346586328 §4). They bound disk, the replay at
	// start and the memory the whole store holds, independent of counts.
	MaxConversationBytes = 64 << 20 // one log on disk
	MaxStoreBytes        = 1 << 30  // all logs together, also the RAM bound
	MaxPageBytes         = 8 << 20  // message content in one page (at least one message)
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
	size     int64 // bytes of the log on disk
	broken   error
}

func newConv(id string) *conv {
	return &conv{meta: Conversation{ID: id}, byClient: map[string]int{}}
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

// commitMeta advances only what check reads (revision, last seq, client ids),
// so a later event of the same write can be checked before anything commits.
func (c *conv) commitMeta(ev event) {
	if ev.Type == "message" {
		c.byClient[ev.ClientMessageID] = -1
		c.meta.LastSeq = ev.Seq
	}
	c.meta.Revision = ev.Rev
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

func checkDevice(device string) error {
	if !deviceRe.MatchString(device) {
		return invalid("device", "not an authenticated device")
	}
	return nil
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
