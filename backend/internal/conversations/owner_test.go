package conversations

import (
	"bufio"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const ownerHelperEnv = "KALIV_CONV_OWNER_HELPER_DIR"

// TestOwnerHelperProcess is not a test: the tests below run this binary again
// with ownerHelperEnv set, so a second process owns the store.
func TestOwnerHelperProcess(t *testing.T) {
	dir := os.Getenv(ownerHelperEnv)
	if dir == "" {
		t.Skip("helper process only")
	}
	s, err := Open(dir)
	if err != nil {
		os.Stdout.WriteString("open failed: " + err.Error() + "\n")
		os.Exit(3)
	}
	if _, _, err := s.Create(convA, CreateInput{Title: "Plan", Source: "chat", Model: "qwen3:14b"}, winDev); err != nil {
		os.Stdout.WriteString("create failed: " + err.Error() + "\n")
		os.Exit(3)
	}
	os.Stdout.WriteString("owned\n")
	if os.Getenv(ownerHelperEnv+"_EXIT") == "1" {
		os.Exit(0) // ends without closing anything: the OS releases the lock
	}
	time.Sleep(time.Minute) // until the test kills it
	os.Exit(4)
}

// startOwner runs the helper process and waits until it owns dir.
func startOwner(t *testing.T, dir string, exitAtOnce bool) *exec.Cmd {
	t.Helper()
	cmd := exec.Command(os.Args[0], "-test.run=^TestOwnerHelperProcess$", "-test.count=1")
	cmd.Env = append(os.Environ(), ownerHelperEnv+"="+dir)
	if exitAtOnce {
		cmd.Env = append(cmd.Env, ownerHelperEnv+"_EXIT=1")
	}
	out, err := cmd.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = cmd.Process.Kill(); _ = cmd.Wait() })
	line, err := bufio.NewReader(out).ReadString('\n')
	if err != nil || strings.TrimSpace(line) != "owned" {
		t.Fatalf("helper did not take the store: %q %v", line, err)
	}
	return cmd
}

// A second process is refused before it reads or changes anything; a hard
// kill of the owner (TerminateProcess on Windows, SIGKILL elsewhere) frees
// the store, and the next process opens it with the owner's data intact.
func TestAnotherProcessIsRefusedUntilTheOwnerDies(t *testing.T) {
	// A directory this process has never opened: the helper owns it and
	// writes a conversation into it.
	other := filepath.Join(t.TempDir(), "store")
	owner := startOwner(t, other, false)
	logBefore, err := os.ReadFile(filepath.Join(other, convA+".jsonl"))
	if err != nil || len(logBefore) == 0 {
		t.Fatalf("helper's log: %v", err)
	}

	if _, err := Open(other); !errors.Is(err, ErrStoreInUse) {
		t.Fatalf("second process opened an owned store: %v", err)
	}
	if after, _ := os.ReadFile(filepath.Join(other, convA+".jsonl")); string(after) != string(logBefore) {
		t.Fatal("the refused open changed the log")
	}

	if err := owner.Process.Kill(); err != nil {
		t.Fatal(err)
	}
	_ = owner.Wait()
	s2, err := Open(other)
	if err != nil {
		t.Fatalf("store still refused after the owner was killed: %v", err)
	}
	if _, err := s2.Get(convA); err != nil {
		t.Fatalf("data after takeover: %v", err)
	}
}

// An owner that exits normally frees the store too.
func TestOwnerThatExitsFreesTheStore(t *testing.T) {
	dir := t.TempDir()
	owner := startOwner(t, dir, true)
	if err := owner.Wait(); err != nil {
		t.Fatalf("helper exit: %v", err)
	}
	if _, err := Open(dir); err != nil {
		t.Fatalf("store refused after the owner exited: %v", err)
	}
}

// The same process may open the directory again (a restart in tests); it
// keeps ownership instead of locking itself out.
func TestTheOwningProcessMayReopen(t *testing.T) {
	dir := t.TempDir()
	open(t, dir)
	if _, err := Open(dir); err != nil {
		t.Fatalf("reopen in the owning process: %v", err)
	}
	if _, err := os.Stat(filepath.Join(dir, ownerLockFile)); err != nil {
		t.Fatalf("lock file: %v", err)
	}
}
