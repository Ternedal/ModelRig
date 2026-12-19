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
//     memory, so a reply is never sent for an event that is not on disk;
//   - deletes are recorded in <dir>/tombstones.jsonl (fsynced) before the log is
//     removed, so an offline device that replays an old message cannot bring a
//     deleted conversation back.
//
// Recovery never guesses (durable.go): a log is read and validated without
// being changed; only a torn tail behind a fully valid prefix is cut. Anything
// else marks that conversation unavailable with every byte left as it is. The
// delete list is recovered so that an ambiguous ending never undoes a delete.
//
// Byte budgets bound disk, the replay at start and memory (model.go).
//
// Authorization is not decided here. The HTTP layer admits paired devices of
// this installation and records which device wrote each event (provenance).
package conversations

import (
	"errors"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	tombstoneFile = "tombstones.jsonl"
	logSuffix     = ".jsonl"
)

// Store is the conversation authority for one installation.
type Store struct {
	mu    sync.Mutex
	dir   string
	now   func() time.Time
	convs map[string]*conv
	tombs map[string]time.Time
	// total is the bytes of every conversation log still on disk: live ones
	// and deleted ones whose removal has not succeeded yet (unpurged), so a
	// failed purge never frees budget it has not freed on disk.
	total    int64
	unpurged map[string]int64
	// untrusted is set when the budget may not match the disk: a write whose
	// undo failed left bytes behind, or a size could not be read. Every
	// write then first recounts from disk (reconcile) and is refused while
	// that is impossible.
	untrusted bool
	// Budgets, from the Max* constants; lowered only by in-package tests.
	maxConvBytes, maxStoreBytes, maxPageBytes int64
	maxIDs                                    int
	// tombBroken is set when a failed tombstone write could not be undone;
	// deletes then refuse until the store is reopened.
	tombBroken error
	// closed is set by Close, or when a newer Open of the same directory in
	// this process took over (owner.go): every call then fails closed.
	closed   bool
	ownerKey string
	// turns counts chat turns in progress (BeginTurn); closing refuses new
	// ones while Close waits for these to end (idle).
	turns   int
	closing bool
	idle    *sync.Cond

	// Seams. fileSync and dirSync are the only ways this package fsyncs, so a
	// test that observes them observes every durability step. fault injects a
	// failure at "write", "truncate" or "remove".
	fileSync func(*os.File) error
	dirSync  func(string) error
	fault    func(op string) error
	statSize func(path string) (int64, error)
}

func statFileSize(path string) (int64, error) {
	st, err := os.Stat(path)
	if err != nil {
		return 0, err
	}
	return st.Size(), nil
}

// ensureDir creates dir and any missing parents and then fsyncs the whole
// ancestor chain, from dir up to the file-system root, deepest first, every
// time the store opens (Codex 4928730802; ChatGPT 6351965835 and 6352733992).
// Whether an existing ancestor's entry is already durable cannot be known: a
// previous run may have created it and stopped before syncing, with the
// directories still in the page cache. The root is the only boundary that is
// durable by construction, so the chain is synced up to it, a handful of
// fsyncs at start. Any failure fails Open. On Windows dirSync is a no-op (see
// durable.go): not qualified there.
func (s *Store) ensureDir(dir string) error {
	abs, err := filepath.Abs(dir)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(abs, 0o700); err != nil {
		return err
	}
	for p := abs; ; p = filepath.Dir(p) {
		if err := s.dirSync(p); err != nil {
			return fmt.Errorf("sync %s: %w", p, err)
		}
		if filepath.Dir(p) == p {
			return nil
		}
	}
}

// Open loads (or creates) the store in dir.
func Open(dir string) (*Store, error) {
	return openWith(dir, nil)
}

