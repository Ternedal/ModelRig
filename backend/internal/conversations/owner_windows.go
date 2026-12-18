//go:build windows

package conversations

import (
	"errors"
	"io"
	"os"
	"path/filepath"
	"syscall"
)

// errorSharingViolation is ERROR_SHARING_VIOLATION.
const errorSharingViolation syscall.Errno = 32

// lockExclusive opens <dir>/.owner.lock with no sharing at all: while this
// handle is open no other process can open, replace or delete the file.
// Windows closes the handle when the process ends, however it ends.
func lockExclusive(dir string) (io.Closer, error) {
	path := filepath.Join(dir, ownerLockFile)
	p, err := syscall.UTF16PtrFromString(path)
	if err != nil {
		return nil, err
	}
	h, err := syscall.CreateFile(p, syscall.GENERIC_READ|syscall.GENERIC_WRITE, 0, nil,
		syscall.OPEN_ALWAYS, syscall.FILE_ATTRIBUTE_NORMAL, 0)
	if err != nil {
		if errors.Is(err, errorSharingViolation) {
			return nil, ErrStoreInUse
		}
		return nil, err
	}
	return os.NewFile(uintptr(h), path), nil
}
