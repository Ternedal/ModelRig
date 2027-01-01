package store

// TasksGrant is the fixed per-device grant for Unified U3 (Kaliv #2): to see and
// stop tasks that another paired device started. Default deny, and given only by
// an explicit operator action, like the conversations grant. A device needs no
// grant for the tasks it started itself.
const TasksGrant = "tasks"

// SetTasksGrant atomically adds or removes the tasks grant on one paired
// device. Same contract as SetConversationsGrant.
func (s *Store) SetTasksGrant(deviceID string, enabled bool) (Device, bool, bool, error) {
	return s.setFixedGrant(deviceID, TasksGrant, enabled)
}
