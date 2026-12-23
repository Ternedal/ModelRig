package httpapi

import (
	"net/http"

	"modelrig/internal/store"
)

// memory4Allowed reports whether this request's device may use personal memory
// now (U2-M1, #2655). Memory records name no owner: the store is this
// installation's, so without this check every paired device would get the
// owner's private memories in its context and write into them. The device comes
// from the bearer token, never from the request, and the grant is read from the
// store at the moment of use, so an unpaired device, a rotated token or a
// revoked grant stops a turn that is already under way.
//
// Anything else -- no authenticated device, no store -- is a no.
func (s *server) memory4Allowed(r *http.Request) bool {
	dv, ok := r.Context().Value(deviceKey).(store.Device)
	if !ok || dv.ID == "" || dv.TokenHash == "" || s.Store == nil {
		return false
	}
	for _, now := range s.Store.Devices() {
		if now.ID == dv.ID && now.TokenHash == dv.TokenHash {
			return now.HasGrant(store.PersonalMemoryGrant)
		}
	}
	return false
}
