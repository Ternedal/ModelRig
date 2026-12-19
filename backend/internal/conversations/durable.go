package conversations

// Durable file operations.
//
// Guarantee, stated exactly (docs/system/UNIFIED_U1_CONVERSATION_AUTHORITY.md §3):
//
//   - Process crash, every platform: an acknowledged event is on disk in full,
//     because it is written in one call and the file is fsynced before the
//     reply. A failed write is rolled back and the rollback itself fsynced; if
//     that is impossible the log is poisoned and never written again.
//   - Power loss, Linux: as above, and the directory is fsynced after a file
//     is created or removed, so the entry survives too. A failed directory
//     fsync fails the operation.
//   - Power loss, Windows: Go cannot fsync a directory handle on Windows, so
//     the durability of a newly created or removed file's directory entry
//     rests on NTFS metadata journaling. That is NOT qualified by any test
//     here; it is an open item for the physical rig, not a claim.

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
)

// maxTombstoneLineBytes is a generous ceiling for one encoded tombstone
// (id, RFC 3339 time, device id): about 120 bytes in practice.
const maxTombstoneLineBytes = 512

// errPoisoned marks a failed write whose effect could not be undone durably.
var errPoisoned = errors.New("log could not be restored after a failed write")

// syncDirectory fsyncs dir where the OS allows it (see the file comment).
// SyncDirectory makes a rename or create in dir durable, as the store does
// for its own files (a no-op on Windows, where the store relies on the file's
// own sync). Used by the rig's held tool cards (U1-S2b-2).
func SyncDirectory(dir string) error { return syncDirectory(dir) }

func syncDirectory(dir string) error {
	if runtime.GOOS == "windows" {
		return nil
	}
	d, err := os.Open(dir)
	if err != nil {
		return err
	}
	serr := d.Sync()
	if cerr := d.Close(); serr == nil {
		serr = cerr
	}
	return serr
}

// logRead is a log file split into complete lines and a trailing remainder
// without a newline. Reading never changes the file.
type logRead struct {
	lines [][]byte
	tail  []byte
	// complete is the byte length of the complete lines.
	complete int64
}

func readLog(path string) (logRead, error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return logRead{}, err
	}
	cut := bytes.LastIndexByte(b, '\n') + 1
	lr := logRead{tail: b[cut:], complete: int64(cut)}
	if cut > 0 {
		lr.lines = bytes.Split(b[:cut-1], []byte{'\n'})
	}
	return lr, nil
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

type tailKind int

const (
	tailNone     tailKind = iota
	tailTorn              // a strict prefix of a JSON value: an interrupted write
	tailComplete          // a whole value without its newline: ambiguous
	tailGarbage           // anything else: corruption
)

func classifyTail(tail []byte, v any) tailKind {
	if len(tail) == 0 {
		return tailNone
	}
	err := decodeStrict(tail, v)
	switch {
	case err == nil:
		return tailComplete
	case errors.Is(err, io.ErrUnexpectedEOF):
		return tailTorn
	default:
		return tailGarbage
	}
}

func (s *Store) inject(op string) error {
	if s.fault != nil {
		return s.fault(op)
	}
	return nil
}

// syncPath fsyncs an existing file by path.
func (s *Store) syncPath(path string) error {
	f, err := os.OpenFile(path, os.O_WRONLY, 0)
	if err != nil {
		return err
	}
	serr := s.fileSync(f)
	if cerr := f.Close(); serr == nil {
		serr = cerr
	}
	return serr
}

// appendLine durably appends one line: write, fsync, and for a new file also
// fsync the directory. On any failure it undoes the write durably; if the undo
// fails too it returns errPoisoned and the caller must stop writing that file.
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
		werr = s.fileSync(f)
	}
	if cerr := f.Close(); werr == nil {
		werr = cerr
	}
	if werr == nil && create {
		werr = s.dirSync(s.dir)
	}
	if werr == nil {
		return nil
	}
	if create {
		return s.undoCreate(path, werr)
	}
	return s.undoAppend(path, prev, werr)
}

func (s *Store) undoCreate(path string, cause error) error {
	if err := s.inject("remove"); err != nil {
		return errors.Join(cause, errPoisoned, err)
	}
	if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
		return errors.Join(cause, errPoisoned, err)
	}
	if err := s.dirSync(s.dir); err != nil {
		return errors.Join(cause, errPoisoned, err)
	}
	return cause
}

func (s *Store) undoAppend(path string, prev int64, cause error) error {
	if err := s.inject("truncate"); err != nil {
		return errors.Join(cause, errPoisoned, err)
	}
	if err := os.Truncate(path, prev); err != nil {
		return errors.Join(cause, errPoisoned, err)
	}
	if err := s.syncPath(path); err != nil {
		return errors.Join(cause, errPoisoned, err)
	}
	return cause
}

// purge removes a deleted conversation's log and makes the removal durable.
// It reports true only when the file is gone and the directory synced.
func (s *Store) purge(id string) bool {
	path := s.path(id)
	if _, err := os.Stat(path); err == nil {
		if s.inject("remove") != nil {
			return false
		}
		if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
			return false
		}
	} else if !errors.Is(err, os.ErrNotExist) {
		return false
	}
	return s.dirSync(s.dir) == nil
}

// The tombstone list is encoded with "id" first (tombstone field order), so
// even a damaged last line usually still names the conversation it deletes.
var tombIDPrefix = regexp.MustCompile(`^\{"id":"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"`)

