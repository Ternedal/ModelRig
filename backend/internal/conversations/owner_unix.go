//go:build unix

package conversations

import (
	"errors"
	"fmt"
	"io"
	"os"
	"syscall"
)

// lockExclusive takes a non-blocking flock on path. The lock belongs to the
// open file description and ends when the process ends.
func lockExclusive(path string) (io.Closer, error) {
	f, err := os.OpenFile(path, os.O_RDWR|os.O_CREATE, 0o600)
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
