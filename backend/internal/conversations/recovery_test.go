package conversations

// Regression tests for review 6346586328 on #2600 (P1.1–P1.4) and the
// resource findings (§4).

import (
	"bytes"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"runtime"
	"strings"
	"testing"
	"time"
)

// P1.1: a repeated DELETE reports the real purge state, not purged=true.
func TestRepeatedDeleteReportsTheRealPurgeState(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	mustAppend(t, s, convA, 1, "user", "privat", winDev)
	removeFails := true
	s.fault = func(op string) error {
		if op == "remove" && removeFails {
			return errors.New("file in use")
		}
		return nil
	}
	for i := 1; i <= 2; i++ {
		purged, already, err := s.Delete(convA, winDev)
		if err != nil || purged || already != (i == 2) {
			t.Fatalf("DELETE %d = purged %v already %v err %v", i, purged, already, err)
		}
		if _, err := os.Stat(s.path(convA)); err != nil {
			t.Fatalf("precondition: log should still exist: %v", err)
		}
	}
	removeFails = false
	if purged, already, err := s.Delete(convA, winDev); err != nil || !purged || !already {
		t.Fatalf("DELETE after the cause is gone = purged %v already %v err %v", purged, already, err)
	}
	if _, err := os.Stat(s.path(convA)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("log still on disk: %v", err)
	}
}

// P1.1 / P1.4: a removal whose directory entry cannot be made durable is not
// reported as purged.
func TestDeleteIsNotPurgedUntilTheDirectoryIsSynced(t *testing.T) {
	s := open(t, storeDir(t))
	mustCreate(t, s, convA, winDev)
	dirFails := false
	failOnce := false
	s.dirSync = func(string) error {
		if dirFails || failOnce {
			failOnce = false
			return errors.New("dir fsync failed")
		}
		return nil
	}
	failOnce = true
	// The tombstone file is created by this delete; its directory sync fails
	// once (the undo's own sync succeeds), so the delete fails and nothing is
	// deleted.
	if _, _, err := s.Delete(convA, winDev); err == nil {
		t.Fatal("delete reported success without a durable tombstone")
	}
	if _, err := s.Get(convA); err != nil {
		t.Fatalf("a failed delete removed the conversation: %v", err)
	}
	dirFails = false
	mustCreate(t, s, convB, winDev)
	if _, _, err := s.Delete(convB, winDev); err != nil { // tombstone file now exists
		t.Fatal(err)
	}
	dirFails = true
	purged, _, err := s.Delete(convA, winDev)
	if err != nil || purged {
		t.Fatalf("Delete with failing dir sync after remove = purged %v err %v", purged, err)
	}
	dirFails = false
	if purged, already, _ := s.Delete(convA, winDev); !purged || !already {
		t.Fatalf("retry = purged %v already %v", purged, already)
	}
}

func corruptAndTear(t *testing.T, path string, mutate func([]string) []string, tail string) []byte {
	t.Helper()
	raw, _ := os.ReadFile(path)
	lines := strings.Split(strings.TrimSuffix(string(raw), "\n"), "\n")
	out := []byte(strings.Join(mutate(lines), "\n") + "\n" + tail)
	if err := os.WriteFile(path, out, 0o600); err != nil {
		t.Fatal(err)
	}
	return out
}

// P1.2: the prefix is validated before any byte is cut. A corrupt complete
// line followed by a torn tail leaves the whole file untouched.
func TestCorruptPrefixWithTornTailIsLeftUntouched(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	mustAppend(t, s, convA, 1, "user", "a", winDev)
	mustAppend(t, s, convA, 2, "user", "b", winDev)
	before := corruptAndTear(t, s.path(convA), func(l []string) []string {
		return []string{l[0], strings.Replace(l[1], `"seq":1`, `"seq":7`, 1), l[2]}
	}, `{"v":1,"rev":4,"type":"message","se`)
	s2 := open(t, dir)
	if _, err := s2.Get(convA); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("Get = %v", err)
	}
	if after, _ := os.ReadFile(s2.path(convA)); !bytes.Equal(after, before) {
		t.Fatalf("bytes changed:\nbefore %q\nafter  %q", before, after)
	}
}

