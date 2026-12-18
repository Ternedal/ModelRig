package conversations

import (
	"errors"
	"os"
	"testing"
)

// U1-S2b-3: AppendPair records both messages of a voice turn or neither.

func pair(n int, user, reply string) (AppendInput, AppendInput) {
	return AppendInput{ClientMessageID: msgID(n), Role: "user", Content: user},
		AppendInput{ClientMessageID: msgID(n + 1), Role: "assistant", Content: reply}
}

func TestAppendPairWritesBothAndSurvivesARestart(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	u, a := pair(1, "Hvad er klokken?", "Klokken er 14.")
	m1, m2, err := s.AppendPair(convA, u, a, winDev)
	if err != nil || m1.Seq != 1 || m2.Seq != 2 || m2.Revision != m1.Revision+1 {
		t.Fatalf("AppendPair = %+v %+v %v", m1, m2, err)
	}
	s.Close()
	s2 := open(t, dir)
	msgs, _, _, err := s2.Messages(convA, 0, 10)
	if err != nil || len(msgs) != 2 || msgs[0].Content != "Hvad er klokken?" || msgs[1].Content != "Klokken er 14." {
		t.Fatalf("after restart = %+v %v", msgs, err)
	}
}

func TestAppendPairIsIdempotentAndCompletesAHalf(t *testing.T) {
	s := open(t, storeDir(t))
	mustCreate(t, s, convA, winDev)
	u, a := pair(1, "q", "svar")
	if _, _, _, err := s.Append(convA, u, winDev); err != nil {
		t.Fatal(err)
	}
	// Only the first is there: the second is appended alone.
	if _, m2, err := s.AppendPair(convA, u, a, winDev); err != nil || m2.Seq != 2 {
		t.Fatalf("complete the half = %+v %v", m2, err)
	}
	// Both there unchanged: returned, nothing written.
	before := fileSize(t, s.path(convA))
	if _, _, err := s.AppendPair(convA, u, a, winDev); err != nil || fileSize(t, s.path(convA)) != before {
		t.Fatalf("replay = %v (size %d → %d)", err, before, fileSize(t, s.path(convA)))
	}
	// Changed text: a conflict, nothing written.
	other := a
	other.Content = "andet"
	if _, _, err := s.AppendPair(convA, u, other, winDev); !errors.Is(err, ErrIdempotencyConflict) || fileSize(t, s.path(convA)) != before {
		t.Fatalf("changed = %v", err)
	}
	// The second without the first: a conflict.
	u3, a3 := pair(10, "x", "y")
	if _, _, _, err := s.Append(convA, a3, winDev); err != nil {
		t.Fatal(err)
	}
	if _, _, err := s.AppendPair(convA, u3, a3, winDev); !errors.Is(err, ErrIdempotencyConflict) {
		t.Fatalf("reply without user = %v", err)
	}
	if _, _, err := s.AppendPair(convA, u3, u3, winDev); err == nil {
		t.Fatal("the same id twice was accepted")
	}
}

// Room for one message only: neither is written.
func TestAppendPairOverBudgetWritesNothing(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	size := fileSize(t, s.path(convA))
	s.Close()
	s2, err := restartWith(dir, func(s *Store) { s.maxConvBytes = size + 400 })
	if err != nil {
		t.Fatal(err)
	}
	u, a := pair(1, "kort", "svar "+string(bytesOf('x', 300)))
	if _, _, err := s2.AppendPair(convA, u, a, winDev); !errors.Is(err, ErrLimit) {
		t.Fatalf("over budget = %v", err)
	}
	if fileSize(t, s2.path(convA)) != size {
		t.Fatal("something was written")
	}
	// The user message alone fits: proves the pair, not each message, was refused.
	if _, _, _, err := s2.Append(convA, u, winDev); err != nil {
		t.Fatalf("one message should fit: %v", err)
	}
	// Message-count limit counts both.
	msgs, _, _, _ := s2.Messages(convA, 0, 10)
	if len(msgs) != 1 {
		t.Fatalf("messages = %d", len(msgs))
	}
}

// A failed write or sync writes neither, and the store keeps working.
func TestAppendPairFailedWriteWritesNothing(t *testing.T) {
	for _, op := range []string{"write", "sync"} {
		t.Run(op, func(t *testing.T) {
			dir := storeDir(t)
			s := open(t, dir)
			mustCreate(t, s, convA, winDev)
			size := fileSize(t, s.path(convA))
			fail := true
			if op == "write" {
				s.fault = func(o string) error {
					if o == op && fail {
						return errors.New("disk")
					}
					return nil
				}
			} else {
				s.fileSync = func(f *os.File) error {
					if fail {
						return errors.New("fsync failed")
					}
					return f.Sync()
				}
			}
			u, a := pair(1, "q", "svar")
			if _, _, err := s.AppendPair(convA, u, a, winDev); err == nil {
				t.Fatal("a failed write succeeded")
			}
			if fileSize(t, s.path(convA)) != size {
				t.Fatal("bytes were left behind")
			}
			msgs, _, _, _ := s.Messages(convA, 0, 10)
			if len(msgs) != 0 {
				t.Fatalf("messages in memory = %+v", msgs)
			}
			fail = false
			if op == "sync" {
				// A failed fsync leaves the log unavailable until a restart (the
				// store's existing rule); after it, neither message is there.
				s.Close()
				s2 := open(t, dir)
				if msgs, _, _, _ := s2.Messages(convA, 0, 10); len(msgs) != 0 {
					t.Fatalf("after restart = %+v", msgs)
				}
				return
			}
			if _, _, err := s.AppendPair(convA, u, a, winDev); err != nil {
				t.Fatalf("after the fault = %v", err)
			}
			s.Close()
			s2 := open(t, dir)
			if msgs, _, _, _ := s2.Messages(convA, 0, 10); len(msgs) != 2 {
				t.Fatalf("after restart = %d", len(msgs))
			}
		})
	}
}

func bytesOf(b byte, n int) []byte {
	out := make([]byte, n)
	for i := range out {
		out[i] = b
	}
	return out
}

// The guarantee Anders accepted 18/12 (#2628 P2.1): a crash inside the one
// write can leave the transcript without its reply (a torn second line is cut
// at the next start, the valid first line stays), which is the text turn's
// unanswered state, and the same pair written again completes it.
func TestAPairTornByACrashLeavesTheTranscriptAndARetryCompletesIt(t *testing.T) {
	dir := storeDir(t)
	s := open(t, dir)
	mustCreate(t, s, convA, winDev)
	u, a := pair(1, "talt", "svar")
	if _, _, err := s.AppendPair(convA, u, a, winDev); err != nil {
		t.Fatal(err)
	}
	path := s.path(convA)
	s.Close()
	// The crash: the reply's line was only partly on disk.
	if err := os.Truncate(path, fileSize(t, path)-10); err != nil {
		t.Fatal(err)
	}
	s2 := open(t, dir)
	msgs, _, _, err := s2.Messages(convA, 0, 10)
	if err != nil || len(msgs) != 1 || msgs[0].Content != "talt" {
		t.Fatalf("after the crash = %+v %v", msgs, err)
	}
	if _, m2, err := s2.AppendPair(convA, u, a, winDev); err != nil || m2.Content != "svar" {
		t.Fatalf("retry = %+v %v", m2, err)
	}
}
