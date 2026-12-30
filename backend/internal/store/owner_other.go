//go:build !unix && !windows

package store

import (
	"errors"
	"io"
)

func lockFile(string) (io.Closer, error) {
	return nil, errors.New("the device store cannot be locked on this platform")
}

func namesOf(string) (uint64, error) {
	return 0, errors.New("the device store cannot be looked at on this platform")
}