// P1.2: a whole event that only lacks its newline is not an interrupted write
// of ours; it is not cut and the conversation is not guessed at.
func TestCompleteEventWithoutNewlineIsNotCut(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	mustAppend(t, s, convA, 1, "user", "måske kvitteret", winDev)
	raw, _ := os.ReadFile(s.path(convA))
	before := bytes.TrimSuffix(raw, []byte("\n"))
	if err := os.WriteFile(s.path(convA), before, 0o600); err != nil {
		t.Fatal(err)
	}
	s2 := open(t, dir)
	if _, err := s2.Get(convA); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("Get = %v", err)
	}
	if after, _ := os.ReadFile(s2.path(convA)); !bytes.Equal(after, before) {
		t.Fatal("bytes changed")
	}
	for _, tail := range []string{"garbage", `{"v":1}x`, "]"} {
		dir := storeDir(t)
		s := open(t, dir)
		mustCreate(t, s, convA, winDev)
		before := corruptAndTear(t, s.path(convA), func(l []string) []string { return l }, tail)
		if _, err := open(t, dir).Get(convA); !errors.Is(err, ErrUnavailable) {
			t.Fatalf("tail %q: Get = %v", tail, err)
		}
		if after, _ := os.ReadFile(s.path(convA)); !bytes.Equal(after, before) {
			t.Fatalf("tail %q: bytes changed", tail)
		}
	}
}

// P1.2: the torn tail that is cut is made durable (fsynced).
func TestCuttingATornTailIsSynced(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	corruptAndTear(t, s.path(convA), func(l []string) []string { return l }, `{"v":1,"re`)
	var synced []string
	s2, err := restartWith(dir, func(s *Store) {
		s.fileSync = func(f *os.File) error { synced = append(synced, f.Name()); return f.Sync() }
	})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s2.Get(convA); err != nil {
		t.Fatalf("Get = %v", err)
	}
	if len(synced) != 1 || synced[0] != s2.path(convA) {
		t.Fatalf("synced = %v", synced)
	}
	// If that fsync fails, the conversation is not served as healthy.
	corruptAndTear(t, s2.path(convA), func(l []string) []string { return l }, `{"v":1,"re`)
	s3, _ := restartWith(dir, func(s *Store) { s.fileSync = func(*os.File) error { return errors.New("fsync failed") } })
	if _, err := s3.Get(convA); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("Get after failed sync = %v", err)
	}
}

// P1.3: a tombstone that lost its newline, or more, still deletes.
func TestDamagedTombstoneNeverUndoesADelete(t *testing.T) {
	cases := map[string]func(line string) string{
		"newline lost":         func(l string) string { return l },
		"tail lost after id":   func(l string) string { return l[:len(`{"id":"`)+36+3] },
		"bytes flipped at end": func(l string) string { return l[:len(l)-3] + "#!}" },
	}
	for name, damage := range cases {
		t.Run(name, func(t *testing.T) {
			dir := storeDir(t)
			s := open(t, dir)
			mustCreate(t, s, convA, winDev)
			mustCreate(t, s, convB, winDev)
			if _, _, err := s.Delete(convB, winDev); err != nil {
				t.Fatal(err)
			}
			if _, _, err := s.Delete(convA, winDev); err != nil {
				t.Fatal(err)
			}
			tp := filepath.Join(dir, tombstoneFile)
			raw, _ := os.ReadFile(tp)
			lines := strings.Split(strings.TrimSuffix(string(raw), "\n"), "\n")
			damaged := lines[0] + "\n" + damage(lines[1])
			if err := os.WriteFile(tp, []byte(damaged), 0o600); err != nil {
				t.Fatal(err)
			}
			// The log of the deleted conversation is still there too (worst case).
			if err := os.WriteFile(s.path(convA), []byte("{}\n"), 0o600); err != nil {
				t.Fatal(err)
			}
			for i := 0; i < 2; i++ { // the repair itself must hold on the next start
				s2 := open(t, dir)
				for _, id := range []string{convA, convB} {
					if _, _, err := s2.Create(id, CreateInput{}, phoneDv); !errors.Is(err, ErrGone) {
						t.Fatalf("start %d: Create(%s) after damaged tombstone = %v", i, id, err)
					}
					if _, _, _, err := s2.Append(id, AppendInput{ClientMessageID: msgID(1), Role: "user", Content: "x"}, phoneDv); !errors.Is(err, ErrGone) {
						t.Fatalf("start %d: Append(%s) = %v", i, id, err)
					}
				}
				if _, err := os.Stat(s2.path(convA)); !errors.Is(err, os.ErrNotExist) {
					t.Fatalf("start %d: deleted log not purged: %v", i, err)
				}
				if raw, _ := os.ReadFile(tp); !bytes.HasSuffix(raw, []byte("\n")) {
					t.Fatalf("start %d: tombstone list not repaired: %q", i, raw)
				}
			}
		})
	}
}

