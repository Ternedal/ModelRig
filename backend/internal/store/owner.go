package store

import (
	"errors"
	"fmt"
	"io"
	"time"
)

// ErrInUse means that another process has the device store.
var ErrInUse = errors.New("the device store is in use by another process")

// OwnWait is how long a backend waits for the one before it to end.
var OwnWait = 10 * time.Second

// Own makes this process the only one that may use the device store at path, until the
// returned lock is closed or the process ends, however it ends. Two of them would each keep
// their own list and overwrite the other's: a grant taken away in one would come back with
// the next write of the other. Take it before Open, and hold it for as long as the store.
//
// The lock is a file beside the store, never removed: removing it would let two in.
func Own(path string) (io.Closer, error) {
	deadline := time.Now().Add(OwnWait)
	for {
		lock, err := lockFile(path + ".lock")
		if err == nil {
			return lock, nil
		}
		if !errors.Is(err, ErrInUse) {
			return nil, fmt.Errorf("device store lock: %w", err)
		}
		if !time.Now().Before(deadline) {
			return nil, err
		}
		time.Sleep(50 * time.Millisecond)
	}
}