func openWith(dir string, setup func(*Store)) (*Store, error) {
	if strings.TrimSpace(dir) == "" {
		return nil, errors.New("conversation store directory is empty")
	}
	s := &Store{
		dir:      dir,
		now:      time.Now,
		convs:    map[string]*conv{},
		tombs:    map[string]time.Time{},
		unpurged: map[string]int64{},
		fileSync: (*os.File).Sync,
		dirSync:  syncDirectory,
		statSize: statFileSize,

		maxConvBytes:  MaxConversationBytes,
		maxStoreBytes: MaxStoreBytes,
		maxPageBytes:  MaxPageBytes,
		maxIDs:        MaxConversationIDs,
	}
	s.idle = sync.NewCond(&s.mu)
	if setup != nil {
		setup(s)
	}
	if err := s.ensureDir(dir); err != nil {
		return nil, fmt.Errorf("conversation store directory: %w", err)
	}
	// Before anything in the directory is read or changed (owner.go).
	if err := claimOwnership(s, dir); err != nil {
		return nil, err
	}
	opened := false
	defer func() {
		if !opened {
			_ = s.Close() // a store that failed to open owns nothing
		}
	}()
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
		if _, deleted := s.tombs[id]; deleted {
			// A delete whose tombstone is durable but whose log is not yet
			// gone: finish it. If that fails the id stays deleted (410), its
			// bytes stay in the budget, and the next DELETE or start retries.
			if !s.purge(id) {
				size, err := s.statSize(s.path(id))
				if err != nil {
					s.untrusted = true
				}
				s.unpurged[id] = size
				s.total += size
			}
			continue
		}
		size, err := s.statSize(s.path(id))
		if err != nil {
			s.convs[id] = brokenConv(id, err)
			s.untrusted = true
			continue
		}
		c := s.loadConversation(id, s.path(id), size)
		if c == nil {
			continue
		}
		if c.broken != nil {
			c.size = size
		}
		s.total += c.size
		s.convs[id] = c
	}
	opened = true
	return s, nil
}

func (s *Store) path(id string) string { return filepath.Join(s.dir, id+logSuffix) }

func (s *Store) clock() time.Time { return s.now().UTC() }