// P1.3: a damaged last tombstone that names no conversation could be any
// delete; the store refuses to open instead of guessing.
func TestTombstoneThatNamesNoConversationRefusesToOpen(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	mustCreate(t, s, convB, winDev)
	if _, _, err := s.Delete(convA, winDev); err != nil {
		t.Fatal(err)
	}
	tp := filepath.Join(dir, tombstoneFile)
	raw, _ := os.ReadFile(tp)
	if err := os.WriteFile(tp, append(raw, []byte(`{"id":"1c6f3a`)...), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := restart(dir); err == nil {
		t.Fatal("Open accepted a tombstone it cannot attribute")
	}
	if after, _ := os.ReadFile(tp); !bytes.Equal(after, append(raw, []byte(`{"id":"1c6f3a`)...)) {
		t.Fatal("refused tombstone list was modified")
	}
}

// P1.4: every acknowledged step is fsynced before the call returns: the log
// for an append, log + directory for a create, tombstone + directory for a
// delete. fileSync and dirSync are the package's only fsync paths.
func TestEveryAcknowledgedWriteIsSynced(t *testing.T) {
	dir := storeDir(t)
	var got []string
	s, err := restartWith(dir, func(s *Store) {
		s.fileSync = func(f *os.File) error { got = append(got, "file:"+filepath.Base(f.Name())); return f.Sync() }
		s.dirSync = func(d string) error { got = append(got, "dir"); return syncDirectory(d) }
	})
	if err != nil {
		t.Fatal(err)
	}
	got = nil // Open's own directory syncs: TestOpenMakesANewStoreDirectoryDurable
	expect := func(step string, want ...string) {
		t.Helper()
		if strings.Join(got, ",") != strings.Join(want, ",") {
			t.Fatalf("%s synced %v, want %v", step, got, want)
		}
		got = nil
	}
	mustCreate(t, s, convA, winDev)
	expect("create", "file:"+convA+logSuffix, "dir")
	mustAppend(t, s, convA, 1, "user", "x", winDev)
	expect("append", "file:"+convA+logSuffix)
	if _, err := s.SetTitle(convA, "t", 2, winDev); err != nil {
		t.Fatal(err)
	}
	expect("title", "file:"+convA+logSuffix)
	if _, _, err := s.Delete(convA, winDev); err != nil {
		t.Fatal(err)
	}
	expect("first delete", "file:"+tombstoneFile, "dir", "dir")
	mustCreate(t, s, convB, winDev)
	got = nil
	if _, _, err := s.Delete(convB, winDev); err != nil {
		t.Fatal(err)
	}
	expect("delete", "file:"+tombstoneFile, "dir")
	// A replay writes nothing and syncs nothing.
	s2, _ := restartWith(dir, func(s *Store) {
		s.fileSync = func(f *os.File) error { got = append(got, "file:"+filepath.Base(f.Name())); return f.Sync() }
	})
	mustCreate(t, s2, "2d7a4b9c-3e4f-4a6b-8c1d-2e3f4a5b6c7d", winDev)
	got = nil
	if _, _, err := s2.Create("2d7a4b9c-3e4f-4a6b-8c1d-2e3f4a5b6c7d", CreateInput{}, winDev); err != nil {
		t.Fatal(err)
	}
	expect("idempotent create")
}

// §4: byte budgets refuse writes instead of growing without bound, and a log
// over budget is not read at start.
func TestByteBudgets(t *testing.T) {
	dir := storeDir(t)
	s, _ := restartWith(dir, func(s *Store) { s.maxConvBytes = 2048 })
	mustCreate(t, s, convA, winDev)
	var err error
	n := 0
	for err == nil && n < 100 {
		n++
		_, _, _, err = s.Append(convA, AppendInput{ClientMessageID: msgID(n), Role: "user", Content: strings.Repeat("x", 300)}, winDev)
	}
	if !errors.Is(err, ErrLimit) {
		t.Fatalf("per-conversation budget: %v after %d", err, n)
	}
	if size := fileSize(t, s.path(convA)); size > 2048 {
		t.Fatalf("log grew past its budget: %d", size)
	}
	// The store-wide budget holds across conversations.
	s2, _ := restartWith(storeDir(t), func(s *Store) { s.maxStoreBytes = 1500 })
	mustCreate(t, s2, convA, winDev)
	mustCreate(t, s2, convB, winDev)
	err = nil
	for n = 1; err == nil && n < 100; n++ {
		id := convA
		if n%2 == 0 {
			id = convB
		}
		_, _, _, err = s2.Append(id, AppendInput{ClientMessageID: msgID(n), Role: "user", Content: strings.Repeat("y", 200)}, winDev)
	}
	if !errors.Is(err, ErrLimit) || s2.total > 1500 {
		t.Fatalf("store budget: %v, total %d", err, s2.total)
	}
	// At start, a log above the per-conversation budget is not read.
	before, _ := os.ReadFile(s.path(convA))
	s3, _ := restartWith(dir, func(s *Store) { s.maxConvBytes = 512 })
	if _, err := s3.Get(convA); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("over-budget log at start = %v", err)
	}
	if after, _ := os.ReadFile(s.path(convA)); !bytes.Equal(before, after) {
		t.Fatal("over-budget log modified")
	}
	// Deleting it frees the budget.
	if purged, _, err := s3.Delete(convA, winDev); err != nil || !purged || s3.total != 0 {
		t.Fatalf("delete over-budget = %v %v total %d", purged, err, s3.total)
	}
}

