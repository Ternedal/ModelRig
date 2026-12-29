package store

import (
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"time"
)

// ErrInUse means that another process has the device store.
var ErrInUse = errors.New("the device store is in use by another process")

// ErrTwoNames means that the store's file has more than one name.
var ErrTwoNames = errors.New("the device store has more than one name (a hard link); it must have one")

// OwnWait is how long a backend waits for the one before it to end.
var OwnWait = 10 * time.Second

// Own makes this process the only one that may use the device store at path, until the
// returned lock is closed or the process ends, however it ends. Two of them would each keep
// their own list and overwrite the other's: a grant taken away in one would come back with
// the next write of the other. Take it before Open, and hold it for as long as the store.
//
// The lock is a file beside the store, never removed: removing it would let two in.
func Own(path string) (io.Closer, error) {
	path, err := theFile(path)
	if err != nil {
		return nil, fmt.Errorf("device store: %w", err)
	}
	deadline := time.Now().Add(OwnWait)
	for {
		lock, err := lockFile(path + ".lock")
		if err == nil {
			// Looked at with the lock held: the backend before this one has written its last.
			if err := oneName(path); err != nil {
				_ = lock.Close()
				return nil, fmt.Errorf("device store: %w", err)
			}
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

// theFile follows links to the store's own name. The lock lies beside that, so that two names
// give one lock, and the store is written there, so that a write does not replace the link by
// a store of its own. Links among the folders do no harm: the lock is in the same one.
func theFile(path string) (string, error) {
	for range 40 {
		info, err := os.Lstat(path)
		if errors.Is(err, os.ErrNotExist) {
			return path, nil
		}
		if err != nil {
			return "", err
		}
		if info.Mode()&os.ModeSymlink == 0 {
			return path, nil
		}
		to, err := os.Readlink(path)
		if err != nil {
			return "", err
		}
		if !filepath.IsAbs(to) {
			// Not Join: it would take ".." away before a linked folder has been followed.
			to = filepath.Dir(path) + string(filepath.Separator) + to
		}
		path = to
	}
	return "", errors.New("the links to the store have no end")
}

// oneName refuses a store with a hard link: nothing says which name is the store's, and a
// write gives one of them a new file and leaves the other with the old one.
func oneName(path string) error {
	names, err := namesOf(path)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	if names > 1 {
		return ErrTwoNames
	}
	return nil
}
