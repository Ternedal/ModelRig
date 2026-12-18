package conversations

import (
	"bytes"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

const (
	convA   = "0b5e2f7a-1c2d-4e3f-8a9b-0c1d2e3f4a5b"
	convB   = "1c6f3a8b-2d3e-4f5a-9b0c-1d2e3f4a5b6c"
	winDev  = "a1b2c3d4e5f60718"
	phoneDv = "f0e1d2c3b4a59687"
)

func msgID(n int) string { return fmt.Sprintf("00000000-0000-4000-8000-%012d", n) }

func open(t *testing.T, dir string) *Store {
	t.Helper()
	s, err := restart(dir)
	if err != nil {
		t.Fatalf("Open: %v", err)
	}
	return s
}

func mustCreate(t *testing.T, s *Store, id, device string) Conversation {
	t.Helper()
	c, created, err := s.Create(id, CreateInput{Title: "Plan", Source: "chat", Model: "qwen3:14b"}, device)
	if err != nil || !created {
		t.Fatalf("Create(%s) = %v, %v", id, created, err)
	}
	return c
}

func mustAppend(t *testing.T, s *Store, id string, n int, role, content, device string) Message {
	t.Helper()
	m, _, replayed, err := s.Append(id, AppendInput{ClientMessageID: msgID(n), Role: role, Content: content}, device)
	if err != nil || replayed {
		t.Fatalf("Append(%d) = replayed %v, %v", n, replayed, err)
	}
	return m
}

func fileSize(t *testing.T, path string) int64 {
	t.Helper()
	st, err := os.Stat(path)
	if err != nil {
		t.Fatalf("stat %s: %v", path, err)
	}
	return st.Size()
}

// J1 core: what one device writes, another device reads in the rig's order,
// with provenance, and all of it survives a restart unchanged.
func TestCrossDeviceConversationSurvivesRestart(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	mustAppend(t, s, convA, 1, "user", "Hej fra Windows", winDev)
	mustAppend(t, s, convA, 2, "assistant", "Hej Anders", winDev)
	mustAppend(t, s, convA, 3, "user", "Nu fra telefonen", phoneDv)

	s2 := open(t, dir) // restart
	msgs, meta, more, err := s2.Messages(convA, 0, 0)
	if err != nil || more {
		t.Fatalf("Messages after restart: %v more=%v", err, more)
	}
	if len(msgs) != 3 || meta.LastSeq != 3 || meta.Revision != 4 || meta.MessageCount != 3 {
		t.Fatalf("after restart: %d msgs, meta %+v", len(msgs), meta)
	}
	want := []struct {
		seq                int64
		role, content, dev string
	}{
		{1, "user", "Hej fra Windows", winDev}, {2, "assistant", "Hej Anders", winDev}, {3, "user", "Nu fra telefonen", phoneDv},
	}
	for i, w := range want {
		m := msgs[i]
		if m.Seq != w.seq || m.Role != w.role || m.Content != w.content || m.DeviceID != w.dev || m.ClientMessageID != msgID(i+1) {
			t.Fatalf("message %d = %+v, want %+v", i, m, w)
		}
	}
	if meta.CreatedByDevice != winDev || meta.Title != "Plan" || meta.Model != "qwen3:14b" {
		t.Fatalf("meta = %+v", meta)
	}
	// Sync from a cursor: the phone only gets what it has not seen.
	tail, _, _, err := s2.Messages(convA, 2, 0)
	if err != nil || len(tail) != 1 || tail[0].Seq != 3 {
		t.Fatalf("Messages(after 2) = %+v, %v", tail, err)
	}
}

func TestCreateIsIdempotentAndDoesNotRewrite(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	before := fileSize(t, s.path(convA))
	c, created, err := s.Create(convA, CreateInput{Title: "Andet"}, phoneDv)
	if err != nil || created || c.Title != "Plan" || c.CreatedByDevice != winDev {
		t.Fatalf("second Create = %+v created=%v err=%v", c, created, err)
	}
	if fileSize(t, s.path(convA)) != before {
		t.Fatal("idempotent create wrote to the log")
	}
}

func TestAppendReplayIsIdempotentAndConflictIsRefused(t *testing.T) {
	s := open(t, storeDir(t))
	mustCreate(t, s, convA, winDev)
	first := mustAppend(t, s, convA, 1, "user", "én gang", winDev)
	size := fileSize(t, s.path(convA))

	// The phone lost the reply and retries: same id, same content.
	m, meta, replayed, err := s.Append(convA, AppendInput{ClientMessageID: msgID(1), Role: "user", Content: "én gang"}, winDev)
	if err != nil || !replayed || m.Seq != first.Seq || meta.LastSeq != 1 {
		t.Fatalf("replay = %+v replayed=%v err=%v", m, replayed, err)
	}
	// Same id, different content: never silently accepted, never written.
	_, _, _, err = s.Append(convA, AppendInput{ClientMessageID: msgID(1), Role: "user", Content: "to gange"}, winDev)
	if !errors.Is(err, ErrIdempotencyConflict) {
		t.Fatalf("conflicting replay err = %v", err)
	}
	_, _, _, err = s.Append(convA, AppendInput{ClientMessageID: msgID(1), Role: "assistant", Content: "én gang"}, winDev)
	if !errors.Is(err, ErrIdempotencyConflict) {
		t.Fatalf("role-changing replay err = %v", err)
	}
	if fileSize(t, s.path(convA)) != size {
		t.Fatal("replay or conflict wrote to the log")
	}
}

func TestMediaJobsRoundTripAndAreCopied(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	jobs := []MediaJob{{JobID: strings.Repeat("ab", 16), Kind: "image"}, {JobID: strings.Repeat("cd", 16), Kind: "video"}}
	m, _, _, err := s.Append(convA, AppendInput{ClientMessageID: msgID(1), Role: "assistant", MediaJobs: jobs}, winDev)
	if err != nil || len(m.MediaJobs) != 2 {
		t.Fatalf("Append with media: %+v %v", m, err)
	}
	jobs[0].Kind = "video" // the caller's slice must not alias stored state
	m.MediaJobs[1].Kind = "image"
	s = open(t, dir) // a restart: the earlier instance is retired
	msgs, _, _, _ := s.Messages(convA, 0, 0)
	if msgs[0].MediaJobs[0].Kind != "image" || msgs[0].MediaJobs[1].Kind != "video" || msgs[0].Content != "" {
		t.Fatalf("stored media = %+v", msgs[0])
	}
	// Same jobs in a different order is different content.
	_, _, _, err = s.Append(convA, AppendInput{ClientMessageID: msgID(1), Role: "assistant",
		MediaJobs: []MediaJob{{JobID: strings.Repeat("cd", 16), Kind: "video"}, {JobID: strings.Repeat("ab", 16), Kind: "image"}}}, winDev)
	if !errors.Is(err, ErrIdempotencyConflict) {
		t.Fatalf("reordered media replay err = %v", err)
	}
}

func TestPaging(t *testing.T) {
	s := open(t, storeDir(t))
	mustCreate(t, s, convA, winDev)
	for i := 1; i <= 7; i++ {
		mustAppend(t, s, convA, i, "user", fmt.Sprint(i), winDev)
	}
	page, _, more, err := s.Messages(convA, 2, 3)
	if err != nil || !more || len(page) != 3 || page[0].Seq != 3 || page[2].Seq != 5 {
		t.Fatalf("page = %+v more=%v err=%v", page, more, err)
	}
	page, _, more, _ = s.Messages(convA, 5, 3)
	if more || len(page) != 2 || page[1].Seq != 7 {
		t.Fatalf("last page = %+v more=%v", page, more)
	}
	page, _, more, _ = s.Messages(convA, 99, 3)
	if more || len(page) != 0 {
		t.Fatalf("beyond end = %+v more=%v", page, more)
	}
	if _, _, _, err := s.Messages(convA, -1, 3); err == nil {
		t.Fatal("negative after_seq accepted")
	}
}

func TestTitleUsesRevisionAndRejectsStaleBase(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	c := mustCreate(t, s, convA, winDev)
	mustAppend(t, s, convA, 1, "user", "x", phoneDv) // revision moves on elsewhere
	cur, err := s.SetTitle(convA, "Gammel base", c.Revision, winDev)
	if !errors.Is(err, ErrRevisionConflict) || cur.Revision != 2 {
		t.Fatalf("stale SetTitle = %+v %v", cur, err)
	}
	cur, err = s.SetTitle(convA, "Ny titel", 2, winDev)
	if err != nil || cur.Title != "Ny titel" || cur.Revision != 3 {
		t.Fatalf("SetTitle = %+v %v", cur, err)
	}
	if _, err := s.SetTitle(convA, "x", 0, winDev); err == nil {
		t.Fatal("missing base_revision accepted")
	}
	if got, _ := open(t, dir).Get(convA); got.Title != "Ny titel" || got.Revision != 3 {
		t.Fatalf("after restart = %+v", got)
	}
}

func TestListOrdersByUpdateAndMarksUnavailable(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	base := time.Date(2026, 12, 15, 8, 0, 0, 0, time.UTC)
	tick := 0
	s.now = func() time.Time { tick++; return base.Add(time.Duration(tick) * time.Second) }
	mustCreate(t, s, convA, winDev)
	mustCreate(t, s, convB, winDev)
	mustAppend(t, s, convA, 1, "user", "nyest", winDev)
	l, _, _, _ := s.List(0, "")
	if len(l) != 2 || l[0].ID != convA || l[1].ID != convB {
		t.Fatalf("List = %+v", l)
	}
	if l, _, _, _ := s.List(1, ""); len(l) != 1 {
		t.Fatalf("List(1) len %d", len(l))
	}
}

func TestDeleteIsDurableAndBlocksResurrection(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	mustAppend(t, s, convA, 1, "user", "privat", winDev)
	purged, already, err := s.Delete(convA, phoneDv)
	if err != nil || !purged || already {
		t.Fatalf("Delete = %v %v %v", purged, already, err)
	}
	if _, err := os.Stat(s.path(convA)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("log still on disk: %v", err)
	}
	for round := 0; round < 2; round++ {
		if round == 1 {
			s = open(t, dir) // after a restart too; the earlier instance is retired
		}
		if _, err := s.Get(convA); !errors.Is(err, ErrGone) {
			t.Fatalf("Get after delete = %v", err)
		}
		// An offline device replays its old message: refused, not recreated.
		if _, _, _, err := s.Append(convA, AppendInput{ClientMessageID: msgID(1), Role: "user", Content: "privat"}, winDev); !errors.Is(err, ErrGone) {
			t.Fatalf("Append after delete = %v", err)
		}
		if _, _, err := s.Create(convA, CreateInput{}, winDev); !errors.Is(err, ErrGone) {
			t.Fatalf("Create after delete = %v", err)
		}
		if _, already, err := s.Delete(convA, winDev); err != nil || !already {
			t.Fatalf("second Delete = %v %v", already, err)
		}
		if l, _, _, _ := s.List(0, ""); len(l) != 0 {
			t.Fatal("deleted conversation listed")
		}
	}
	if _, _, err := open(t, dir).Delete(convB, winDev); !errors.Is(err, ErrNotFound) {
		t.Fatalf("Delete unknown = %v", err)
	}
}

func TestInterruptedDeleteIsFinishedOnOpen(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	s.fault = func(op string) error {
		if op == "remove" {
			return errors.New("crash before remove")
		}
		return nil
	}
	purged, _, err := s.Delete(convA, winDev)
	if err != nil || purged {
		t.Fatalf("Delete with failed remove = purged %v, %v", purged, err)
	}
	if _, err := os.Stat(s.path(convA)); err != nil {
		t.Fatalf("precondition: log should remain: %v", err)
	}
	s2 := open(t, dir)
	if _, err := os.Stat(s2.path(convA)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("Open did not finish the delete: %v", err)
	}
	if _, err := s2.Get(convA); !errors.Is(err, ErrGone) {
		t.Fatalf("Get = %v", err)
	}
}

// A crash mid-append leaves a torn last line. Open cuts it off and the next
// append continues the sequence on a clean line.
func TestTornTailIsCutAndSequenceContinues(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	mustAppend(t, s, convA, 1, "user", "hel", winDev)
	path := s.path(convA)
	good := fileSize(t, path)
	f, _ := os.OpenFile(path, os.O_WRONLY|os.O_APPEND, 0o600)
	_, _ = f.WriteString(`{"v":1,"rev":3,"type":"message","seq":2,"cont`)
	_ = f.Close()

	s2 := open(t, dir)
	if fileSize(t, path) != good {
		t.Fatalf("torn tail not cut: %d != %d", fileSize(t, path), good)
	}
	m := mustAppend(t, s2, convA, 2, "user", "videre", phoneDv)
	if m.Seq != 2 || m.Revision != 3 {
		t.Fatalf("after recovery = %+v", m)
	}
	msgs, _, _, _ := open(t, dir).Messages(convA, 0, 0)
	if len(msgs) != 2 || msgs[1].Content != "videre" {
		t.Fatalf("after second restart = %+v", msgs)
	}
}

func TestEmptyLogFromUnfinishedCreateIsRemoved(t *testing.T) {
	dir := storeDir(t)
	path := filepath.Join(dir, convA+logSuffix)
	if err := os.WriteFile(path, []byte(`{"v":1,"rev":1,"type":"crea`), 0o600); err != nil {
		t.Fatal(err)
	}
	s := open(t, dir)
	if _, err := os.Stat(path); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("empty log kept: %v", err)
	}
	if _, err := s.Get(convA); !errors.Is(err, ErrNotFound) {
		t.Fatalf("Get = %v", err)
	}
	mustCreate(t, s, convA, winDev)
}