// §4: a message page is bounded by bytes as well as by count.
func TestMessagePageIsBoundedByBytes(t *testing.T) {
	s, _ := restartWith(storeDir(t), func(s *Store) { s.maxPageBytes = 1000 })
	mustCreate(t, s, convA, winDev)
	for i := 1; i <= 5; i++ {
		mustAppend(t, s, convA, i, "user", strings.Repeat("z", 400), winDev)
	}
	page, _, more, _ := s.Messages(convA, 0, 0)
	if len(page) != 2 || !more {
		t.Fatalf("page = %d more %v", len(page), more)
	}
	// One message larger than the budget is still delivered alone.
	s.maxPageBytes = 10
	page, _, more, _ = s.Messages(convA, 4, 0)
	if len(page) != 1 || more {
		t.Fatalf("oversized single = %d more %v", len(page), more)
	}
}

// §4: the conversation list pages with a cursor, so a new client can find
// every conversation, not only the first page.
func TestListPagesThroughEveryConversation(t *testing.T) {
	s := open(t, storeDir(t))
	base := time.Date(2026, 12, 15, 9, 0, 0, 0, time.UTC)
	tick := 0
	s.now = func() time.Time { tick++; return base.Add(time.Duration(tick%4) * time.Second) } // ties included
	want := map[string]bool{}
	for i := 0; i < 11; i++ {
		id := fmt.Sprintf("%08x-0000-4000-8000-000000000000", i)
		mustCreate(t, s, id, winDev)
		want[id] = true
	}
	seen := map[string]bool{}
	cursor := ""
	var prev *Conversation
	for pages := 0; ; pages++ {
		page, next, more, err := s.List(3, cursor)
		if err != nil || pages > 10 {
			t.Fatalf("List: %v after %d pages", err, pages)
		}
		for _, c := range page {
			if seen[c.ID] {
				t.Fatalf("%s listed twice", c.ID)
			}
			if prev != nil && !listBefore(*prev, c) {
				t.Fatalf("order broken at %s", c.ID)
			}
			cc := c
			prev = &cc
			seen[c.ID] = true
		}
		if !more {
			if next != "" {
				t.Fatal("cursor on the last page")
			}
			break
		}
		cursor = next
	}
	if len(seen) != len(want) {
		t.Fatalf("listed %d of %d", len(seen), len(want))
	}
	for _, bad := range []string{"x", "1." + strings.ToUpper(convA), "01." + convA, "." + convA, "1.2." + convA} {
		if _, _, _, err := s.List(3, bad); err == nil {
			t.Errorf("cursor %q accepted", bad)
		}
	}
}

