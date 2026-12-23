package store

// PersonalMemoryGrant is the fixed per-device grant for personal memory in
// chat (U2-M1, #2655): default deny, granted only by an explicit operator
// action, like the conversations grant (O1, #2541). It is independent of the
// other grants: a device that may read conversations may not read memory.
const PersonalMemoryGrant = "personal_memory"

// SetPersonalMemoryGrant atomically adds or removes the personal memory grant
// on one paired device. Same contract as SetConversationsGrant.
func (s *Store) SetPersonalMemoryGrant(deviceID string, enabled bool) (Device, bool, bool, error) {
	return s.setFixedGrant(deviceID, PersonalMemoryGrant, enabled)
}
