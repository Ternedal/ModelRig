package store

import (
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestPersonalMemoryGrantIsItsOwnAndDurable(t *testing.T) {
	path := filepath.Join(t.TempDir(), "state.json")
	st, err := Open(path)
	if err != nil {
		t.Fatal(err)
	}
	if err := st.AddDevice(Device{ID: "d", Grants: []string{ConversationsGrant}}); err != nil {
		t.Fatal(err)
	}
	if st.Devices()[0].HasGrant(PersonalMemoryGrant) {
		t.Fatal("another grant must not imply memory")
	}
	if _, found, changed, err := st.SetPersonalMemoryGrant("d", true); err != nil || !found || !changed {
		t.Fatalf("grant: %v %v %v", found, changed, err)
	}
	st, err = Open(path)
	if err != nil {
		t.Fatal(err)
	}
	if d := st.Devices()[0]; !d.HasGrant(PersonalMemoryGrant) || !d.HasGrant(ConversationsGrant) {
		t.Fatalf("after reopen: %v", d.Grants)
	}
	if _, _, changed, err := st.SetPersonalMemoryGrant("d", false); err != nil || !changed {
		t.Fatalf("revoke: %v %v", changed, err)
	}
	st, err = Open(path)
	if err != nil {
		t.Fatal(err)
	}
	if d := st.Devices()[0]; d.HasGrant(PersonalMemoryGrant) || !d.HasGrant(ConversationsGrant) {
		t.Fatalf("after revoke: %v", d.Grants)
	}
	if _, found, _, err := st.SetPersonalMemoryGrant("nope", true); found || err != nil {
		t.Fatalf("unknown device: %v %v", found, err)
	}
}

// Whatever ends a device's access waits for a use under way, and the next use is refused.
func TestEndingAccessWaitsForAUseOfMemory(t *testing.T) {
	ends := map[string]func(*Store) error{
		"revoke": func(st *Store) error { _, _, _, err := st.SetPersonalMemoryGrant("d", false); return err },
		"unpair": func(st *Store) error { _, err := st.DeleteDevice("d"); return err },
		"rotate": func(st *Store) error { _, _, err := st.RotateToken("d", "new"); return err },
	}
	for name, end := range ends {
		t.Run(name, func(t *testing.T) {
			st, err := Open(filepath.Join(t.TempDir(), "state.json"))
			if err != nil {
				t.Fatal(err)
			}
			if err := st.AddDevice(Device{ID: "d", TokenHash: "old", Grants: []string{PersonalMemoryGrant}}); err != nil {
				t.Fatal(err)
			}
			ended := make(chan error, 1)
			if !st.WhilePersonalMemoryGranted("d", "old", "t", func(done func()) {
				defer done()
				go func() { ended <- end(st) }()
				select {
				case <-ended:
					t.Error("access ended while memory was in use")
					ended <- nil
				case <-time.After(100 * time.Millisecond):
				}
			}) {
				t.Fatal("control: the granted device")
			}
			if err := <-ended; err != nil {
				t.Fatal(err)
			}
			if st.WhilePersonalMemoryGranted("d", "old", "u", func(func()) { t.Error("used after access ended") }) {
				t.Fatal("still granted")
			}
		})
	}
}

// A use lasts until it is said to have ended, not until fn returns. Until then no end of
// access succeeds, but a revocation and an unpairing have taken effect all the same.
func TestAnUnsettledUseOfMemoryIsNeverAnsweredWithSuccess(t *testing.T) {
	was := MemoryUseWait
	t.Cleanup(func() { MemoryUseWait = was })
	open := func(t *testing.T) (*Store, string, func()) {
		path := filepath.Join(t.TempDir(), "state.json")
		st, err := Open(path)
		if err != nil {
			t.Fatal(err)
		}
		MemoryUseWait = 30 * time.Millisecond
		for _, id := range []string{"d", "other"} {
			if err := st.AddDevice(Device{ID: id, TokenHash: "old-" + id, Grants: []string{PersonalMemoryGrant}}); err != nil {
				t.Fatal(err)
			}
		}
		var done func()
		if !st.WhilePersonalMemoryGranted("d", "old-d", "t1", func(ended func()) { done = ended }) {
			t.Fatal("control: the granted device")
		}
		return st, path, done
	}
	unsettled := func(t *testing.T, err error) {
		t.Helper()
		if !errors.Is(err, ErrMemoryUseUnsettled) {
			t.Fatalf("answered %v while a write may still be stored", err)
		}
	}
	t.Run("revoke", func(t *testing.T) {
		st, path, done := open(t)
		for range 2 { // asking again is not an answer either
			_, _, _, err := st.SetPersonalMemoryGrant("d", false)
			unsettled(t, err)
		}
		if again, _ := Open(path); again.PersonalMemoryGranted("d", "old-d") || st.PersonalMemoryGranted("d", "old-d") {
			t.Fatal("the grant must be gone at once, also on disk")
		}
		done()
		done() // saying it twice ends one use
		if _, found, changed, err := st.SetPersonalMemoryGrant("d", false); err != nil || !found || changed {
			t.Fatalf("settled: %v %v %v", found, changed, err)
		}
	})
	t.Run("unpair", func(t *testing.T) {
		st, path, done := open(t)
		for range 2 {
			_, err := st.DeleteDevice("d")
			unsettled(t, err)
		}
		if again, _ := Open(path); len(again.Devices()) != 1 {
			t.Fatal("the device must be gone at once, also on disk")
		}
		done()
		if ok, err := st.DeleteDevice("d"); ok || err != nil {
			t.Fatalf("settled: %v %v", ok, err)
		}
	})
	t.Run("rotate", func(t *testing.T) {
		st, _, done := open(t)
		_, ok, err := st.RotateToken("d", "new")
		unsettled(t, err)
		if ok || !st.PersonalMemoryGranted("d", "old-d") {
			t.Fatal("the caller never got the new token, so the old one must still work")
		}
		done()
		if _, ok, err := st.RotateToken("d", "new"); !ok || err != nil {
			t.Fatalf("settled: %v %v", ok, err)
		}
	})
	t.Run("two uses", func(t *testing.T) {
		st, _, first := open(t)
		var second func()
		st.WhilePersonalMemoryGranted("d", "old-d", "t2", func(ended func()) { second = ended })
		first()
		first()
		_, _, _, err := st.SetPersonalMemoryGrant("d", false)
		unsettled(t, err)
		second()
		if _, _, _, err := st.SetPersonalMemoryGrant("d", false); err != nil {
			t.Fatal(err)
		}
	})
	t.Run("a restart does not forget it", func(t *testing.T) {
		_, path, _ := open(t)
		st, err := Open(path)
		if err != nil {
			t.Fatal(err)
		}
		_, _, _, err = st.SetPersonalMemoryGrant("d", false)
		unsettled(t, err)
		if len(st.EarlierMemoryWrites("other")) != 0 {
			t.Fatal("another device's")
		}
		earlier := st.EarlierMemoryWrites("d")
		if len(earlier) != 1 || earlier["t1"] == nil || len(st.EarlierMemoryWrites("d")) != 0 {
			t.Fatalf("handed over once: %v", earlier)
		}
		_, err = st.DeleteDevice("d")
		unsettled(t, err)
		earlier["t1"]()
		if _, err := st.DeleteDevice("d"); err != nil {
			t.Fatal(err)
		}
		if again, _ := Open(path); len(again.EarlierMemoryWrites("d")) != 0 {
			t.Fatal("an ended write is forgotten on disk too")
		}
	})
	t.Run("one that could be forgotten does not begin", func(t *testing.T) {
		st, path, done := open(t)
		done()
		if err := os.Mkdir(path+".tmp", 0o700); err != nil {
			t.Fatal(err)
		}
		if st.WhilePersonalMemoryGranted("d", "old-d", "t9", func(func()) { t.Error("began") }) {
			t.Fatal("not on disk")
		}
		if err := os.Remove(path + ".tmp"); err != nil {
			t.Fatal(err)
		}
		if _, _, _, err := st.SetPersonalMemoryGrant("d", false); err != nil {
			t.Fatal(err)
		}
	})
	t.Run("nobody else waits", func(t *testing.T) {
		st, _, done := open(t)
		defer done()
		MemoryUseWait = time.Hour
		if _, _, _, err := st.SetPersonalMemoryGrant("other", false); err != nil {
			t.Fatal(err)
		}
		if _, _, _, err := st.SetConversationsGrant("d", true); err != nil {
			t.Fatal(err)
		}
		if ok, err := st.DeleteDevice("other"); !ok || err != nil {
			t.Fatal(ok, err)
		}
	})
}
