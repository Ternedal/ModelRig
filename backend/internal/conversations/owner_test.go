package conversations

import (
	"bufio"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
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

// A second Open in the same process is refused before it reads anything,
// while the first is open; after Close the directory opens again.
func TestASecondOpenInTheSameProcessIsRefused(t *testing.T) {
	dir := storeDir(t)
	first := open(t, dir)
	mustCreate(t, first, convA, winDev)
	if _, err := Open(dir); !errors.Is(err, ErrStoreInUse) {
		t.Fatalf("second Open = %v", err)
	}
	if _, err := first.Get(convA); err != nil {
		t.Fatalf("the refused Open disturbed the first store: %v", err)
	}
	if err := first.Close(); err != nil {
		t.Fatal(err)
	}
	again, err := Open(dir)
	if err != nil {
		t.Fatalf("Open after Close = %v", err)
	}
	if _, err := again.Get(convA); err != nil {
		t.Fatalf("data after reopen: %v", err)
	}
}

// A second Open while the first is still initialising (here: held inside its
// load) is refused, so no second recovery can run beside it.
func TestOpenIsExclusiveDuringInitialisation(t *testing.T) {
	dir := storeDir(t)
	seed := open(t, dir)
	mustCreate(t, seed, convA, winDev)
	if err := seed.Close(); err != nil {
		t.Fatal(err)
	}
	inLoad, release := make(chan struct{}), make(chan struct{})
	var releaseOnce sync.Once
	letGo := func() { releaseOnce.Do(func() { close(release) }) }
	t.Cleanup(letGo)
	done := make(chan error, 1)
	go func() {
		_, err := openWith(dir, func(s *Store) {
			s.statSize = func(p string) (int64, error) {
				select { // hold only the first call
				case <-inLoad:
				default:
					close(inLoad)
					<-release
				}
				return statFileSize(p)
			}
		})
		done <- err
	}()
	<-inLoad
	if _, err := Open(dir); !errors.Is(err, ErrStoreInUse) {
		t.Fatalf("Open during the first one's initialisation = %v", err)
	}
	letGo()
	if err := <-done; err != nil {
		t.Fatalf("first Open = %v", err)
	}
}

// Of two Opens racing for a fresh directory, exactly one wins.
func TestRacingOpensHaveOneWinner(t *testing.T) {
	dir := storeDir(t)
	errs := make(chan error, 2)
	for i := 0; i < 2; i++ {
		go func() { _, err := Open(dir); errs <- err }()
	}
	a, b := <-errs, <-errs
	if (a == nil) == (b == nil) || !(errors.Is(a, ErrStoreInUse) || errors.Is(b, ErrStoreInUse)) {
		t.Fatalf("racing opens = %v, %v", a, b)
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

// Close retires the store: every call fails and writes nothing.
func TestAClosedStoreRefusesEveryCall(t *testing.T) {
	dir := storeDir(t)
	old := open(t, dir)
	mustCreate(t, old, convA, winDev)
	mustAppend(t, old, convA, 1, "user", "hej", winDev)
	logBefore, _ := os.ReadFile(filepath.Join(dir, convA+".jsonl"))
	if err := old.Close(); err != nil {
		t.Fatal(err)
	}
	if _, err := old.Get(convA); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("closed Get = %v", err)
	}
	if _, _, _, err := old.Append(convA, AppendInput{ClientMessageID: msgID(2), Role: "user", Content: "x"}, winDev); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("closed Append = %v", err)
	}
	if _, _, err := old.Create(convB, CreateInput{}, winDev); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("closed Create = %v", err)
	}
	if _, _, _, err := old.List(0, ""); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("closed List = %v", err)
	}
	if _, err := old.SetTitle(convA, "x", 2, winDev); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("closed SetTitle = %v", err)
	}
	if _, _, err := old.Delete(convA, winDev); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("closed Delete = %v", err)
	}
	if _, _, err := old.MessageByClientID(convA, msgID(1)); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("closed MessageByClientID = %v", err)
	}
	if _, _, _, err := old.Messages(convA, 0, 0); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("closed Messages = %v", err)
	}
	if after, _ := os.ReadFile(filepath.Join(dir, convA+".jsonl")); string(after) != string(logBefore) {
		t.Fatal("the closed store wrote")
	}
	if _, err := os.Stat(filepath.Join(dir, convB+".jsonl")); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("the closed store created a log: %v", err)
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

// Closing an old store again after the directory was reopened must not
// release the new store's lock.
func TestClosingAnOldStoreAgainKeepsTheNewOnesLock(t *testing.T) {
	dir := storeDir(t)
	old := open(t, dir)
	if err := old.Close(); err != nil {
		t.Fatal(err)
	}
	cur := open(t, dir)
	mustCreate(t, cur, convA, winDev)
	if err := old.Close(); err != nil {
		t.Fatal(err)
	}
	if !otherProcessIsRefused(t, dir) {
		t.Fatal("a second Close of the old store released the new store's lock")
	}
	if _, err := Open(dir); !errors.Is(err, ErrStoreInUse) {
		t.Fatalf("Open beside the new store = %v", err)
	}
}

// BeginTurn is refused once the store is closed; ending a turn twice counts
// once, so Close is not released early or held forever.
func TestBeginTurnAfterCloseIsRefused(t *testing.T) {
	s := open(t, storeDir(t))
	end, err := s.BeginTurn()
	if err != nil {
		t.Fatal(err)
	}
	end()
	end()
	if err := s.Close(); err != nil {
		t.Fatal(err)
	}
	if _, err := s.BeginTurn(); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("BeginTurn after Close = %v", err)
	}
}
