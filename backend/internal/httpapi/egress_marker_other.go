//go:build !windows

package httpapi

// The egress lock exists only on Windows; elsewhere there is never a marker.
func readEgressMarker() string { return "absent" }
