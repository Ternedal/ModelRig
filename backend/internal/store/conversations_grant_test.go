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