// P1.4: the seams the other tests observe are, by default, the real fsyncs;
// a no-op default would make every durability test above vacuous.
func TestDefaultSyncSeamsAreTheRealOnes(t *testing.T) {
	s := open(t, storeDir(t))
	if reflect.ValueOf(s.fileSync).Pointer() != reflect.ValueOf((*os.File).Sync).Pointer() {
		t.Fatal("default fileSync is not (*os.File).Sync")
	}
	if reflect.ValueOf(s.dirSync).Pointer() != reflect.ValueOf(syncDirectory).Pointer() {
		t.Fatal("default dirSync is not syncDirectory")
	}
	if runtime.GOOS != "windows" {
		if err := syncDirectory(filepath.Join(storeDir(t), "missing")); err == nil {
			t.Fatal("syncDirectory does not touch the directory")
		}
	}
}

func logBytesOnDisk(t *testing.T, dir string) int64 {
	t.Helper()
	entries, _ := os.ReadDir(dir)
	var n int64
	for _, e := range entries {
		if strings.HasSuffix(e.Name(), logSuffix) && ValidID(strings.TrimSuffix(e.Name(), logSuffix)) {
			info, _ := e.Info()
			n += info.Size()
		}
	}
	return n
}

// P1.5 (review 6347045898): a deleted log that could not be removed keeps its
// bytes in the store budget, also across a restart, and frees them only when
// the removal is durable.
func TestFailedPurgesStayInTheBudget(t *testing.T) {
	dir := storeDir(t)
	removeFails := true
	setup := func(s *Store) {
		s.maxStoreBytes = 4000
		s.fault = func(op string) error {
			if op == "remove" && removeFails {
				return errors.New("file in use")
			}
			return nil
		}
	}
	s, _ := restartWith(dir, setup)
	var err error
	cycles := 0
	for ; err == nil && cycles < 50; cycles++ {
		id := fmt.Sprintf("%08x-0000-4000-8000-000000000000", cycles)
		if _, _, err = s.Create(id, CreateInput{}, winDev); err != nil {
			break
		}
		if _, _, _, err = s.Append(id, AppendInput{ClientMessageID: msgID(1), Role: "user", Content: strings.Repeat("p", 500)}, winDev); err != nil {
			break
		}
		var purged bool
		if purged, _, err = s.Delete(id, winDev); err != nil || purged {
			t.Fatalf("cycle %d: delete = purged %v err %v", cycles, purged, err)
		}
		if _, _, err = s.Delete(id, winDev); err != nil { // repeated, still failing
			t.Fatal(err)
		}
	}
	if !errors.Is(err, ErrLimit) {
		t.Fatalf("create/fill/delete with failing purges never hit the budget: %v after %d cycles", err, cycles)
	}
	if disk := logBytesOnDisk(t, dir); s.total != disk || disk > 4000 {
		t.Fatalf("budget %d, on disk %d", s.total, disk)
	}
	// After a restart the unremoved logs still count.
	s2, _ := restartWith(dir, setup)
	if disk := logBytesOnDisk(t, dir); s2.total != disk || disk == 0 {
		t.Fatalf("after restart budget %d, on disk %d", s2.total, disk)
	}
	const fresh = "ffffffff-0000-4000-8000-000000000000"
	fill := func(s *Store) error {
		if _, _, err := s.Create(fresh, CreateInput{}, winDev); err != nil {
			return err
		}
		_, _, _, err := s.Append(fresh, AppendInput{ClientMessageID: msgID(1), Role: "user", Content: strings.Repeat("p", 500)}, winDev)
		return err
	}
	if err := fill(s2); !errors.Is(err, ErrLimit) {
		t.Fatalf("writing over budget after restart = %v", err)
	}
	// Once removal works, the budget comes back without any client action.
	removeFails = false
	if err := fill(s2); err != nil {
		t.Fatalf("writing after removals succeed = %v", err)
	}
	if disk := logBytesOnDisk(t, dir); s2.total != disk {
		t.Fatalf("after recovery budget %d, on disk %d", s2.total, disk)
	}
}

