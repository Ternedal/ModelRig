package conversations

// One writer per store directory (ChatGPT P2.2 on #2603).
//
// Between processes: two backends on the same directory (same
// MODELRIG_CONVERSATIONS_DIR, different ports) would each keep their own index
// and turn claims and assign the same rev and seq. So Open takes an exclusive
// OS lock before anything in the directory is read or changed: flock on the
// directory itself on Unix (no lock file to delete), and on Windows
// <dir>/.owner.lock opened with no sharing (it cannot be replaced or deleted
// while it is held). The OS ends the lock with the process, a hard kill
// included, so no stale file keeps the store closed.
//
// Within one process: one open Store per directory. A second Open of a
// directory that is open, or still opening, is refused with ErrStoreInUse
// before it reads anything, so no second index, recovery or turn claim can
// exist next to the first (ChatGPT P2.2a/b on #2603). Close retires the store
// (every later call fails with ErrUnavailable) and releases the OS lock, so
// the directory can be opened again or removed. A store that fails to open
// closes itself. The backend opens the store once, in main; tests that
// simulate a restart close the store first, as a process exit would.

import (
	"errors"
	"fmt"
	"io"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
)

// ErrStoreInUse means the conversation store directory is already open: in
// another process, or by another Store in this one.
var ErrStoreInUse = errors.New("conversation store directory is already open")

var errStoreClosed = fmt.Errorf("%w: store closed", ErrUnavailable)

// ownerLockFile is the Windows lock file; on Unix the directory is the lock.
const ownerLockFile = ".owner.lock"

type ownership struct {
	lock  io.Closer
	store *Store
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

// claimOwnership makes s the only open store for dir, in the only process
// that may use dir.
func claimOwnership(s *Store, dir string) error {
	abs, err := filepath.Abs(dir)
	if err != nil {
		return err
	}
	key := ownerKey(abs)
	owned.Lock()
	defer owned.Unlock()
	if _, ok := owned.dirs[key]; ok {
		return fmt.Errorf("%w in this process", ErrStoreInUse)
	}
	lock, err := lockExclusive(abs)
	if err != nil {
		if errors.Is(err, ErrStoreInUse) {
			return fmt.Errorf("%w by another process", ErrStoreInUse)
		}
		return fmt.Errorf("conversation store lock: %w", err)
	}
	owned.dirs[key] = &ownership{lock: lock, store: s}
	s.ownerKey = key
	return nil
}

// BeginTurn marks a chat turn in progress on this store; the turn calls end
// when it is over (its reply recorded or abandoned). Close waits for every
// turn in progress, so ownership is never released in the middle of a model
// call (ChatGPT P2.2b on #2603). Refused once Close has begun.
func (s *Store) BeginTurn() (end func(), err error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed || s.closing {
		return nil, errStoreClosed
	}
	s.turns++
	var once sync.Once
	return func() {
		once.Do(func() {
			s.mu.Lock()
			s.turns--
			if s.turns == 0 {
				s.idle.Broadcast()
			}
			s.mu.Unlock()
		})
	}, nil
}

// Close refuses new turns, waits for the turns in progress to end (their
// writes still go through), then retires the store (every later call fails
// with ErrUnavailable) and releases the OS lock. The directory stays owned
// until Close returns. Closing twice is harmless. The backend never closes the
// store: it is held until the process ends.
func (s *Store) Close() error {
	s.mu.Lock()
	s.closing = true
	for s.turns > 0 {
		s.idle.Wait()
	}
	s.closed = true
	s.mu.Unlock()
	owned.Lock()
	defer owned.Unlock()
	o, ok := owned.dirs[s.ownerKey]
	if !ok || o.store != s {
		return nil
	}
	delete(owned.dirs, s.ownerKey)
	return o.lock.Close()
}
