package store

import (
	"errors"
	"sync"
	"time"
)

// PersonalMemoryGrant is the fixed per-device grant for personal memory in
// chat (U2-M1, #2655): default deny, granted only by an explicit operator
// action, like the conversations grant (O1, #2541). It is independent of the
// other grants: a device that may read conversations may not read memory.
const PersonalMemoryGrant = "personal_memory"

// SetPersonalMemoryGrant atomically adds or removes the personal memory grant
// on one paired device. Same contract as SetConversationsGrant, and one thing more:
// a removal succeeds only when no memory write from the device can still be stored.
// ErrMemoryUseUnsettled means the grant is durably gone but that is not known yet.
func (s *Store) SetPersonalMemoryGrant(deviceID string, enabled bool) (Device, bool, bool, error) {
	device, found, changed, err := s.setFixedGrant(deviceID, PersonalMemoryGrant, enabled)
	if err == nil && !enabled {
		s.mu.Lock()
		defer s.mu.Unlock()
		err = s.awaitMemoryUsesLocked(deviceID)
	}
	return device, found, changed, err
}

// PersonalMemoryGranted reports whether the device, as it was when its request was
// authenticated, holds the personal memory grant now: the same device, the same token and
// the same giving of the grant. One given since does not cover work from before it.
func (s *Store) PersonalMemoryGranted(device Device) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.personalMemoryGrantedLocked(device)
}

func (s *Store) personalMemoryGrantedLocked(device Device) bool {
	if device.ID == "" || device.TokenHash == "" {
		return false
	}
	for _, d := range s.d.Devices {
		if d.ID == device.ID && d.TokenHash == device.TokenHash {
			return d.memoryGeneration == device.memoryGeneration && d.HasGrant(PersonalMemoryGrant)
		}
	}
	return false
}

// MemoryUseWait is how long ending a device's access waits for its memory writes.
var MemoryUseWait = 20 * time.Second

// ErrMemoryUseUnsettled: a memory write from the device was begun while it was
// allowed, and it is not known to have ended. Asking again waits again.
var ErrMemoryUseUnsettled = errors.New("a memory write from the device is not known to have ended")

type memoryUse struct {
	count int
	ended chan struct{} // closed when count is back at 0
}

// WhilePersonalMemoryGranted runs fn only if PersonalMemoryGranted(device). The memory
// write it begins, named by the worker's ticket, lasts until fn's argument has been
// called, which may be after fn returned: call it only when it is certain that nothing
// more can be stored. Until then, revoking the grant, unpairing the device and rotating
// its token do not succeed, also after a restart: the write is on disk before fn runs.
// Other devices, and everything else in the store, are not held up.
func (s *Store) WhilePersonalMemoryGranted(device Device, ticket string, fn func(ended func())) bool {
	deviceID := device.ID
	s.mu.Lock()
	if _, taken := s.d.MemoryWrites[ticket]; taken || ticket == "" || !s.personalMemoryGrantedLocked(device) {
		s.mu.Unlock()
		return false
	}
	if s.d.MemoryWrites == nil {
		s.d.MemoryWrites = map[string]string{}
	}
	s.d.MemoryWrites[ticket] = deviceID
	if s.persistLocked() != nil { // it could be forgotten, so it does not begin
		delete(s.d.MemoryWrites, ticket)
		s.mu.Unlock()
		return false
	}
	s.beginMemoryUseLocked(deviceID)
	s.mu.Unlock()
	fn(s.memoryUseEnds(ticket, deviceID))
	return true
}

// EarlierMemoryWrites hands over, once, the device's writes that a previous process did
// not see the end of: each ticket with what to call when it is certain to have ended.
func (s *Store) EarlierMemoryWrites(deviceID string) map[string]func() {
	s.mu.Lock()
	defer s.mu.Unlock()
	out := map[string]func(){}
	for ticket, id := range s.earlierWrites {
		if id == deviceID {
			out[ticket] = s.memoryUseEnds(ticket, id)
			delete(s.earlierWrites, ticket)
		}
	}
	return out
}

func (s *Store) beginMemoryUseLocked(deviceID string) {
	if s.memoryUses == nil {
		s.memoryUses = map[string]*memoryUse{}
	}
	if s.memoryUses[deviceID] == nil {
		s.memoryUses[deviceID] = &memoryUse{ended: make(chan struct{})}
	}
	s.memoryUses[deviceID].count++
}

func (s *Store) memoryUseEnds(ticket, deviceID string) func() {
	return sync.OnceFunc(func() {
		s.mu.Lock()
		defer s.mu.Unlock()
		delete(s.d.MemoryWrites, ticket)
		_ = s.persistLocked() // if it stays on disk, it is only asked about again after a restart
		use := s.memoryUses[deviceID]
		if use.count--; use.count == 0 {
			delete(s.memoryUses, deviceID)
			close(use.ended)
		}
	})
}

// awaitMemoryUsesLocked returns nil once the device has no memory write under way.
// mu is held on entry and return, and released while waiting.
func (s *Store) awaitMemoryUsesLocked(deviceID string) error {
	if s.memoryUses[deviceID] == nil {
		return nil
	}
	deadline := time.NewTimer(MemoryUseWait)
	defer deadline.Stop()
	for {
		use := s.memoryUses[deviceID]
		if use == nil {
			return nil
		}
		s.mu.Unlock()
		select {
		case <-use.ended:
			s.mu.Lock()
		case <-deadline.C:
			s.mu.Lock()
			return ErrMemoryUseUnsettled
		}
	}
}
