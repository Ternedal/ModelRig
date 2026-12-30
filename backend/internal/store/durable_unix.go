//go:build !windows

package store

import "os"

func replaceFile(from, to string) error { return os.Rename(from, to) }

func flushDirectory(dir string) error {
	d, err := os.Open(dir)
	if err != nil {
		return err
	}
	err = d.Sync()
	if closed := d.Close(); err == nil {
		err = closed
	}
	return err
}
