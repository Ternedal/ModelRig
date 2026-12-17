package store

import (
	"path/filepath"
	"slices"
	"testing"
)

// O1 (#2541): the conversations grant is its own fixed grant, independent of
// agent4:read, persisted, idempotent and fail-closed.
func TestSetConversationsGrantAddRevokePersistAndIsIndependent(t *testing.T) {
	store := openAgent4GrantTestStore(t)

	device, found, changed, err := store.SetConversationsGrant("device-1", true)
	if err != nil || !found || !changed || !device.HasGrant(ConversationsGrant) {
		t.Fatalf("grant: found=%v changed=%v err=%v grants=%v", found, changed, err, device.Grants)
	}
	if device.HasGrant(agent4ReadGrant) || !device.HasGrant("other:read") {
		t.Fatalf("other grants touched: %v", device.Grants)
	}
	if _, _, changed, _ := store.SetConversationsGrant("device-1", true); changed {
		t.Fatal("granting twice must not change anything")
	}
	if _, _, _, err := store.SetAgent4ReadGrant("device-1", true); err != nil {
		t.Fatal(err)
	}

	reopened, err := Open(store.path)
	if err != nil {
		t.Fatalf("reopen: %v", err)
	}
	got := deviceByID(t, reopened, "device-1")
	if !got.HasGrant(ConversationsGrant) || !got.HasGrant(agent4ReadGrant) {
		t.Fatalf("not persisted: %v", got.Grants)
	}

	device, _, changed, err = reopened.SetConversationsGrant("device-1", false)
	if err != nil || !changed || device.HasGrant(ConversationsGrant) || !device.HasGrant(agent4ReadGrant) {
		t.Fatalf("revoke: changed=%v err=%v grants=%v", changed, err, device.Grants)
	}
	if !slices.Equal(device.Grants, []string{"other:read", agent4ReadGrant}) {
		t.Fatalf("revoke must remove only its own grant: %v", device.Grants)
	}
}

func TestSetConversationsGrantUnknownDeviceAndPersistenceFailure(t *testing.T) {
	store := openAgent4GrantTestStore(t)
	if _, found, changed, err := store.SetConversationsGrant("nope", true); found || changed || err != nil {
		t.Fatalf("unknown device: found=%v changed=%v err=%v", found, changed, err)
	}
	store.path = filepath.Join(t.TempDir(), "missing-parent", "state.json")
	_, found, changed, err := store.SetConversationsGrant("device-1", true)
	if err == nil || !found || changed {
		t.Fatalf("persistence failure must fail closed: found=%v changed=%v err=%v", found, changed, err)
	}
	if deviceByID(t, store, "device-1").HasGrant(ConversationsGrant) {
		t.Fatal("in-memory grant was not rolled back")
	}
}

// #2623 review P2.3: revocation is durable, both directions of a persistence
// failure roll back, and the two fixed grants are independent both ways.
func TestConversationsGrantRevokeIsDurableAndRollsBack(t *testing.T) {
	store := openAgent4GrantTestStore(t)
	if _, _, _, err := store.SetConversationsGrant("device-1", true); err != nil {
		t.Fatal(err)
	}
	if _, _, _, err := store.SetAgent4ReadGrant("device-1", true); err != nil {
		t.Fatal(err)
	}
	if _, _, changed, err := store.SetConversationsGrant("device-1", false); err != nil || !changed {
		t.Fatalf("revoke: changed=%v err=%v", changed, err)
	}
	reopened, err := Open(store.path)
	if err != nil {
		t.Fatal(err)
	}
	got := deviceByID(t, reopened, "device-1")
	if got.HasGrant(ConversationsGrant) || !got.HasGrant(agent4ReadGrant) {
		t.Fatalf("revocation not durable, or agent4 lost: %v", got.Grants)
	}

	// Revoking agent4:read leaves conversations; granting one never grants the other.
	if _, _, _, err := reopened.SetConversationsGrant("device-1", true); err != nil {
		t.Fatal(err)
	}
	if _, _, _, err := reopened.SetAgent4ReadGrant("device-1", false); err != nil {
		t.Fatal(err)
	}
	got = deviceByID(t, reopened, "device-1")
	if !got.HasGrant(ConversationsGrant) || got.HasGrant(agent4ReadGrant) {
		t.Fatalf("revoking agent4 touched conversations: %v", got.Grants)
	}

	// A revoke that cannot be persisted keeps the grant, in memory and on disk.
	good := reopened.path
	reopened.path = filepath.Join(t.TempDir(), "missing-parent", "state.json")
	_, found, changed, err := reopened.SetConversationsGrant("device-1", false)
	if err == nil || !found || changed {
		t.Fatalf("revoke persistence failure must fail closed: found=%v changed=%v err=%v", found, changed, err)
	}
	if !deviceByID(t, reopened, "device-1").HasGrant(ConversationsGrant) {
		t.Fatal("a failed revoke dropped the grant in memory")
	}
	onDisk, err := Open(good)
	if err != nil {
		t.Fatal(err)
	}
	if !deviceByID(t, onDisk, "device-1").HasGrant(ConversationsGrant) {
		t.Fatal("a failed revoke dropped the grant on disk")
	}
}