// lookup returns the live conversation or the error that explains its absence.
// Callers hold s.mu.
func (s *Store) lookup(id string) (*conv, error) {
	if s.closed {
		return nil, errStoreClosed
	}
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
// rejects never reaches disk, a write over budget is refused, and state
// changes only after fsync. Callers hold s.mu.
func (s *Store) writeEvent(c *conv, ev event, create bool) error {
	return s.writeEvents(c, []event{ev}, create)
}

// writeEvents writes events that follow one another as one write and one
// sync: every event is checked in order before anything is written, the
// budgets are checked for all of them together, and the conversation commits
// all of them or none (U1-S2b-3: a voice turn's transcript and reply). A
// crash inside the write itself can still leave a valid prefix, as for any
// append; replay keeps it and cuts only a torn tail.
func (s *Store) writeEvents(c *conv, evs []event, create bool) error {
	probe := &conv{meta: c.meta, byClient: make(map[string]int, len(c.byClient)+len(evs))}
	for k, v := range c.byClient {
		probe.byClient[k] = v
	}
	var line []byte
	for _, ev := range evs {
		if err := probe.check(ev); err != nil {
			return err
		}
		probe.commitMeta(ev)
		b, err := encodeLine(ev)
		if err != nil {
			return err
		}
		line = append(line, b...)
	}
	if s.untrusted && !s.reconcile() {
		return ErrUnavailable
	}
	n := int64(len(line))
	if c.size+n > s.maxConvBytes {
		return ErrLimit
	}
	if s.total+n > s.maxStoreBytes {
		s.retryPurges()
		if s.total+n > s.maxStoreBytes {
			return ErrLimit
		}
	}
	if err := s.appendLine(s.path(c.meta.ID), line, create); err != nil {
		if errors.Is(err, errPoisoned) {
			c.broken = err
			c.meta.Unavailable = true
			// Bytes the failed undo left behind are not in the budget yet.
			s.untrusted = true
		}
		return err
	}
	for _, ev := range evs {
		c.commit(ev)
	}
	c.size += n
	s.total += n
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
	if s.closed {
		return Conversation{}, false, errStoreClosed
	}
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
	// Every id ever created is either live or tombstoned forever, so bounding
	// creations bounds the delete list too, while a delete always succeeds.
	if len(s.convs)+len(s.tombs) >= s.maxIDs {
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

// MessageByClientID returns the message a client id was recorded under, and
// whether there is one. It reads only; a turn uses it to tell a retried turn
// from a new one before any model call (U1-S2).
func (s *Store) MessageByClientID(id, clientMessageID string) (Message, bool, error) {
	if !ValidID(id) {
		return Message{}, false, ErrNotFound
	}
	if !ValidID(clientMessageID) {
		return Message{}, false, invalid("client_message_id", "must be a lowercase UUID")
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	c, err := s.lookup(id)
	if err != nil {
		return Message{}, false, err
	}
	idx, ok := c.byClient[clientMessageID]
	if !ok {
		return Message{}, false, nil
	}
	m := c.msgs[idx]
	m.MediaJobs = cloneJobs(m.MediaJobs)
	return m, true, nil
}

// listKey orders conversations most recently updated first, then by id.
// Unavailable conversations (no readable time) sort last.
func listKey(c Conversation) int64 {
	if c.UpdatedAt.IsZero() {
		return math.MinInt64
	}
	return c.UpdatedAt.UnixNano()
}

func listBefore(a, b Conversation) bool {
	ka, kb := listKey(a), listKey(b)
	if ka != kb {
		return ka > kb
	}
	return a.ID < b.ID
}

func listCursor(c Conversation) string { return strconv.FormatInt(listKey(c), 10) + "." + c.ID }

func parseListCursor(raw string) (Conversation, error) {
	key, id, ok := strings.Cut(raw, ".")
	if !ok || !ValidID(id) || key == "" || len(key) > 20 {
		return Conversation{}, invalid("cursor", "malformed")
	}
	n, err := strconv.ParseInt(key, 10, 64)
	if err != nil || strconv.FormatInt(n, 10) != key {
		return Conversation{}, invalid("cursor", "malformed")
	}
	c := Conversation{ID: id}
	if n != math.MinInt64 {
		c.UpdatedAt = time.Unix(0, n).UTC()
	}
	return c, nil
}

// List returns up to limit conversations after cursor (empty: from the
// start), most recently updated first, the cursor for the next page and
// whether more follow. Unavailable conversations are included and marked. A
// conversation updated while a client pages moves to the front; the client
// finds it on its next pass from the start.
func (s *Store) List(limit int, cursor string) ([]Conversation, string, bool, error) {
	if limit <= 0 || limit > MaxPageSize {
		limit = DefaultPageSize
	}
	var after *Conversation
	if cursor != "" {
		c, err := parseListCursor(cursor)
		if err != nil {
			return nil, "", false, err
		}
		after = &c
	}
	s.mu.Lock()
	if s.closed {
		s.mu.Unlock()
		return nil, "", false, errStoreClosed
	}
	all := make([]Conversation, 0, len(s.convs))
	for _, c := range s.convs {
		if after == nil || listBefore(*after, c.meta) {
			all = append(all, c.meta)
		}
	}
	s.mu.Unlock()
	sort.Slice(all, func(i, j int) bool { return listBefore(all[i], all[j]) })
	more := len(all) > limit
	if more {
		all = all[:limit]
	}
	next := ""
	if more {
		next = listCursor(all[len(all)-1])
	}
	return all, next, more, nil
}

// Messages returns messages with seq > afterSeq in rig order: at most limit,
// and at most MaxPageBytes of content (but always one, if any follows), plus
// whether more follow.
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
	page := []Message{}
	var bytes int64
	i := start
	for ; i < int64(len(c.msgs)) && len(page) < limit; i++ {
		m := c.msgs[i]
		if len(page) > 0 && bytes+int64(len(m.Content)) > s.maxPageBytes {
			break
		}
		bytes += int64(len(m.Content))
		m.MediaJobs = cloneJobs(m.MediaJobs)
		page = append(page, m)
	}
	return page, c.meta, i < int64(len(c.msgs)), nil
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

// AppendPair appends two messages as one write: both are recorded or neither
// is (U1-S2b-3). Each is idempotent on its client id as in Append: when both
// are already there unchanged they are returned; when only the first is there
// unchanged, the second is appended alone; any other mismatch is
// ErrIdempotencyConflict and writes nothing.
func (s *Store) AppendPair(id string, first, second AppendInput, device string) (Message, Message, error) {
	if !ValidID(id) {
		return Message{}, Message{}, ErrNotFound
	}
	if err := checkDevice(device); err != nil {
		return Message{}, Message{}, err
	}
	for _, in := range []*AppendInput{&first, &second} {
		if in.MediaJobs == nil {
			in.MediaJobs = []MediaJob{}
		}
		if err := validateAppend(*in); err != nil {
			return Message{}, Message{}, err
		}
	}
	if first.ClientMessageID == second.ClientMessageID {
		return Message{}, Message{}, invalid("client_message_id", "the two messages need different ids")
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	c, err := s.lookup(id)
	if err != nil {
		return Message{}, Message{}, err
	}
	i1, has1 := c.byClient[first.ClientMessageID]
	i2, has2 := c.byClient[second.ClientMessageID]
	if (has1 && !sameMessage(c.msgs[i1], first)) || (has2 && !sameMessage(c.msgs[i2], second)) || (has2 && !has1) {
		return Message{}, Message{}, ErrIdempotencyConflict
	}
	pick := func(i int) Message { m := c.msgs[i]; m.MediaJobs = cloneJobs(m.MediaJobs); return m }
	if has1 && has2 {
		return pick(i1), pick(i2), nil
	}
	ins := []AppendInput{first, second}
	if has1 {
		ins = ins[1:]
	}
	if len(c.msgs)+len(ins) > MaxMessagesPerConversation {
		return Message{}, Message{}, ErrLimit
	}
	at := s.clock()
	evs := make([]event, 0, len(ins))
	for i, in := range ins {
		content := in.Content
		evs = append(evs, event{V: logVersion, Rev: c.meta.Revision + 1 + int64(i), Type: "message", At: at, Device: device,
			Seq: c.meta.LastSeq + 1 + int64(i), ClientMessageID: in.ClientMessageID, Role: in.Role,
			Content: &content, MediaJobs: cloneJobs(in.MediaJobs)})
	}
	if err := s.writeEvents(c, evs, false); err != nil {
		return Message{}, Message{}, err
	}
	return pick(c.byClient[first.ClientMessageID]), pick(c.byClient[second.ClientMessageID]), nil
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
// durable first. purged reports whether the log is durably gone; when it is
// not, the conversation is still deleted for every device (410), and every
// later DELETE (and the next start) tries the removal again and reports the
// true state. alreadyDeleted is set for a conversation deleted before. An
// unavailable conversation can be deleted.
func (s *Store) Delete(id, device string) (purged, alreadyDeleted bool, err error) {
	if !ValidID(id) {
		return false, false, ErrNotFound
	}
	if err := checkDevice(device); err != nil {
		return false, false, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return false, false, errStoreClosed
	}
	if _, deleted := s.tombs[id]; deleted {
		return s.settlePurge(id), true, nil
	}
	c, ok := s.convs[id]
	if !ok {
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
	s.unpurged[id] = c.size
	return s.settlePurge(id), false, nil
}

// settlePurge tries to remove a deleted log and releases its bytes from the
// budget only when the removal is durable. Callers hold s.mu.
func (s *Store) settlePurge(id string) bool {
	if !s.purge(id) {
		return false
	}
	s.total -= s.unpurged[id]
	delete(s.unpurged, id)
	return true
}

// reconcile recounts the budget from the files on disk: every known log, live,
// unavailable or deleted-but-not-removed. It reports false, and leaves the
// store untrusted, if any size cannot be read. Callers hold s.mu.
func (s *Store) reconcile() bool {
	var total int64
	ok := true
	for id, c := range s.convs {
		size, err := s.statSize(s.path(id))
		switch {
		case err == nil:
			c.size = size
			total += size
		case errors.Is(err, os.ErrNotExist):
			c.size = 0
		default:
			ok = false
		}
	}
	for id := range s.unpurged {
		size, err := s.statSize(s.path(id))
		switch {
		case err == nil:
			s.unpurged[id] = size
			total += size
		case errors.Is(err, os.ErrNotExist):
			delete(s.unpurged, id)
		default:
			ok = false
		}
	}
	if ok {
		s.total = total
	}
	s.untrusted = !ok
	return ok
}

// retryPurges retries every unfinished removal; called before a write is
// refused for the store budget. Callers hold s.mu.
func (s *Store) retryPurges() {
	for id := range s.unpurged {
		s.settlePurge(id)
	}
}