// P1.6 (review 6347045898): every id ever created is bounded, so the delete
// list cannot grow without limit; deleting always works; a deleted id is
// never reused, also across restart.
func TestDeletedIDsAreBoundedAndNeverReused(t *testing.T) {
	dir := storeDir(t)
	setup := func(s *Store) { s.maxIDs = 5 }
	s, _ := restartWith(dir, setup)
	id := func(i int) string { return fmt.Sprintf("%08x-0000-4000-8000-000000000000", i) }
	mustCreate(t, s, id(0), winDev) // stays live
	for i := 1; i <= 3; i++ {
		mustCreate(t, s, id(i), winDev)
		if _, _, err := s.Delete(id(i), winDev); err != nil {
			t.Fatal(err)
		}
	}
	mustCreate(t, s, id(4), winDev)
	if _, _, err := s.Create(id(5), CreateInput{}, winDev); !errors.Is(err, ErrLimit) {
		t.Fatalf("create past the id bound = %v", err)
	}
	// Deleting always works, also at the bound.
	for _, i := range []int{0, 4} {
		if _, _, err := s.Delete(id(i), winDev); err != nil {
			t.Fatalf("delete at the bound: %v", err)
		}
	}
	s2, _ := restartWith(dir, setup)
	if len(s2.tombs) != 5 {
		t.Fatalf("tombstones after restart = %d", len(s2.tombs))
	}
	raw, _ := os.ReadFile(filepath.Join(dir, tombstoneFile))
	if n := bytes.Count(raw, []byte("\n")); n != 5 {
		t.Fatalf("tombstone lines = %d", n)
	}
	for i := 0; i <= 4; i++ {
		if _, _, err := s2.Create(id(i), CreateInput{}, winDev); !errors.Is(err, ErrGone) {
			t.Fatalf("deleted id %d reused: %v", i, err)
		}
	}
	if _, _, err := s2.Create(id(6), CreateInput{}, winDev); !errors.Is(err, ErrLimit) {
		t.Fatalf("create after restart past the bound = %v", err)
	}
}

