package httpapi

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"modelrig/internal/store"
)

// What a turn remembers is stored after its answer is over. The other tests look at what
// is stored, so here it is done before the request returns; the ones below use the real way.
var memory4AfterAnswerAsShipped = memory4AfterAnswer

func init() { memory4AfterAnswer = func(rest func()) { rest() } }

func memory4RememberAsShipped(t *testing.T) {
	t.Helper()
	inOrder := memory4AfterAnswer
	memory4AfterAnswer = memory4AfterAnswerAsShipped
	t.Cleanup(func() { memory4AfterAnswer = inOrder })
}

func (rig *memory4AccessRig) counted() (prepares, writes int) {
	rig.mu.Lock()
	defer rig.mu.Unlock()
	return rig.prepares, rig.writes
}

// memory4AnswerWhileItThinks asks one question over a real connection, as the apps do, reads
// the answer to the end of the connection and closes it, all while the worker is still finding
// out what to remember. It gives the way to let the worker go on.
func memory4AnswerWhileItThinks(t *testing.T, rig *memory4AccessRig) (goOn func()) {
	t.Helper()
	memory4RememberAsShipped(t)
	thinking, goes := make(chan struct{}), make(chan struct{})
	rig.onPrepare = func() { close(thinking); <-goes }
	front := httptest.NewServer(rig.h)
	t.Cleanup(front.Close)
	client := &http.Client{Timeout: 5 * time.Second, Transport: &http.Transport{DisableKeepAlives: true}}
	req, err := http.NewRequest(http.MethodPost, front.URL+"/api/v1/chat", strings.NewReader(memory4AccessChat))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Authorization", "Bearer "+memory4TestToken)
	resp, err := client.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	body, err := io.ReadAll(resp.Body)
	_ = resp.Body.Close()
	if err != nil || !strings.Contains(string(body), "Hej") {
		t.Fatalf("the answer must be over before the rig has remembered: %v %q", err, body)
	}
	select {
	case <-thinking:
	case <-time.After(5 * time.Second):
		t.Fatal("the worker was not asked what to remember")
	}
	return func() { close(goes) }
}

func TestMemory4TheAnswerDoesNotWaitForWhatIsRemembered(t *testing.T) {
	rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
	goOn := memory4AnswerWhileItThinks(t, rig)
	if _, writes := rig.counted(); writes != 0 {
		t.Fatalf("stored too early: %d", writes)
	}
	goOn()
	for until := time.Now().Add(5 * time.Second); ; time.Sleep(time.Millisecond) {
		if prepares, writes := rig.counted(); prepares == 1 && writes == 1 {
			return
		}
		if time.Now().After(until) {
			t.Fatal("a client that has left made the rig forget")
		}
	}
}

// The answer is long over, and the grant still decides, also one that was given again.
func TestMemory4AccessEndsAfterTheAnswerIsOver(t *testing.T) {
	for _, again := range []bool{false, true} {
		rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
		goOn := memory4AnswerWhileItThinks(t, rig)
		for _, on := range []bool{false, true} {
			if on && !again {
				continue
			}
			if _, _, changed, err := rig.st.SetPersonalMemoryGrant("memory4-device", on); err != nil || !changed {
				t.Fatalf("%v: %v %v", on, changed, err)
			}
		}
		goOn()
		time.Sleep(100 * time.Millisecond)
		if _, writes := rig.counted(); writes != 0 {
			t.Fatalf("given again=%v: stored %d after the access was taken back", again, writes)
		}
	}
}

func TestMemory4APanicWhileRememberingDoesNotEndTheBackend(t *testing.T) {
	memory4RememberAsShipped(t)
	begun := make(chan struct{})
	memory4AfterAnswer(func() { defer close(begun); panic("synthetic") })
	<-begun
	time.Sleep(50 * time.Millisecond) // an unrecovered one would have ended this process
}