// loadTombstones reads the delete list conservatively: an ambiguous ending
// never undoes a delete. A last line without its newline is honoured as a
// delete if it names a conversation, and the list is then rewritten cleanly;
// if it names none, the store refuses to open, because any id could be the
// deleted one.
func (s *Store) loadTombstones() error {
	path := filepath.Join(s.dir, tombstoneFile)
	_ = os.Remove(path + ".tmp") // a rewrite that never completed; never authoritative
	// The list holds at most maxIDs lines of about 120 bytes. A file far
	// beyond that was not written by this store; do not read it into memory.
	// A size that cannot be read is not "small enough": refuse (review
	// 6350085093, non-blocking note).
	size, err := s.statSize(path)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return fmt.Errorf("tombstones: size unreadable: %w", err)
	}
	if size > int64(s.maxIDs)*maxTombstoneLineBytes {
		return fmt.Errorf("tombstones: %d bytes exceeds the bound for %d ids", size, s.maxIDs)
	}
	lr, err := readLog(path)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return fmt.Errorf("tombstones: %w", err)
	}
	var all []tombstone
	for i, line := range lr.lines {
		var t tombstone
		if err := decodeStrict(line, &t); err != nil || !ValidID(t.ID) || t.At.IsZero() {
			return fmt.Errorf("tombstones line %d unreadable", i+1)
		}
		all = append(all, t)
	}
	if len(lr.tail) > 0 {
		var t tombstone
		kind := classifyTail(lr.tail, &t)
		if kind != tailComplete || !ValidID(t.ID) || t.At.IsZero() {
			m := tombIDPrefix.FindSubmatch(lr.tail)
			if m == nil {
				return errors.New("tombstones: last line damaged and names no conversation; refusing to guess which delete it was")
			}
			t = tombstone{ID: string(m[1]), Device: "recovered"}
			if st, err := os.Stat(path); err == nil {
				t.At = st.ModTime().UTC()
			}
			if t.At.IsZero() {
				t.At = s.clock()
			}
		}
		all = append(all, t)
		if err := s.rewriteTombstones(all); err != nil {
			return fmt.Errorf("tombstones: repair: %w", err)
		}
	}
	for _, t := range all {
		if _, dup := s.tombs[t.ID]; !dup { // a duplicate deletes nothing new
			s.tombs[t.ID] = t.At
		}
	}
	return nil
}

// rewriteTombstones replaces the list atomically: temp file, fsync, rename,
// directory fsync.
func (s *Store) rewriteTombstones(all []tombstone) error {
	path := filepath.Join(s.dir, tombstoneFile)
	tmp := path + ".tmp"
	var buf bytes.Buffer
	for _, t := range all {
		line, err := encodeLine(t)
		if err != nil {
			return err
		}
		buf.Write(line)
	}
	f, err := os.OpenFile(tmp, os.O_WRONLY|os.O_CREATE|os.O_TRUNC, 0o600)
	if err != nil {
		return err
	}
	_, werr := f.Write(buf.Bytes())
	if werr == nil {
		werr = s.fileSync(f)
	}
	if cerr := f.Close(); werr == nil {
		werr = cerr
	}
	if werr == nil {
		werr = os.Rename(tmp, path)
	}
	if werr == nil {
		werr = s.dirSync(s.dir)
	}
	if werr != nil {
		_ = os.Remove(tmp)
	}
	return werr
}

// loadConversation replays one log without changing it, then recovers only a
// torn tail behind a fully valid prefix. It returns (nil, nil) for a log with
// no complete event (a create that never became durable), which is removed.
func (s *Store) loadConversation(id, path string, size int64) *conv {
	if size > s.maxConvBytes {
		return brokenConv(id, errors.New("log exceeds the per-conversation budget; not read"))
	}
	if s.total+size > s.maxStoreBytes {
		return brokenConv(id, errors.New("store budget exceeded at start; not read"))
	}
	lr, err := readLog(path)
	if err != nil {
		return brokenConv(id, err)
	}
	c := newConv(id)
	for i, line := range lr.lines {
		var ev event
		if err := decodeStrict(line, &ev); err != nil {
			return brokenConv(id, fmt.Errorf("line %d: %w", i+1, err))
		}
		if err := c.apply(ev); err != nil {
			return brokenConv(id, fmt.Errorf("line %d: %w", i+1, err))
		}
	}
	switch classifyTail(lr.tail, &event{}) {
	case tailNone:
	case tailTorn:
		// The whole prefix is valid, so the tail is an interrupted write.
		if err := os.Truncate(path, lr.complete); err != nil {
			return brokenConv(id, fmt.Errorf("cut torn tail: %w", err))
		}
		if err := s.syncPath(path); err != nil {
			return brokenConv(id, fmt.Errorf("sync after cutting torn tail: %w", err))
		}
	default:
		// A whole event without newline, or garbage: not an interrupted write
		// of ours. Do not guess; leave every byte as it is.
		return brokenConv(id, errors.New("last line is not an interrupted write"))
	}
	if c.meta.Revision == 0 {
		if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
			return brokenConv(id, err)
		}
		if err := s.dirSync(s.dir); err != nil {
			return brokenConv(id, err)
		}
		return nil
	}
	c.size = lr.complete
	return c
}

func encodeLine(v any) ([]byte, error) {
	b, err := json.Marshal(v)
	if err != nil {
		return nil, err
	}
	return append(b, '\n'), nil
}
