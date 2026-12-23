package store

import (
	"path/filepath"
	"testing"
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
