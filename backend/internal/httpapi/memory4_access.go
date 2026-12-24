package httpapi

import (
	"context"
	"net/http"

	"modelrig/internal/store"
)

// memory4Allowed reports whether this request's device may use personal memory
// now (U2-M1, #2655). Memory records name no owner: the store is this
// installation's, so without this check every paired device would get the
// owner's private memories in its context and write into them. The device comes
// from the bearer token, never from the request, and the grant is read from the
// store at the moment of use, so an unpaired device, a rotated token or a
// revoked grant stops a turn that is already under way, also when the grant has been
// given again since: the turn belongs to the grant it was authenticated under.
//
// Anything else -- no authenticated device, no store -- is a no.
func (s *server) memory4Allowed(r *http.Request) bool {
	dv, ok := r.Context().Value(deviceKey).(store.Device)
	return ok && s.Store != nil && s.Store.PersonalMemoryGranted(dv)
}

// whileMemory4Allowed runs fn under the grant; see Store.WhilePersonalMemoryGranted.
func (s *server) whileMemory4Allowed(r *http.Request, ticket string, fn func(ended func())) bool {
	dv, ok := r.Context().Value(deviceKey).(store.Device)
	return ok && s.Store != nil && s.Store.WhilePersonalMemoryGranted(dv, ticket, fn)
}

type memory4AttachKey struct{}

// withMemory4Body makes modelBody (the turn with its memory context) a candidate
// for this request. The chat path carries the original body all the way through
// its own checks, which ask other services, and picks at the very end.
func (s *server) withMemory4Body(r *http.Request, modelBody []byte) *http.Request {
	pick := func(original []byte) []byte {
		if s.memory4Allowed(r) {
			return modelBody
		}
		return original
	}
	return r.WithContext(context.WithValue(r.Context(), memory4AttachKey{}, pick))
}

// chatBodyAtDispatch is the authority boundary for reading memory: it is called
// after the last check that waits for anything, right before the request is handed
// to the model's HTTP client. A request without memory is returned as it is.
func chatBodyAtDispatch(r *http.Request, original []byte) []byte {
	if pick, ok := r.Context().Value(memory4AttachKey{}).(func([]byte) []byte); ok {
		return pick(original)
	}
	return original
}
