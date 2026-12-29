package httpapi

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"log"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"modelrig/internal/auth"
	"modelrig/internal/store"
)

// What a turn remembers is stored after its answer is over. The other tests look at what
// is stored, so here it is done before the request returns; the ones below use the real way.
var memory4AfterAnswerAsShipped = memory4AfterAnswer

func init() { memory4AfterAnswer = func(rest func()) { rest() } }

// memory4RememberAsShipped goes back to the real way, and tells when what it began is wholly
// over: a test that something was not stored has waited for the end of the work that could have.
func memory4RememberAsShipped(t *testing.T) (over <-chan struct{}) {
	t.Helper()
	inOrder := memory4AfterAnswer
	ends := make(chan struct{}, 100)
	memory4AfterAnswer = func(rest func()) {
		memory4AfterAnswerAsShipped(func() {
			defer func() { ends <- struct{}{} }()
			rest()
		})
	}
	t.Cleanup(func() { memory4AfterAnswer = inOrder })
	return ends
}

func memory4Wait(t *testing.T, for_ <-chan struct{}, what string) {
	t.Helper()
	select {
	case <-for_:
	case <-time.After(10 * time.Second):
		t.Fatal("it did not happen: " + what)
	}
}

func (rig *memory4AccessRig) counted() (prepares, writes int) {
	rig.mu.Lock()
	defer rig.mu.Unlock()
	return rig.prepares, rig.writes
}

// memory4Front serves the rig over real connections, as the apps meet it.
type memory4Front struct {
	url    string
	client *http.Client
}

func newMemory4Front(t *testing.T, rig *memory4AccessRig) memory4Front {
	t.Helper()
	front := httptest.NewServer(rig.h)
	t.Cleanup(front.Close)
	return memory4Front{front.URL, &http.Client{Timeout: 10 * time.Second, Transport: &http.Transport{DisableKeepAlives: true}}}
}

func (f memory4Front) post(t *testing.T, path, body string) (int, string) {
	t.Helper()
	req, err := http.NewRequest(http.MethodPost, f.url+path, strings.NewReader(body))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Authorization", "Bearer "+memory4TestToken)
	resp, err := f.client.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	got, err := io.ReadAll(resp.Body)
	_ = resp.Body.Close()
	if err != nil {
		t.Fatal(err)
	}
	return resp.StatusCode, string(got)
}

func (f memory4Front) chat(t *testing.T) {
	t.Helper()
	if status, body := f.post(t, "/api/v1/chat", memory4AccessChat); status != http.StatusOK || !strings.Contains(body, "Hej") {
		t.Fatalf("the answer must be over before the rig has remembered: %d %q", status, body)
	}
}

// memory4AnswerWhileItThinks asks one question and reads the answer to the end, all while the
// worker is still finding out what to remember. goOn lets the worker go on; it is let go anyway
// when the test ends, however it ends.
func memory4AnswerWhileItThinks(t *testing.T, rig *memory4AccessRig) (goOn func(), over <-chan struct{}) {
	t.Helper()
	over = memory4RememberAsShipped(t)
	thinking, goes := make(chan struct{}), make(chan struct{})
	rig.onPrepare = func() { close(thinking); <-goes }
	front := newMemory4Front(t, rig)
	goOn = sync.OnceFunc(func() { close(goes) })
	t.Cleanup(goOn)
	front.chat(t)
	memory4Wait(t, thinking, "the worker is asked what to remember")
	return goOn, over
}

func TestMemory4TheAnswerDoesNotWaitForWhatIsRemembered(t *testing.T) {
	rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
	goOn, over := memory4AnswerWhileItThinks(t, rig)
	if _, writes := rig.counted(); writes != 0 {
		t.Fatalf("stored too early: %d", writes)
	}
	goOn()
	memory4Wait(t, over, "the turn is remembered")
	if prepares, writes := rig.counted(); prepares != 1 || writes != 1 {
		t.Fatalf("a client that has left made the rig forget: %d %d", prepares, writes)
	}
}

// The answer is long over, and the grant still decides, however the access ended and also
// when it has been given again before the worker is done.
func TestMemory4AccessEndsAfterTheAnswerIsOver(t *testing.T) {
	set := func(on bool) func(*testing.T, *store.Store) {
		return func(t *testing.T, st *store.Store) {
			if _, _, changed, err := st.SetPersonalMemoryGrant("memory4-device", on); err != nil || !changed {
				t.Fatalf("%v: %v %v", on, changed, err)
			}
		}
	}
	for name, ends := range map[string][]func(*testing.T, *store.Store){
		"revoked":                 {set(false)},
		"revoked and given again": {set(false), set(true)},
		"unpaired": {func(t *testing.T, st *store.Store) {
			if ok, err := st.DeleteDevice("memory4-device"); err != nil || !ok {
				t.Fatal(ok, err)
			}
		}},
		"token rotated": {func(t *testing.T, st *store.Store) {
			if _, ok, err := st.RotateToken("memory4-device", auth.Hash("another")); err != nil || !ok {
				t.Fatal(ok, err)
			}
		}},
	} {
		t.Run(name, func(t *testing.T) {
			rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
			goOn, over := memory4AnswerWhileItThinks(t, rig)
			for _, end := range ends {
				end(t, rig.st)
			}
			goOn()
			memory4Wait(t, over, "the turn comes to its end")
			if _, writes := rig.counted(); writes != 0 {
				t.Fatalf("stored %d after the access had ended", writes)
			}
		})
	}
}

