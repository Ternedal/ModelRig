package store

import (
	"bufio"
	"errors"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"
)

// Another backend, as a real process: it takes the store, says so, and keeps it until it is killed.
func TestHelperOwner(t *testing.T) {
	path := os.Getenv("OWN_THIS_STORE")
	if path == "" {
		t.Skip("only for the tests below")
	}
	lock, err := Own(path)
	if err != nil {
		os.Stdout.WriteString("refused\n")
		os.Exit(3)
	}
	defer lock.Close()
	os.Stdout.WriteString("mine\n")
	_, _ = io.Copy(io.Discard, os.Stdin)
}

func anotherOwner(t *testing.T, path string) *exec.Cmd {
	t.Helper()
	other := exec.Command(os.Args[0], "-test.run=^TestHelperOwner$")
	other.Env = append(os.Environ(), "OWN_THIS_STORE="+path)
	if _, err := other.StdinPipe(); err != nil {
		t.Fatal(err)
	}
	out, _ := other.StdoutPipe()
	if err := other.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = other.Process.Kill(); _ = other.Wait() })
	if said, _ := bufio.NewReader(out).ReadString('\n'); said != "mine\n" {
		t.Fatalf("the other says %q", said)
	}
	return other
}

func TestOnlyOneBackendHasTheStore(t *testing.T) {
	defer func(d time.Duration) { OwnWait = d }(OwnWait)
	path := filepath.Join(t.TempDir(), "devices.json")
	other := anotherOwner(t, path)
	OwnWait = 200 * time.Millisecond
	if lock, err := Own(path); !errors.Is(err, ErrInUse) {
		t.Fatalf("two have the store: %v %v", lock, err)
	}
	if _, err := os.Stat(path); !errors.Is(err, os.ErrNotExist) {
		t.Fatal("the refused one touched the store")
	}
	// It is waited for, and a hard kill gives the store back.
	OwnWait = 20 * time.Second
	time.AfterFunc(300*time.Millisecond, func() { _ = other.Process.Kill() }) // the cleanup waits for it
	began := time.Now()
	lock, err := Own(path)
	if err != nil {
		t.Fatalf("the store of one that is gone is not given: %v", err)
	}
	if time.Since(began) < 200*time.Millisecond {
		t.Fatal("it was given while the other had it")
	}
	OwnWait = 0
	if _, err := Own(path); !errors.Is(err, ErrInUse) {
		t.Fatalf("twice in one process: %v", err)
	}
	if err := lock.Close(); err != nil {
		t.Fatal(err)
	}
	if lock, err = Own(path); err != nil {
		t.Fatalf("a lock that is given back can not be taken: %v", err)
	}
	_ = lock.Close()
}

func TestAStoreThatCannotBeLockedIsNotTaken(t *testing.T) {
	OwnWaitWas := OwnWait
	defer func() { OwnWait = OwnWaitWas }()
	OwnWait = 0
	if _, err := Own(filepath.Join(t.TempDir(), "nowhere", "devices.json")); err == nil || errors.Is(err, ErrInUse) {
		t.Fatalf("%v", err)
	}
}