// P1.5 rest (review 6347780969): bytes that a failed write leaves behind
// because its undo also failed (append and create), combined with a failed
// purge, are counted before the next write; the disk never exceeds the budget.
func TestBytesLeftByFailedUndoAreCountedBeforeTheNextWrite(t *testing.T) {
	dir := storeDir(t)
	var syncFails, truncFails, removeFails bool
	setup := func(s *Store) {
		s.maxStoreBytes = 3000
		s.fileSync = func(f *os.File) error {
			if syncFails {
				return errors.New("fsync failed")
			}
			return f.Sync()
		}
		s.fault = func(op string) error {
			if (op == "truncate" && truncFails) || (op == "remove" && removeFails) {
				return errors.New("io error")
			}
			return nil
		}
	}
	s, _ := restartWith(dir, setup)
	mustCreate(t, s, convA, winDev)
	mustAppend(t, s, convA, 1, "user", "kort", winDev)

	syncFails, truncFails = true, true // append: fsync fails, undo fails
	if _, _, _, err := s.Append(convA, AppendInput{ClientMessageID: msgID(2), Role: "user", Content: strings.Repeat("L", 1200)}, winDev); err == nil {
		t.Fatal("poisoned append reported success")
	}
	truncFails, removeFails = false, true // create: fsync fails, undo (remove) fails
	const convC = "2d7a4b9c-3e4f-4a6b-8c1d-2e3f4a5b6c7d"
	if _, _, err := s.Create(convC, CreateInput{Title: strings.Repeat("c", 150)}, winDev); err == nil {
		t.Fatal("poisoned create reported success")
	}
	syncFails = false
	if purged, _, err := s.Delete(convA, winDev); err != nil || purged { // purge fails too
		t.Fatalf("delete = purged %v err %v", purged, err)
	}
	if disk := logBytesOnDisk(t, dir); disk < 1200 {
		t.Fatalf("precondition: left-behind bytes missing from disk (%d)", disk)
	}

	mustCreate(t, s, convB, winDev)
	var err error
	for n := 1; err == nil && n < 50; n++ {
		_, _, _, err = s.Append(convB, AppendInput{ClientMessageID: msgID(n), Role: "user", Content: strings.Repeat("b", 300)}, winDev)
	}
	if !errors.Is(err, ErrLimit) {
		t.Fatalf("filling never hit the budget: %v", err)
	}
	disk := logBytesOnDisk(t, dir)
	if disk > 3000 || s.total != disk {
		t.Fatalf("disk %d bytes against budget 3000; accounted %d", disk, s.total)
	}
	s2, _ := restartWith(dir, setup)
	if s2.total != logBytesOnDisk(t, dir) {
		t.Fatalf("after restart accounted %d, disk %d", s2.total, logBytesOnDisk(t, dir))
	}
}

// P1.5 rest: a size that cannot be read at start makes the budget unknown;
// writes are refused until a recount from disk succeeds.
func TestUnknownSizeRefusesWritesUntilRecounted(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	mustCreate(t, s, convB, winDev)
	statFails := true
	s2, err := restartWith(dir, func(s *Store) {
		s.statSize = func(p string) (int64, error) {
			if statFails && strings.Contains(p, convB) {
				return 0, errors.New("access denied")
			}
			return statFileSize(p)
		}
	})
	if err != nil {
		t.Fatal(err)
	}
	if _, _, _, err := s2.Append(convA, AppendInput{ClientMessageID: msgID(1), Role: "user", Content: "x"}, winDev); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("write with unknown budget = %v", err)
	}
	if _, _, err := s2.Create("2d7a4b9c-3e4f-4a6b-8c1d-2e3f4a5b6c7d", CreateInput{}, winDev); !errors.Is(err, ErrUnavailable) {
		t.Fatalf("create with unknown budget = %v", err)
	}
	statFails = false
	mustAppend(t, s2, convA, 1, "user", "x", winDev)
	if s2.total != logBytesOnDisk(t, dir) {
		t.Fatalf("after recount accounted %d, disk %d", s2.total, logBytesOnDisk(t, dir))
	}
}

