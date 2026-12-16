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
	if os.Getenv(ownerHelperEnv+"_EXPECT_REFUSAL") == "1" {
		if errors.Is(err, ErrStoreInUse) {
			os.Stdout.WriteString("refused\n")
			os.Exit(0)
		}
		os.Stdout.WriteString("not refused\n")
		os.Exit(5)
	}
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
	other := filepath.Join(storeDir(t), "store")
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
	dir := storeDir(t)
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
	dir := storeDir(t)
	open(t, dir)
	if _, err := Open(dir); err != nil {
		t.Fatalf("reopen in the owning process: %v", err)
	}
}

// otherProcessIsRefused runs the helper against dir and reports whether it
// was refused with ErrStoreInUse.
func otherProcessIsRefused(t *testing.T, dir string) bool {
	t.Helper()
	cmd := exec.Command(os.Args[0], "-test.run=^TestOwnerHelperProcess$", "-test.count=1")
	cmd.Env = append(os.Environ(), ownerHelperEnv+"="+dir, ownerHelperEnv+"_EXPECT_REFUSAL=1")
	out, _ := cmd.Output()
	return strings.HasPrefix(string(out), "refused")
}

// Two active instances in one process never exist: a newer Open retires the
// older one, which then fails every call and writes nothing.
func TestANewerOpenRetiresTheOlderInstance(t *testing.T) {
	dir := storeDir(t)
	old := open(t, dir)
	mustCreate(t, old, convA, winDev)
	mustAppend(t, old, convA, 1, "user", "hej", winDev)
	logBefore, _ := os.ReadFile(filepath.Join(dir, convA+".jsonl"))
	cur := open(t, dir)

	if _, err := old.Get(convA); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("retired Get = %v", err)
	}
	if _, _, _, err := old.Append(convA, AppendInput{ClientMessageID: msgID(2), Role: "user", Content: "x"}, winDev); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("retired Append = %v", err)
	}
	if _, _, err := old.Create(convB, CreateInput{}, winDev); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("retired Create = %v", err)
	}
	if _, _, _, err := old.List(0, ""); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("retired List = %v", err)
	}
	if _, err := old.SetTitle(convA, "x", 2, winDev); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("retired SetTitle = %v", err)
	}
	if _, _, err := old.Delete(convA, winDev); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("retired Delete = %v", err)
	}
	if _, _, err := old.MessageByClientID(convA, msgID(1)); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("retired MessageByClientID = %v", err)
	}
	if after, _ := os.ReadFile(filepath.Join(dir, convA+".jsonl")); string(after) != string(logBefore) {
		t.Fatal("the retired instance wrote")
	}
	if _, err := os.Stat(filepath.Join(dir, convB+".jsonl")); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("the retired instance created a log: %v", err)
	}
	if msgs, _, _, err := cur.Messages(convA, 0, 0); err != nil || len(msgs) != 1 {
		t.Fatalf("current instance = %v %v", msgs, err)
	}
	// Closing the retired instance does not release the current one's lock.
	if err := old.Close(); err != nil {
		t.Fatal(err)
	}
	if !otherProcessIsRefused(t, dir) {
		t.Fatal("closing a retired instance released the directory")
	}
}

// Close retires the store and releases the lock: another process may then
// own the directory, and (on Windows too) it can be removed.
func TestCloseReleasesTheDirectory(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	if !otherProcessIsRefused(t, dir) {
		t.Fatal("another process was not refused while the store was open")
	}
	if err := s.Close(); err != nil {
		t.Fatal(err)
	}
	if err := s.Close(); err != nil {
		t.Fatalf("second Close = %v", err)
	}
	if _, err := s.Get(convA); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("Get after Close = %v", err)
	}
	if otherProcessIsRefused(t, dir) {
		t.Fatal("another process was refused after Close")
	}
	removable := storeDir(t)
	r := open(t, removable)
	mustCreate(t, r, convA, winDev)
	if err := r.Close(); err != nil {
		t.Fatal(err)
	}
	if err := os.RemoveAll(removable); err != nil {
		t.Fatalf("store directory not removable after Close: %v", err)
	}
}

// The lock cannot be taken away from a running owner by removing a file:
// on Unix the directory itself is locked, on Windows the lock file cannot be
// deleted while it is held. Either way another process stays refused.
func TestTheLockCannotBeRemovedWhileOwned(t *testing.T) {
	dir := storeDir(t)
	open(t, dir)
	_ = os.Remove(filepath.Join(dir, ownerLockFile))
	if !otherProcessIsRefused(t, dir) {
		t.Fatal("another process took the store after the lock file was removed")
	}
}

// A store that fails to open owns nothing: its lock is released at once, so
// another process (with a working view of the same files) can open it.
func TestAFailedOpenReleasesTheDirectory(t *testing.T) {
	dir := storeDir(t)
	denied := errors.New("access denied")
	_, err := openWith(dir, func(s *Store) {
		s.statSize = func(string) (int64, error) { return 0, denied }
	})
	if !errors.Is(err, denied) {
		t.Fatalf("Open = %v, want the injected failure", err)
	}
	if otherProcessIsRefused(t, dir) {
		t.Fatal("a failed Open kept the directory locked")
	}
}
