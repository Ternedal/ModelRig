//go:build windows

package httpapi

import "syscall"

// egressMarkerKey mirrors ollama_egress_lock.MARKER_KEY: HKLM, 64-bit view. Only
// administrators can write HKLM\SOFTWARE; InstallWatch creates it, RemoveWatch
// removes it.
const egressMarkerKey = `SOFTWARE\Kaliv\OllamaEgressLock`

const keyWow6464Key = 0x0100

// readEgressMarker returns "absent" only for a genuine "not found"; "installed"
// when the key opens; "error" for anything else (the caller fails closed).
func readEgressMarker() string {
	name, err := syscall.UTF16PtrFromString(egressMarkerKey)
	if err != nil {
		return "error"
	}
	var key syscall.Handle
	switch err := syscall.RegOpenKeyEx(syscall.HKEY_LOCAL_MACHINE, name, 0, syscall.KEY_READ|keyWow6464Key, &key); err {
	case nil:
		_ = syscall.RegCloseKey(key)
		return "installed"
	case syscall.ERROR_FILE_NOT_FOUND:
		return "absent"
	default:
		return "error"
	}
}