func TestOnlyAgent4ReadDoesNotGrantConversationsAndViceVersa(t *testing.T) {
	store := openAgent4GrantTestStore(t)
	device, _, _, _ := store.SetAgent4ReadGrant("device-1", true)
	if device.HasGrant(ConversationsGrant) {
		t.Fatal("agent4:read implied conversations")
	}
	if _, _, _, err := store.SetAgent4ReadGrant("device-1", false); err != nil {
		t.Fatal(err)
	}
	device, _, _, _ = store.SetConversationsGrant("device-1", true)
	if device.HasGrant(agent4ReadGrant) {
		t.Fatal("conversations implied agent4:read")
	}
}

// #2623 review 6394204663 P2.3: a failed change restores the exact grant list,
// in memory and on disk, unrelated grants included; a successful revoke keeps the
// others exactly; revoking twice is a no-op.
func TestConversationsGrantExactRollbackAndIdempotentRevoke(t *testing.T) {
	store := openAgent4GrantTestStore(t)
	if _, _, _, err := store.SetAgent4ReadGrant("device-1", true); err != nil {
		t.Fatal(err)
	}
	good := store.path
	for _, enable := range []bool{true, false} {
		if !enable {
			store.path = good
			if _, _, _, err := store.SetConversationsGrant("device-1", true); err != nil {
				t.Fatal(err)
			}
		}
		before := append([]string(nil), deviceByID(t, store, "device-1").Grants...)
		store.path = filepath.Join(t.TempDir(), "missing-parent", "state.json")
		if _, _, _, err := store.SetConversationsGrant("device-1", enable); err == nil {
			t.Fatalf("enable=%v: persistence failure not reported", enable)
		}
		if got := deviceByID(t, store, "device-1").Grants; !slices.Equal(got, before) {
			t.Fatalf("enable=%v: in memory %v, want exactly %v", enable, got, before)
		}
		onDisk, err := Open(good)
		if err != nil {
			t.Fatal(err)
		}
		if got := deviceByID(t, onDisk, "device-1").Grants; !slices.Equal(got, before) {
			t.Fatalf("enable=%v: on disk %v, want exactly %v", enable, got, before)
		}
	}

	store.path = good
	device, _, changed, err := store.SetConversationsGrant("device-1", false)
	if err != nil || !changed || !slices.Equal(device.Grants, []string{"other:read", agent4ReadGrant}) {
		t.Fatalf("revoke: changed=%v err=%v grants=%v", changed, err, device.Grants)
	}
	device, found, changed, err := store.SetConversationsGrant("device-1", false)
	if err != nil || !found || changed || !slices.Equal(device.Grants, []string{"other:read", agent4ReadGrant}) {
		t.Fatalf("second revoke must be a no-op: found=%v changed=%v err=%v grants=%v", found, changed, err, device.Grants)
	}
	reopened, err := Open(good)
	if err != nil {
		t.Fatal(err)
	}
	if got := deviceByID(t, reopened, "device-1").Grants; !slices.Equal(got, []string{"other:read", agent4ReadGrant}) {
		t.Fatalf("reopened: %v", got)
	}
}
