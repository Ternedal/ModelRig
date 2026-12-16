package conversations

// One writer per store directory (ChatGPT P2.2 on #2603).
//
// Between processes: two backends on the same directory (same
// MODELRIG_CONVERSATIONS_DIR, different ports) would each keep their own index
// and turn claims and assign the same rev and seq. So Open takes an exclusive
// OS lock before anything in the directory is read or changed: flock on the
// directory itself on Unix (no lock file to delete), and on Windows
// <dir>/.owner.lock opened with no sharing (it cannot be replaced or deleted
// while it is held). Another process gets
// ErrStoreInUse. The OS ends the lock with the process, a hard kill included,
// so no stale file keeps the store closed.
//
// Within one process: at most one Store is active per directory. A newer Open
// of the same directory takes over and retires the older instance, which
// fails every later call (closed); it never shares or diverges from the new
// one's state. Close retires a store and, if it is the active one, releases
// the OS lock, so the directory can be reopened or removed. The backend opens
// the store once, in main.

import (
	"errors"
	"fmt"
	"io"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
)

// ErrStoreInUse means another process owns the conversation store directory.
var ErrStoreInUse = errors.New("conversation store directory is in use by another process")

var errStoreClosed = fmt.Errorf("%w: store closed", ErrUnavailable)

// ownerLockFile is the Windows lock file; on Unix the directory is the lock.
const ownerLockFile = ".owner.lock"

type ownership struct {
	lock   io.Closer
	active *Store
}

var owned = struct {
	sync.Mutex
	dirs map[string]*ownership
}{dirs: map[string]*ownership{}}

func ownerKey(abs string) string {
	key := filepath.Clean(abs)
	if runtime.GOOS == "windows" {
		key = strings.ToLower(key)
	}
	return key
}

// claimOwnership makes s the only active store for dir in the only process
// that may use dir.
func claimOwnership(s *Store, dir string) error {
	abs, err := filepath.Abs(dir)
	if err != nil {
		return err
	}
	key := ownerKey(abs)
	owned.Lock()
	defer owned.Unlock()
	if o, ok := owned.dirs[key]; ok {
		if old := o.active; old != nil && old != s {
			old.retire() // waits for its call in progress, then fails the rest
		}
		o.active = s
		s.ownerKey = key
		return nil
	}
	lock, err := lockExclusive(abs)
	if err != nil {
		if errors.Is(err, ErrStoreInUse) {
			return err
		}
		return fmt.Errorf("conversation store lock: %w", err)
	}
	owned.dirs[key] = &ownership{lock: lock, active: s}
	s.ownerKey = key
	return nil
}

// Close retires the store: every later call fails with ErrUnavailable. If it
// is the directory's active store, the OS lock is released too. Closing twice,
// or closing a store a newer Open took over, is harmless.
func (s *Store) Close() error {
	owned.Lock()
	defer owned.Unlock()
	s.retire()
	o, ok := owned.dirs[s.ownerKey]
	if !ok || o.active != s {
		return nil
	}
	delete(owned.dirs, s.ownerKey)
	return o.lock.Close()
}

func (s *Store) retire() {
	s.mu.Lock()
	s.closed = true
	s.mu.Unlock()
}
