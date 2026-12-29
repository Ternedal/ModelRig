package store

import (
	"bytes"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

func pairedStore(t *testing.T) (*Store, string) {
	t.Helper()
	path := filepath.Join(t.TempDir(), "devices.json")
	s, err := Open(path)
	if err != nil {
		t.Fatal(err)
	}
	if err := s.AddDevice(Device{ID: "phone", TokenHash: "hash"}); err != nil {
		t.Fatal(err)
	}
	return s, path
}

// What a caller is told is done has been flushed, given its name, and the name flushed.
func TestEveryChangeReachesTheDiskBeforeItIsDone(t *testing.T) {
	s, path := pairedStore(t)
	var steps []string
	real := s.disk
	s.disk = disk{
		flush: func(f *os.File) error {
			b, _ := os.ReadFile(f.Name())
			if len(b) == 0 || b[len(b)-1] != '}' {
				t.Error("flushed before all of it was written")
			}
			steps = append(steps, "flush "+filepath.Base(f.Name()))
			return real.flush(f)
		},
		replace: func(from, to string) error {
			steps = append(steps, "replace "+filepath.Base(to))
			return real.replace(from, to)
		},
		flushDir: func(dir string) error {
			if dir != filepath.Dir(path) {
				t.Errorf("flushed %s", dir)
			}
			steps = append(steps, "flush dir")
			return real.flushDir(dir)
		},
	}
	want := "flush devices.json.tmp, replace devices.json, flush dir"
	device := func() Device { return s.Devices()[0] }
	for _, change := range []struct {
		name string
		do   func() error
	}{
		{"pairing", func() error { return s.PutPairing(Pairing{Code: "1", ExpiresAt: time.Now().Add(time.Hour)}) }},
		{"grant", func() error { _, _, _, err := s.SetPersonalMemoryGrant("phone", true); return err }},
		{"memory write begun", func() error {
			begun := false
			s.WhilePersonalMemoryGranted(device(), "ticket", func(ended func()) {
				begun = strings.Join(steps, ", ") == want
				steps = nil
				ended()
			})
			if !begun {
				return errors.New("the write began before its ticket was on the disk")
			}
			return nil
		}},
		{"revoke", func() error { _, _, _, err := s.SetPersonalMemoryGrant("phone", false); return err }},
		{"rotate", func() error { _, _, err := s.RotateToken("phone", "other"); return err }},
		{"unpair", func() error { _, err := s.DeleteDevice("phone"); return err }},
	} {
		steps = nil
		if err := change.do(); err != nil {
			t.Fatalf("%s: %v", change.name, err)
		}
		if got := strings.Join(steps, ", "); got != want {
			t.Fatalf("%s: %s", change.name, got)
		}
	}
}

func TestTheRealDiskFlushes(t *testing.T) {
	if reflect.ValueOf(realDisk().flush).Pointer() != reflect.ValueOf((*os.File).Sync).Pointer() {
		t.Fatal("a file is not flushed with Sync")
	}
	s, _ := pairedStore(t)
	if reflect.ValueOf(s.disk.replace).Pointer() != reflect.ValueOf(replaceFile).Pointer() ||
		reflect.ValueOf(s.disk.flushDir).Pointer() != reflect.ValueOf(flushDirectory).Pointer() {
		t.Fatal("an opened store does not use the real disk")
	}
}

// A change that is not certain to be on the disk is refused, and is not there after a restart.
func TestAChangeThatIsNotCertainIsNotThereAfterARestart(t *testing.T) {
	broken := errors.New("broken disk")
	for step, breakIt := range map[string]func(*disk){
		"flush":     func(d *disk) { d.flush = func(*os.File) error { return broken } },
		"replace":   func(d *disk) { d.replace = func(string, string) error { return broken } },
		"flush dir": func(d *disk) { d.flushDir = func(string) error { return broken } },
	} {
		for _, granted := range []bool{true, false} { // is it given, or taken away
			s, path := pairedStore(t)
			if _, _, _, err := s.SetPersonalMemoryGrant("phone", !granted); err != nil {
				t.Fatal(err)
			}
			before, _ := os.ReadFile(path)
			breakIt(&s.disk)
			if _, _, _, err := s.SetPersonalMemoryGrant("phone", granted); !errors.Is(err, broken) {
				t.Fatalf("%s: a change that is not certain answered %v", step, err)
			}
			if s.Devices()[0].HasGrant(PersonalMemoryGrant) == granted {
				t.Fatalf("%s: the change is kept in memory", step)
			}
			after, _ := os.ReadFile(path)
			if !bytes.Equal(before, after) {
				t.Fatalf("%s: the store on the disk is another:\n%s", step, after)
			}
			again, err := Open(path)
			if err != nil || again.Devices()[0].HasGrant(PersonalMemoryGrant) == granted {
				t.Fatalf("%s: the refused change is there after a restart (%v)", step, err)
			}
			s.disk = realDisk()
			if _, _, _, err := s.SetPersonalMemoryGrant("phone", granted); err != nil {
				t.Fatalf("%s: and it can not be made when the disk is well: %v", step, err)
			}
		}
	}
}

// The power went while the new one was written: the old one is what there is.
func TestAHalfWrittenStoreIsNeverRead(t *testing.T) {
	_, path := pairedStore(t)
	if err := os.WriteFile(path+".tmp", []byte(`{"devices":[{"id":"str`), 0o600); err != nil {
		t.Fatal(err)
	}
	s, err := Open(path)
	if err != nil || len(s.Devices()) != 1 || s.Devices()[0].ID != "phone" {
		t.Fatalf("%v %v", s, err)
	}
	if err := s.AddDevice(Device{ID: "tablet"}); err != nil {
		t.Fatal(err)
	}
}
