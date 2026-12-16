//go:build !unix && !windows

package conversations

import (
	"errors"
	"io"
)

// lockExclusive fails closed where this package has no exclusive lock.
func lockExclusive(string) (io.Closer, error) {
	return nil, errors.New("exclusive ownership of the store is not supported on this platform")
}
