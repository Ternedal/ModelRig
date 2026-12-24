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

// PersonalMemoryGranted reports whether this device, with this token, holds the
// personal memory grant now.
func (s *Store) PersonalMemoryGranted(deviceID, tokenHash string) bool {
	if deviceID == "" || tokenHash == "" {
		return false
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, d := range s.d.Devices {
		if d.ID == deviceID && d.TokenHash == tokenHash {
			return d.HasGrant(PersonalMemoryGrant)
		}
	}
	return false
}

// WhilePersonalMemoryGranted runs fn only if the device holds the grant, and
// keeps it from being revoked, the device from being unpaired and its token from
// being rotated until fn has returned. Those callers wait, so fn must be short
// and bounded, and must not change devices itself.
func (s *Store) WhilePersonalMemoryGranted(deviceID, tokenHash string, fn func()) bool {
	s.use.RLock()
	defer s.use.RUnlock()
	if !s.PersonalMemoryGranted(deviceID, tokenHash) {
		return false
	}
	fn()
	return true
}
