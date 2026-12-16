package conversations

// One writer per store directory (ChatGPT P2.2 on #2603). Two processes on the
// same directory (same MODELRIG_CONVERSATIONS_DIR, different ports) would each
// keep their own index and turn claims, assign the same rev and seq, and could
// make a log unreadable after a restart. So the first Open in a process takes
// an exclusive OS lock on <dir>/.owner.lock before anything in the directory is
// read or changed, and keeps it for the life of the process. Another process
// that opens the directory is refused with ErrStoreInUse.
//
// The lock is the operating system's, so it ends with the process however the
// process ends, a crash or a kill included: flock on Unix, a handle opened
// without sharing on Windows. No stale lock file can keep the store closed.
//
// Within one process, Open may be called again for the same directory (a test
// reopening to simulate a restart); it reuses the process's ownership. The
// backend opens the store once, in main.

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

const ownerLockFile = ".owner.lock"

var owned = struct {
	sync.Mutex
	dirs map[string]io.Closer
}{dirs: map[string]io.Closer{}}

// claimOwnership makes this process the only one that may use dir.
func claimOwnership(dir string) error {
	abs, err := filepath.Abs(dir)
	if err != nil {
		return err
	}
	key := filepath.Clean(abs)
	if runtime.GOOS == "windows" {
		key = strings.ToLower(key)
	}
	owned.Lock()
	defer owned.Unlock()
	if _, ok := owned.dirs[key]; ok {
		return nil
	}
	lock, err := lockExclusive(filepath.Join(abs, ownerLockFile))
	if err != nil {
		if errors.Is(err, ErrStoreInUse) {
			return err
		}
		return fmt.Errorf("conversation store lock: %w", err)
	}
	owned.dirs[key] = lock // held until the process ends
	return nil
}