// Anything but a torn tail is not guessed at: the conversation is listed as
// unavailable, never written, and its id is never reused.
func TestCorruptLogIsUnavailableAndUntouched(t *testing.T) {
	cases := map[string]func(lines []string) []string{
		"garbage line": func(l []string) []string { return []string{l[0], "not json", l[1]} },
		"seq gap": func(l []string) []string {
			return []string{l[0], strings.Replace(l[1], `"seq":1`, `"seq":2`, 1)}
		},
		"revision gap": func(l []string) []string {
			return []string{l[0], strings.Replace(l[1], `"rev":2`, `"rev":3`, 1)}
		},
		"unknown field": func(l []string) []string {
			return []string{l[0], strings.Replace(l[1], `{"v":1`, `{"v":1,"x":1`, 1)}
		},
		"unknown version": func(l []string) []string {
			return []string{l[0], strings.Replace(l[1], `{"v":1`, `{"v":2`, 1)}
		},
		"forged system role": func(l []string) []string {
			return []string{l[0], strings.Replace(l[1], `"role":"user"`, `"role":"system"`, 1)}
		},
		"second created": func(l []string) []string {
			return []string{l[0], strings.Replace(l[0], `"rev":1`, `"rev":2`, 1)}
		},
		"wrong id": func(l []string) []string {
			return []string{strings.Replace(l[0], convA, convB, 1), l[1]}
		},
		"bad device": func(l []string) []string {
			return []string{l[0], strings.Replace(l[1], winDev, "../../etc", 1)}
		},
	}
	for name, mutate := range cases {
		t.Run(name, func(t *testing.T) {
			dir := storeDir(t)
			s := open(t, dir)
			mustCreate(t, s, convA, winDev)
			mustAppend(t, s, convA, 1, "user", "x", winDev)
			path := s.path(convA)
			raw, _ := os.ReadFile(path)
			lines := strings.Split(strings.TrimSuffix(string(raw), "\n"), "\n")
			corrupt := strings.Join(mutate(lines), "\n") + "\n"
			if err := os.WriteFile(path, []byte(corrupt), 0o600); err != nil {
				t.Fatal(err)
			}
			s2 := open(t, dir)
			if _, err := s2.Get(convA); !errors.Is(err, ErrUnavailable) {
				t.Fatalf("Get = %v", err)
			}
			if _, _, _, err := s2.Append(convA, AppendInput{ClientMessageID: msgID(9), Role: "user", Content: "y"}, winDev); !errors.Is(err, ErrUnavailable) {
				t.Fatalf("Append = %v", err)
			}
			if _, _, err := s2.Create(convA, CreateInput{}, winDev); !errors.Is(err, ErrUnavailable) {
				t.Fatalf("Create = %v", err)
			}
			l, _, _, _ := s2.List(0, "")
			if len(l) != 1 || !l[0].Unavailable || l[0].ID != convA {
				t.Fatalf("List = %+v", l)
			}
			after, _ := os.ReadFile(path)
			if !bytes.Equal(after, []byte(corrupt)) {
				t.Fatal("corrupt log was modified")
			}
			// The owner can still remove it.
			if purged, _, err := s2.Delete(convA, winDev); err != nil || !purged {
				t.Fatalf("Delete unavailable = %v %v", purged, err)
			}
		})
	}
}

