package store

// ConversationsGrant is the fixed per-device grant for the Unified U1
// conversation authority (owner decision O1, #2541): default deny, granted
// only by an explicit operator action, like agent4:read.
const ConversationsGrant = "conversations"

// SetConversationsGrant atomically adds or removes the conversations grant on
// one paired device. Same contract as SetAgent4ReadGrant.
func (s *Store) SetConversationsGrant(deviceID string, enabled bool) (Device, bool, bool, error) {
	return s.setFixedGrant(deviceID, ConversationsGrant, enabled)
}