// Ending the access waits for a commit that is under way, although its request is long over.
func TestMemory4RevocationWaitsForACommitAfterTheAnswer(t *testing.T) {
	over := memory4RememberAsShipped(t)
	rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
	storing, goes := make(chan struct{}), make(chan struct{})
	goOn := sync.OnceFunc(func() { close(goes) })
	rig.onCommit = func() { close(storing); <-goes }
	front := newMemory4Front(t, rig)
	t.Cleanup(goOn)
	front.chat(t)
	memory4Wait(t, storing, "the commit begins")

	wait := store.MemoryUseWait
	store.MemoryUseWait = 50 * time.Millisecond
	_, _, _, err := rig.st.SetPersonalMemoryGrant("memory4-device", false)
	store.MemoryUseWait = wait
	if !errors.Is(err, store.ErrMemoryUseUnsettled) {
		t.Fatalf("it must not be called over while it can still be stored: %v", err)
	}
	ended := make(chan struct{})
	go func() {
		_, _, _, err = rig.st.SetPersonalMemoryGrant("memory4-device", false)
		close(ended)
	}()
	select {
	case <-ended:
		t.Fatal("success before the commit was over")
	case <-time.After(50 * time.Millisecond):
	}
	goOn()
	memory4Wait(t, ended, "the access has ended")
	memory4Wait(t, over, "the turn comes to its end")
	if err != nil {
		t.Fatal(err)
	}
}

// What can pile up has a bound, the chat never waits for it, and a place is given back only
// when nothing more of the turn can be stored.
func TestMemory4OnlySoManyTurnsAreRememberedAtOnce(t *testing.T) {
	over := memory4RememberAsShipped(t)
	rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
	goes, asked := make(chan struct{}), make(chan struct{}, 100)
	goOn := sync.OnceFunc(func() { close(goes) })
	rig.onPrepare = func() { asked <- struct{}{}; <-goes }
	// No commit is answered, so its end is not known until the worker says so.
	rig.tickets = &atomic.Int32{}
	settled := make(chan struct{})
	settle := sync.OnceFunc(func() { close(settled) })
	rig.commit = func(w http.ResponseWriter, _ *http.Request) { writeErr(w, http.StatusServiceUnavailable, "no answer") }
	rig.settle = func(w http.ResponseWriter, r *http.Request) {
		<-settled
		var asked struct{ Ticket string }
		_ = json.NewDecoder(r.Body).Decode(&asked)
		writeJSON(w, http.StatusOK, map[string]string{"schema": memory4SettledTurnSchema, "ticket": asked.Ticket})
	}
	front := newMemory4Front(t, rig)
	t.Cleanup(settle)
	t.Cleanup(goOn)

	for range memory4MaxTurnsUnderWay + 3 {
		front.chat(t)
	}
	for range memory4MaxTurnsUnderWay {
		memory4Wait(t, asked, "a turn is being read")
	}
	goOn()
	for range memory4MaxTurnsUnderWay {
		memory4Wait(t, over, "a turn has been tried")
	}
	front.chat(t)
	if prepares, writes := rig.counted(); prepares != memory4MaxTurnsUnderWay || writes != memory4MaxTurnsUnderWay {
		t.Fatalf("places are given back too early, or there are too many: %d %d", prepares, writes)
	}
	settle()
	// All of them, and only when the grant store has written that the turn is over.
	memory4EveryPlaceIsFree(t)
	front.chat(t)
	memory4Wait(t, over, "there is room again")
	if prepares, _ := rig.counted(); prepares != memory4MaxTurnsUnderWay+1 {
		t.Fatalf("the places were not given back: %d", prepares)
	}
	memory4EveryPlaceIsFree(t)
}

func memory4EveryPlaceIsFree(t *testing.T) {
	t.Helper()
	for until := time.Now().Add(10 * time.Second); memory4TurnsUnderWay.Load() != 0; time.Sleep(5 * time.Millisecond) {
		if time.Now().After(until) {
			t.Fatalf("%d places were not given back", memory4TurnsUnderWay.Load())
		}
	}
}

type memory4TransportFunc func(*http.Request) (*http.Response, error)

func (f memory4TransportFunc) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

