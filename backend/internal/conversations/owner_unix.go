//go:build unix

package conversations

import (
	"errors"
	"fmt"
	"io"
	"os"
	"syscall"
)

// lockExclusive takes a non-blocking flock on the store directory itself, so
// there is no lock file that could be deleted and recreated under a running
// owner. The lock belongs to the open file description and ends when the
// process ends.
func lockExclusive(dir string) (io.Closer, error) {
	f, err := os.Open(dir)
	if err != nil {
		return nil, err
	}
	if err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		_ = f.Close()
		if errors.Is(err, syscall.EWOULDBLOCK) {
			return nil, ErrStoreInUse
		}
		return nil, fmt.Errorf("flock: %w", err)
	}
	return f, nil
}
