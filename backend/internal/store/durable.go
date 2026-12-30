package store

// What the device store says is done, is on the disk: a grant taken away, a device unpaired
// and a memory write begun must also be so after a power cut (U2-M1g, activation stop 5).
//
//   - The new content is written to a file of its own and flushed, and only then takes the
//     store's name. A power cut leaves the old store or the new one, never half of one.
//   - Unix: the directory is flushed after that, so the new one is the one that is found.
//   - Windows: the name is given with MOVEFILE_WRITE_THROUGH, which answers when the move is
//     on the disk. No test here cuts the power: that is for the rig, not a claim.

import (
	"errors"
	"os"
	"path/filepath"
)

// disk is how the store reaches it, so that a test can see each step and let it fail.
type disk struct {
	flush    func(*os.File) error
	replace  func(from, to string) error
	flushDir func(dir string) error
}

func realDisk() disk {
	return disk{flush: (*os.File).Sync, replace: replaceFile, flushDir: flushDirectory}
}

// write makes b the content of path. replaced means that it has the name already, also when
// err says that it is not certain to keep it.
func (d disk) write(path string, b []byte) (replaced bool, err error) {
	tmp := path + ".tmp"
	f, err := os.OpenFile(tmp, os.O_WRONLY|os.O_CREATE|os.O_TRUNC, 0o600)
	if err != nil {
		return false, err
	}
	_, err = f.Write(b)
	if err == nil {
		err = d.flush(f)
	}
	if closed := f.Close(); err == nil {
		err = closed
	}
	if err != nil {
		return false, err
	}
	if err := d.replace(tmp, path); err != nil {
		return false, err
	}
	return true, d.flushDir(filepath.Dir(path))
}

// writeLocked puts the store on the disk. If that is not certain, the caller takes its change
// back, so what was there before is put back too: a grant that was refused with an error must
// not be there after a restart.
func (s *Store) writeLocked(b []byte) error {
	replaced, err := s.disk.write(s.path, b)
	if err == nil {
		s.onDisk = b
		return nil
	}
	if replaced && s.onDisk != nil {
		if _, undone := s.disk.write(s.path, s.onDisk); undone != nil {
			err = errors.Join(err, undone)
		}
	}
	return err
}