// A commit that ends in a panic after it was sent can still be stored: the worker is held
// before it stores. Its place and its use of the grant last until the worker has settled it.
func TestMemory4APanicInACommitKeepsItsPlaceUntilItIsSettled(t *testing.T) {
	over := memory4RememberAsShipped(t)
	rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
	rig.tickets = &atomic.Int32{}
	committing, storing, settled := make(chan struct{}, 100), make(chan struct{}), make(chan struct{})
	goStore := sync.OnceFunc(func() { close(storing) })
	settle := sync.OnceFunc(func() { close(settled) })
	rig.onCommit = func() { committing <- struct{}{}; <-storing }
	rig.settle = func(w http.ResponseWriter, r *http.Request) {
		<-settled
		var asked struct{ Ticket string }
		_ = json.NewDecoder(r.Body).Decode(&asked)
		writeJSON(w, http.StatusOK, map[string]string{"schema": memory4SettledTurnSchema, "ticket": asked.Ticket})
	}
	sends := http.DefaultTransport
	http.DefaultTransport = memory4TransportFunc(func(r *http.Request) (*http.Response, error) {
		if r.URL.Path != memory4CommitPreparedPath {
			return sends.RoundTrip(r)
		}
		go func() {
			if resp, err := sends.RoundTrip(r.Clone(context.Background())); err == nil {
				_ = resp.Body.Close()
			}
		}()
		<-committing // the worker has it
		panic("synthetic, after the commit was sent")
	})
	t.Cleanup(func() { http.DefaultTransport = sends })
	front := newMemory4Front(t, rig)
	t.Cleanup(settle)
	t.Cleanup(goStore)

	for range memory4MaxTurnsUnderWay {
		front.chat(t)
		memory4Wait(t, over, "the turn has panicked")
	}
	front.chat(t) // one more, while the four can still be stored
	if prepares, writes := rig.counted(); prepares != memory4MaxTurnsUnderWay || writes != memory4MaxTurnsUnderWay {
		t.Fatalf("a panic gave a place back too early: %d %d", prepares, writes)
	}
	if held := memory4TurnsUnderWay.Load(); held != memory4MaxTurnsUnderWay {
		t.Fatalf("%d places are held", held)
	}
	wait := store.MemoryUseWait
	store.MemoryUseWait = 50 * time.Millisecond
	_, _, _, err := rig.st.SetPersonalMemoryGrant("memory4-device", false)
	store.MemoryUseWait = wait
	if !errors.Is(err, store.ErrMemoryUseUnsettled) {
		t.Fatalf("the access must not be called over: %v", err)
	}
	goStore()
	settle()
	memory4EveryPlaceIsFree(t) // and not less than none: each was given back once
	if _, _, _, err := rig.st.SetPersonalMemoryGrant("memory4-device", false); err != nil {
		t.Fatal(err)
	}
	if held := memory4TurnsUnderWay.Load(); held != 0 {
		t.Fatalf("%d places are held", held)
	}
}

// What the log says came of a turn that the worker answered for.
func TestMemory4TheResultSaysWhatWasStored(t *testing.T) {
	for want, counts := range map[string]map[string]any{
		"stored":        {},
		"already_known": {"created_count": 0, "created_ids": []string{}, "deduped_count": 1, "deduped_ids": []string{"m1"}},
		"not_accepted":  {"created_count": 0, "created_ids": []string{}, "skipped_count": 1},
	} {
		t.Run(want, func(t *testing.T) {
			rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
			rig.commit = func(w http.ResponseWriter, _ *http.Request) {
				receipt := memory4ValidTurnWriteReceipt()
				maps.Copy(receipt, counts)
				writeJSON(w, http.StatusOK, receipt)
			}
			var said bytes.Buffer
			log.SetOutput(&said)
			defer log.SetOutput(os.Stderr)
			over := memory4RememberAsShipped(t)
			newMemory4Front(t, rig).chat(t)
			memory4Wait(t, over, "the turn comes to its end")
			log.SetOutput(os.Stderr)
			if !strings.Contains(said.String(), "audit=personal_memory_turn") || !strings.Contains(said.String(), `result="`+want+`"`) {
				t.Fatalf("%s", said.String())
			}
		})
	}
}

// A forgetting asked for while a turn is being read is newer than what the turn said.
func TestMemory4AChangeSinceTheTurnBeganIsNotUndoneByIt(t *testing.T) {
	t.Setenv(personalMemoryAPIFlag, "1")
	rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
	goOn, over := memory4AnswerWhileItThinks(t, rig)
	if status, body := newMemory4Front(t, rig).post(t, "/api/v1/memories/forget", `{"id":"m1","version":"1.0"}`); status != http.StatusOK {
		t.Fatalf("%d %s", status, body)
	}
	goOn()
	memory4Wait(t, over, "the turn comes to its end")
	if _, writes := rig.counted(); writes != 0 {
		t.Fatalf("stored %d", writes)
	}
}

func TestMemory4APanicWhileRememberingDoesNotEndTheBackend(t *testing.T) {
	memory4RememberAsShipped(t)
	begun := make(chan struct{})
	memory4AfterAnswer(func() { defer close(begun); panic("synthetic") })
	memory4Wait(t, begun, "it panics")
	time.Sleep(50 * time.Millisecond) // an unrecovered one would have ended this process
}