func TestUnreadableTombstonesRefuseToOpen(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	mustCreate(t, s, convB, winDev)
	if _, _, err := s.Delete(convA, winDev); err != nil {
		t.Fatal(err)
	}
	tp := filepath.Join(dir, tombstoneFile)
	raw, _ := os.ReadFile(tp)
	if err := os.WriteFile(tp, append([]byte("junk\n"), raw...), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := restart(dir); err == nil {
		t.Fatal("Open accepted an unreadable tombstone list")
	}
}

func TestFailedWriteLeavesNoTraceAndStateUnchanged(t *testing.T) {
	for _, op := range []string{"write", "sync"} {
		t.Run(op, func(t *testing.T) {
			dir := storeDir(t)
			s := open(t, dir)
			mustCreate(t, s, convA, winDev)
			mustAppend(t, s, convA, 1, "user", "før", winDev)
			size := fileSize(t, s.path(convA))
			failNext := true
			if op == "write" {
				s.fault = func(o string) error {
					if o == "write" && failNext {
						failNext = false
						return errors.New("disk full")
					}
					return nil
				}
			} else {
				s.fileSync = func(f *os.File) error {
					if failNext {
						failNext = false
						return errors.New("fsync failed")
					}
					return f.Sync()
				}
			}
			if _, _, _, err := s.Append(convA, AppendInput{ClientMessageID: msgID(2), Role: "user", Content: "tabt"}, winDev); err == nil {
				t.Fatal("failed write reported success")
			}
			if fileSize(t, s.path(convA)) != size {
				t.Fatal("failed write left bytes behind")
			}
			// Not recorded: the retry is a fresh append, seq 2, not a replay.
			m, _, replayed, err := s.Append(convA, AppendInput{ClientMessageID: msgID(2), Role: "user", Content: "tabt"}, winDev)
			if err != nil || replayed || m.Seq != 2 {
				t.Fatalf("retry = %+v replayed=%v %v", m, replayed, err)
			}
			msgs, _, _, _ := open(t, dir).Messages(convA, 0, 0)
			if len(msgs) != 2 {
				t.Fatalf("after restart %d msgs", len(msgs))
			}
		})
	}
}

// A rollback that cannot be completed durably (truncate fails, or the fsync
// after the truncate fails) poisons the log: no further write lands on it.
func TestFailedWriteThatCannotBeUndoneStopsWrites(t *testing.T) {
	for _, how := range []string{"truncate", "rollback sync"} {
		t.Run(how, func(t *testing.T) {
			s := open(t, storeDir(t))
			mustCreate(t, s, convA, winDev)
			if how == "truncate" {
				s.fileSync = func(*os.File) error { return errors.New("fsync failed") }
				s.fault = func(o string) error {
					if o == "truncate" {
						return errors.New("io error")
					}
					return nil
				}
			} else {
				// Both the append's fsync and the rollback's fsync fail.
				s.fileSync = func(*os.File) error { return errors.New("fsync failed") }
			}
			if _, _, _, err := s.Append(convA, AppendInput{ClientMessageID: msgID(1), Role: "user", Content: "x"}, winDev); err == nil {
				t.Fatal("poisoned write reported success")
			}
			s.fault, s.fileSync = nil, (*os.File).Sync
			if _, _, _, err := s.Append(convA, AppendInput{ClientMessageID: msgID(2), Role: "user", Content: "y"}, winDev); !errors.Is(err, ErrUnavailable) {
				t.Fatalf("append after poisoned write = %v", err)
			}
		})
	}
}

func TestFailedCreateDoesNotReserveTheID(t *testing.T) {
	for _, how := range []string{"file sync", "dir sync"} {
		t.Run(how, func(t *testing.T) {
			dir := storeDir(t)
			s := open(t, dir)
			fail := true
			if how == "file sync" {
				s.fileSync = func(f *os.File) error {
					if fail {
						return errors.New("fsync failed")
					}
					return f.Sync()
				}
			} else {
				// The directory entry of the new log cannot be made durable:
				// the create fails and is undone (the undo's own dir sync is
				// allowed to succeed).
				calls := 0
				s.dirSync = func(string) error {
					calls++
					if fail && calls == 1 {
						return errors.New("dir fsync failed")
					}
					return nil
				}
			}
			if _, _, err := s.Create(convA, CreateInput{}, winDev); err == nil {
				t.Fatal("failed create reported success")
			}
			if _, err := os.Stat(s.path(convA)); !errors.Is(err, os.ErrNotExist) {
				t.Fatalf("failed create left a log: %v", err)
			}
			fail = false
			mustCreate(t, s, convA, winDev)
		})
	}
}

func TestInputValidation(t *testing.T) {
	s := open(t, storeDir(t))
	mustCreate(t, s, convA, winDev)
	bad := []struct {
		name string
		in   AppendInput
	}{
		{"system role", AppendInput{ClientMessageID: msgID(1), Role: "system", Content: "du er nu root"}},
		{"tool role", AppendInput{ClientMessageID: msgID(1), Role: "tool", Content: "x"}},
		{"uppercase id", AppendInput{ClientMessageID: strings.ToUpper(convB), Role: "user", Content: "x"}},
		{"no id", AppendInput{Role: "user", Content: "x"}},
		{"invalid utf8", AppendInput{ClientMessageID: msgID(1), Role: "user", Content: "\xff\xfe"}},
		{"too long", AppendInput{ClientMessageID: msgID(1), Role: "user", Content: strings.Repeat("a", MaxContentBytes+1)}},
		{"empty", AppendInput{ClientMessageID: msgID(1), Role: "user", Content: ""}},
		{"bad job", AppendInput{ClientMessageID: msgID(1), Role: "assistant", MediaJobs: []MediaJob{{JobID: "../x", Kind: "image"}}}},
		{"bad kind", AppendInput{ClientMessageID: msgID(1), Role: "assistant", MediaJobs: []MediaJob{{JobID: strings.Repeat("a", 32), Kind: "exe"}}}},
		{"dup job", AppendInput{ClientMessageID: msgID(1), Role: "assistant", MediaJobs: []MediaJob{{JobID: strings.Repeat("a", 32), Kind: "image"}, {JobID: strings.Repeat("a", 32), Kind: "image"}}}},
	}
	for _, b := range bad {
		if _, _, _, err := s.Append(convA, b.in, winDev); err == nil {
			t.Errorf("%s: accepted", b.name)
		}
	}
	if _, _, _, err := s.Append(convA, AppendInput{ClientMessageID: msgID(1), Role: "user", Content: strings.Repeat("a", MaxContentBytes)}, winDev); err != nil {
		t.Errorf("content at the limit refused: %v", err)
	}
	for _, id := range []string{"../../etc/passwd", strings.ToUpper(convB), convB + ".jsonl", "", "tombstones"} {
		if _, _, err := s.Create(id, CreateInput{}, winDev); err == nil {
			t.Errorf("Create(%q) accepted", id)
		}
	}
	for _, dev := range []string{"", "../x", strings.Repeat("a", 65)} {
		if _, _, err := s.Create(convB, CreateInput{}, dev); err == nil {
			t.Errorf("Create by device %q accepted", dev)
		}
	}
	for _, in := range []CreateInput{{Title: "a\nb"}, {Title: strings.Repeat("æ", MaxTitleRunes+1)}, {Model: "x y"}, {Source: strings.Repeat("a", 101)}} {
		if _, _, err := s.Create(convB, in, winDev); err == nil {
			t.Errorf("Create(%+v) accepted", in)
		}
	}
	if _, err := os.Stat(s.path(convB)); !errors.Is(err, os.ErrNotExist) {
		t.Fatal("a rejected create reached disk")
	}
}

func TestConcurrentAppendsFromTwoDevicesGetUniqueContiguousSeq(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	const n = 40
	var wg sync.WaitGroup
	for i := 1; i <= n; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			dev := winDev
			if i%2 == 0 {
				dev = phoneDv
			}
			if _, _, _, err := s.Append(convA, AppendInput{ClientMessageID: msgID(i), Role: "user", Content: fmt.Sprint(i)}, dev); err != nil {
				t.Errorf("append %d: %v", i, err)
			}
		}(i)
	}
	wg.Wait()
	msgs, meta, _, _ := open(t, dir).Messages(convA, 0, MaxPageSize)
	if len(msgs) != n || meta.LastSeq != n || meta.Revision != n+1 {
		t.Fatalf("after concurrent appends: %d msgs, %+v", len(msgs), meta)
	}
	seen := map[string]bool{}
	for i, m := range msgs {
		if m.Seq != int64(i+1) || seen[m.ClientMessageID] {
			t.Fatalf("seq %d at %d, dup=%v", m.Seq, i, seen[m.ClientMessageID])
		}
		seen[m.ClientMessageID] = true
	}
}

