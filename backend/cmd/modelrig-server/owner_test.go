package main

import (
	"bytes"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"
)

// The backend itself, as a real process.
func TestHelperServer(t *testing.T) {
	if os.Getenv("BE_THE_SERVER") != "1" {
		t.Skip("only for the test below")
	}
	os.Args = os.Args[:1]
	main()
}

func startServer(t *testing.T, data string) (*exec.Cmd, *bytes.Buffer, string) {
	t.Helper()
	free, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	port := strconv.Itoa(free.Addr().(*net.TCPAddr).Port)
	_ = free.Close()
	server := exec.Command(os.Args[0], "-test.run=^TestHelperServer$")
	for _, v := range os.Environ() {
		if !strings.HasPrefix(v, "MODELRIG_") && !strings.HasPrefix(v, "KALIV_") {
			server.Env = append(server.Env, v)
		}
	}
	server.Env = append(server.Env, "BE_THE_SERVER=1", "MODELRIG_HOST=127.0.0.1", "MODELRIG_PORT="+port, "MODELRIG_DATA="+data)
	var said bytes.Buffer
	server.Stdout, server.Stderr = &said, &said
	if err := server.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = server.Process.Kill(); _ = server.Wait() })
	return server, &said, "http://127.0.0.1:" + port + "/healthz"
}

func answers(url string, within time.Duration) bool {
	for end := time.Now().Add(within); time.Now().Before(end); time.Sleep(50 * time.Millisecond) {
		if r, err := http.Get(url); err == nil {
			_ = r.Body.Close()
			return true
		}
	}
	return false
}

// Two backends on one device store, on ports of their own: the second does not answer while the
// first lives, and takes over when it has been killed.
func TestASecondBackendWaitsForTheFirst(t *testing.T) {
	data := filepath.Join(t.TempDir(), "devices.json")
	first, said, url := startServer(t, data)
	if !answers(url, 20*time.Second) {
		_ = first.Process.Kill()
		_ = first.Wait()
		t.Fatalf("the first does not answer: %s", said)
	}
	_, _, second := startServer(t, data)
	if answers(second, 2*time.Second) {
		t.Fatal("two backends have the same device store")
	}
	_ = first.Process.Kill()
	_ = first.Wait()
	if !answers(second, 20*time.Second) {
		t.Fatal("the second does not take over")
	}
}
