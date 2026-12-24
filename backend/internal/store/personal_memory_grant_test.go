package store

import (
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
			if !st.WhilePersonalMemoryGranted("d", "old", func() {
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
			if st.WhilePersonalMemoryGranted("d", "old", func() { t.Error("used after access ended") }) {
				t.Fatal("still granted")
			}
		})
	}
}