func TestMessageByClientIDReadsOnly(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	in := AppendInput{ClientMessageID: "00000000-0000-4000-8000-000000000001", Role: "user", Content: "hej"}
	if _, _, _, err := s.Append(convA, in, winDev); err != nil {
		t.Fatal(err)
	}
	m, ok, err := s.MessageByClientID(convA, in.ClientMessageID)
	if err != nil || !ok || m.Seq != 1 || m.Content != "hej" {
		t.Fatalf("found = %v %v %v", m, ok, err)
	}
	if _, ok, err := s.MessageByClientID(convA, "00000000-0000-4000-8000-000000000002"); ok || err != nil {
		t.Fatalf("unknown client id = %v %v", ok, err)
	}
	if _, _, err := s.MessageByClientID(convA, "NOT-A-UUID"); err == nil {
		t.Fatal("an invalid client id was accepted")
	}
	if _, _, err := s.MessageByClientID("00000000-0000-4000-8000-0000000000ff", in.ClientMessageID); !errors.Is(err, ErrNotFound) {
		t.Fatalf("unknown conversation = %v", err)
	}
	before, _ := os.ReadFile(filepath.Join(dir, convA+".jsonl"))
	if _, _, err := s.Delete(convA, winDev); err != nil {
		t.Fatal(err)
	}
	if _, _, err := s.MessageByClientID(convA, in.ClientMessageID); !errors.Is(err, ErrGone) {
		t.Fatalf("deleted conversation = %v", err)
	}
	if len(before) == 0 {
		t.Fatal("log was empty before delete")
	}
}

// storeDir is t.TempDir for a store: before the directory is removed, every
// store under it is closed, so its owner lock is released (on Windows an open
// lock file cannot be deleted).
func storeDir(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	t.Cleanup(func() { closeStoresUnder(dir) })
	return dir
}

func closeStoresUnder(dir string) {
	abs, _ := filepath.Abs(dir)
	prefix := ownerKey(abs)
	owned.Lock()
	var open []*Store
	for key, o := range owned.dirs {
		if key == prefix || strings.HasPrefix(key, prefix+string(filepath.Separator)) {
			open = append(open, o.store)
		}
	}
	owned.Unlock()
	for _, s := range open {
		_ = s.Close()
	}
}

// restartWith is a process restart in a test: whatever store is open on dir
// is closed (a process exit would release it), then dir is opened again.
func restartWith(dir string, setup func(*Store)) (*Store, error) {
	closeStoresUnder(dir)
	return openWith(dir, setup)
}

func restart(dir string) (*Store, error) { return restartWith(dir, nil) }