// Review 6347780969, non-blocking: a delete list far beyond what this store
// can have written is not read into memory; duplicates delete nothing new.
func TestTombstoneListIsBoundedAtStart(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	if _, _, err := s.Delete(convA, winDev); err != nil {
		t.Fatal(err)
	}
	tp := filepath.Join(dir, tombstoneFile)
	line, _ := os.ReadFile(tp)
	if err := os.WriteFile(tp, bytes.Repeat(line, 3), 0o600); err != nil { // duplicates
		t.Fatal(err)
	}
	s2, err := restartWith(dir, func(s *Store) { s.maxIDs = 3 })
	if err != nil || len(s2.tombs) != 1 {
		t.Fatalf("duplicates: err %v, %d tombstones", err, len(s2.tombs))
	}
	if err := os.WriteFile(tp, bytes.Repeat(line, 40), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := restartWith(dir, func(s *Store) { s.maxIDs = 3 }); err == nil {
		t.Fatal("an oversized delete list was read")
	}
}

// ancestorChain is dir and every ancestor up to the file-system root,
// deepest first.
func ancestorChain(dir string) []string {
	var out []string
	for p := dir; ; p = filepath.Dir(p) {
		out = append(out, p)
		if filepath.Dir(p) == p {
			return out
		}
	}
}

func recordDirSyncs(synced *[]string) func(*Store) {
	return func(s *Store) {
		s.dirSync = func(d string) error { *synced = append(*synced, d); return nil }
	}
}

// Codex 4928730802 / ChatGPT 6351965835, 6352733992: Open syncs the whole
// ancestor chain up to the root, deepest first, for a new directory and for
// one that already exists.
func TestOpenMakesTheStoreDirectoryChainDurable(t *testing.T) {
	root := storeDir(t)
	dir := filepath.Join(root, "a", "b", "conversations")
	want := strings.Join(ancestorChain(dir), "|")
	var synced []string
	if _, err := restartWith(dir, recordDirSyncs(&synced)); err != nil {
		t.Fatal(err)
	}
	if got := strings.Join(synced, "|"); got != want {
		t.Fatalf("new dir synced\n%s\nwant\n%s", got, want)
	}
	synced = nil
	if _, err := restartWith(dir, recordDirSyncs(&synced)); err != nil {
		t.Fatal(err)
	}
	if got := strings.Join(synced, "|"); got != want {
		t.Fatalf("existing dir synced\n%s\nwant\n%s", got, want)
	}
}

// P1.7 (ChatGPT 6352733992): initialization interrupted after MkdirAll and
// before any sync, then retried with every directory already present: the
// retry still syncs every ancestor, including the ones a crash may have left
// non-durable.
func TestInterruptedInitializationIsMadeDurableOnRetry(t *testing.T) {
	root := storeDir(t)
	dir := filepath.Join(root, "a", "b", "conversations")
	// First attempt: directories created, every sync fails (the process
	// "stops" before any directory entry is durable).
	if _, err := restartWith(dir, func(s *Store) {
		s.dirSync = func(string) error { return errors.New("stopped before sync") }
	}); err == nil {
		t.Fatal("Open succeeded with no durable directory entry")
	}
	if _, err := os.Stat(dir); err != nil {
		t.Fatalf("precondition: directories should exist: %v", err)
	}
	var synced []string
	if _, err := restartWith(dir, recordDirSyncs(&synced)); err != nil {
		t.Fatal(err)
	}
	has := map[string]bool{}
	for _, d := range synced {
		has[d] = true
	}
	for _, d := range []string{dir, filepath.Join(root, "a", "b"), filepath.Join(root, "a"), root} {
		if !has[d] {
			t.Errorf("retry did not sync %s; synced %v", d, synced)
		}
	}
	// A failure anywhere in the chain fails Open.
	for _, d := range ancestorChain(dir) {
		d := d
		if _, err := restartWith(dir, func(s *Store) {
			s.dirSync = func(p string) error {
				if p == d {
					return errors.New("dir fsync failed")
				}
				return nil
			}
		}); err == nil {
			t.Errorf("Open succeeded although %s could not be synced", d)
		}
	}
}

// Review 6350085093 (non-blocking): an unreadable delete-list size refuses to
// open instead of skipping the bound.
func TestUnreadableTombstoneSizeRefusesToOpen(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	if _, _, err := s.Delete(convA, winDev); err != nil {
		t.Fatal(err)
	}
	denied := errors.New("access denied")
	_, err := restartWith(dir, func(s *Store) {
		s.statSize = func(p string) (int64, error) {
			if strings.HasSuffix(p, tombstoneFile) {
				return 0, denied
			}
			return statFileSize(p)
		}
	})
	// The injected error itself must be the reason, so an Open that fails
	// for any other cause does not pass this test (review on #2601).
	if !errors.Is(err, denied) {
		t.Fatalf("Open = %v, want the unreadable delete-list size to refuse it", err)
	}
}
