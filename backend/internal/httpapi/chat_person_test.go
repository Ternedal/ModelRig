package httpapi

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"

	"modelrig/internal/proxy"
	"modelrig/internal/store"
)

const (
	appPersona    = "Appens egen tekst om Kaliv."
	chosenPersona = "Du er Freja <fra riggen> & rolig."
	chosenHeader  = testPersonID + "/person-rev-1"
)

// chosenOnRig answers "who is chosen" on every worker stub made by
// workerWithNobodyChosen while a test sets it.
var chosenOnRig http.HandlerFunc

func choose(t *testing.T, answer http.HandlerFunc) {
	t.Helper()
	chosenOnRig = answer
	t.Cleanup(func() { chosenOnRig = nil })
}

func says(body string) http.HandlerFunc {
	return func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, body)
	}
}

func freja(t *testing.T) http.HandlerFunc {
	t.Helper()
	b, err := json.Marshal(map[string]any{
		"system": chosenPersona,
		"person": map[string]string{"person_id": testPersonID, "display_name": "Freja",
			"person_revision": "person-rev-1", "personality_revision": "personality-rev-1"},
	})
	if err != nil {
		t.Fatal(err)
	}
	return says(string(b))
}

// workerWithNobodyChosen is a worker stub whose registry has no chosen person: plain chat
// asks for one first (U4-P2b). Everything else goes to the test's own handler.
func workerWithNobodyChosen(next http.Handler) *httptest.Server {
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodGet && r.URL.Path == chatPersonPath {
			if chosenOnRig != nil {
				chosenOnRig(w, r)
				return
			}
			writeJSON(w, http.StatusOK, map[string]any{"system": nil, "person": nil})
			return
		}
		next.ServeHTTP(w, r)
	}))
}

type sentMessage struct{ Role, Content string }

func sentTo(t *testing.T, body string) []sentMessage {
	t.Helper()
	var b struct{ Messages []sentMessage }
	if err := json.Unmarshal([]byte(body), &b); err != nil {
		t.Fatalf("model body: %v in %s", err, body)
	}
	return b.Messages
}

const personChat = `{"model":"qwen","stream":true,"messages":[` +
	`{"role":"system","content":"` + appPersona + `"},` +
	`{"role":"user","content":"Hvem er du? <b> & \u003c"}]}`

func TestTheChosenPersonAnswersPlainChatRecordedAndNot(t *testing.T) {
	choose(t, freja(t))
	r := newTurnRig(t)
	r.create()
	for name, rec := range map[string]*httptest.ResponseRecorder{
		"recorded":     r.turn(convWinToken, convTestID, turnUserID, personChat),
		"not recorded": r.call("POST", "/api/v1/chat", convWinToken, personChat, nil),
	} {
		if rec.Code != http.StatusOK || rec.Header().Get(chatPersonHeader) != chosenHeader {
			t.Fatalf("%s: %d header %q", name, rec.Code, rec.Header().Get(chatPersonHeader))
		}
		if got := rec.Header().Get(chatPersonNameHeader); got != "Freja" {
			t.Fatalf("%s: name %q", name, got)
		}
	}
	if len(r.modelBody) != 2 {
		t.Fatalf("model calls: %d", len(r.modelBody))
	}
	for _, body := range r.modelBody {
		got := sentTo(t, body)
		if len(got) != 2 || got[0] != (sentMessage{"system", chosenPersona}) {
			t.Fatalf("model got %v", got)
		}
		if strings.Contains(body, appPersona) || !strings.Contains(body, `{"role":"user","content":"Hvem er du? <b> & \u003c"}`) {
			t.Fatalf("the user's message or the app's text: %s", body)
		}
	}
	// The history holds what was said, not who was told to say it.
	for _, m := range r.history() {
		if strings.Contains(m["content"].(string), "Freja") || strings.Contains(m["content"].(string), appPersona) {
			t.Fatalf("stored %v", m)
		}
	}
}

// A header holds neither Danish letters nor a line break; a name that cannot be shown is left
// out, and the person is still named by id.
func TestANameIsWrittenSoThatAHeaderCanHoldIt(t *testing.T) {
	for name, want := range map[string]string{
		" Søren Ågård ":  "S%C3%B8ren%20%C3%85g%C3%A5rd",
		"A\r\nX-Evil: 1": "A%0D%0AX-Evil:%201",
		"A+B 🦊":          "A+B%20%F0%9F%A6%8A",
		strings.Repeat("🦊", chatPersonMaxName): strings.Repeat("%F0%9F%A6%8A", chatPersonMaxName),
		"50% / to":                             "50%25%20%2F%20to",
		"":                                     "",
		"   ":                                  "",
		strings.Repeat("ø", chatPersonMaxName): strings.Repeat("%C3%B8", chatPersonMaxName),
		strings.Repeat("ø", chatPersonMaxName+1): "",
	} {
		b, err := json.Marshal(map[string]any{"system": chosenPersona, "person": map[string]string{
			"person_id": testPersonID, "display_name": name, "person_revision": "person-rev-1"}})
		if err != nil {
			t.Fatal(err)
		}
		choose(t, says(string(b)))
		rec := newTurnRig(t).call("POST", "/api/v1/chat", convWinToken, personChat, nil)
		got, named := rec.Header()[chatPersonNameHeader]
		if rec.Header().Get(chatPersonHeader) != chosenHeader || named != (want != "") || (named && got[0] != want) {
			t.Fatalf("%q: %v, want %q", name, got, want)
		}
		if back, err := url.PathUnescape(rec.Header().Get(chatPersonNameHeader)); err != nil || (named && back != strings.TrimSpace(name)) {
			t.Fatalf("%q comes back as %q (%v)", name, back, err)
		}
	}
}

func TestNobodyChosenLeavesTheChatByteForByte(t *testing.T) {
	r := newTurnRig(t)
	rec := r.call("POST", "/api/v1/chat", convWinToken, personChat, nil)
	if _, named := rec.Header()[chatPersonNameHeader]; named {
		t.Fatal("a name for nobody")
	}
	if rec.Code != http.StatusOK || rec.Header().Get(chatPersonHeader) != "" || r.modelBody[0] != personChat {
		t.Fatalf("%d %q %s", rec.Code, rec.Header().Get(chatPersonHeader), r.modelBody)
	}
}

func TestAWorkerThatCannotAnswerDoesNotStopTheChat(t *testing.T) {
	old := chatPersonTimeout
	chatPersonTimeout = 100 * time.Millisecond
	t.Cleanup(func() { chatPersonTimeout = old })
	for name, answer := range map[string]http.HandlerFunc{
		"hangs":           func(_ http.ResponseWriter, r *http.Request) { <-r.Context().Done() },
		"an older worker": func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusNotFound) },
		"redirects":       func(w http.ResponseWriter, r *http.Request) { http.Redirect(w, r, "/elsewhere", http.StatusFound) },
		"not json":        says(`hej`),
		"cannot read its registry": func(w http.ResponseWriter, _ *http.Request) {
			writeJSON(w, http.StatusServiceUnavailable, map[string]string{"detail": "x"})
		},
		"null":                    says(`null`),
		"an empty answer":         says(`{}`),
		"no person field":         says(`{"system":null}`),
		"no system field":         says(`{"person":null}`),
		"names in another case":   says(`{"System":null,"Person":null}`),
		"a text without a person": says(`{"system":"x","person":null}`),
		"a person without a text": says(`{"system":null,"person":{"person_id":"` + testPersonID + `","person_revision":"r"}}`),
		"a person with a blank":   says(`{"system":" ","person":{"person_id":"` + testPersonID + `","person_revision":"r"}}`),
		"a text that is a number": says(`{"system":1,"person":{"person_id":"` + testPersonID + `","person_revision":"r"}}`),
		"a person that is a name": says(`{"system":"x","person":"Freja"}`),
		"not a person id":         says(`{"system":"x","person":{"person_id":"../x","person_revision":"r"}}`),
		"a bad revision":          says(`{"system":"x","person":{"person_id":"` + testPersonID + `","person_revision":"r\r\nX: y"}}`),
		"too long an text":        says(`{"system":"` + strings.Repeat("x", chatPersonMaxResponse) + `","person":null}`),
	} {
		t.Run(name, func(t *testing.T) {
			choose(t, answer)
			r := newTurnRig(t)
			start := time.Now()
			rec := r.call("POST", "/api/v1/chat", convWinToken, personChat, nil)
			if rec.Code != http.StatusOK || rec.Header().Get(chatPersonHeader) != chatPersonUnavailable {
				t.Fatalf("%d header %q", rec.Code, rec.Header().Get(chatPersonHeader))
			}
			if len(r.modelBody) != 1 || r.modelBody[0] != personChat {
				t.Fatalf("model got %v", r.modelBody)
			}
			if time.Since(start) > time.Second {
				t.Fatalf("held the chat for %s", time.Since(start))
			}
		})
	}
}

// With memory and without it: the same person, and memory still only for a device that may.
func TestThePersonAndMemoryKeepOutOfEachOthersWay(t *testing.T) {
	choose(t, freja(t))
	check := func(t *testing.T, rig *memory4AccessRig, memory bool) {
		t.Helper()
		if len(rig.models) != 1 {
			t.Fatalf("model calls: %d", len(rig.models))
		}
		got := sentTo(t, rig.models[0])
		if got[0] != (sentMessage{"system", chosenPersona}) || strings.Contains(rig.models[0], "Solsikke") != memory {
			t.Fatalf("memory=%v model got %s", memory, rig.models[0])
		}
	}
	granted := newMemory4AccessRig(t, store.PersonalMemoryGrant)
	granted.chat(t)
	check(t, granted, true)
	if granted.reads != 1 || granted.writes != 1 {
		t.Fatalf("reads=%d writes=%d", granted.reads, granted.writes)
	}

	other := newMemory4AccessRig(t)
	other.chat(t)
	check(t, other, false)

	// Taken back after the person was fetched, while the model is proved local.
	revoked := newMemory4AccessRig(t, store.PersonalMemoryGrant)
	revoked.onProof = func() {
		if _, _, _, err := revoked.st.SetPersonalMemoryGrant("memory4-device", false); err != nil {
			t.Error(err)
		}
	}
	revoked.chat(t)
	check(t, revoked, false)
}

// Unified's finding on #2801.
func TestWhatIsForgottenWhileThePersonIsAskedForDoesNotComeBack(t *testing.T) {
	t.Setenv(personalMemoryAPIFlag, "1")
	rig := newMemory4AccessRig(t, store.PersonalMemoryGrant)
	front := newMemory4Front(t, rig)
	asked := 0
	person := freja(t)
	choose(t, func(w http.ResponseWriter, r *http.Request) {
		asked++
		if status, body := front.post(t, "/api/v1/memories/forget", `{"id":"m1","version":"1.0"}`); status != http.StatusOK {
			t.Errorf("forget: %d %s", status, body)
		}
		person(w, r)
	})
	front.chat(t)
	if _, writes := rig.counted(); asked != 1 || writes != 0 {
		t.Fatalf("asked %d, stored %d after the memory was forgotten", asked, writes)
	}
	// The next turn began after it, and is remembered as usual.
	choose(t, person)
	front.chat(t)
	if _, writes := rig.counted(); writes != 1 {
		t.Fatalf("the next turn stored %d", writes)
	}
}

func TestThePersonIsAskedForBeforeAnyMemory(t *testing.T) {
	var rig *memory4AccessRig
	answer := freja(t)
	choose(t, func(w http.ResponseWriter, r *http.Request) {
		rig.mu.Lock()
		if rig.reads != 0 || len(rig.models) != 0 {
			t.Errorf("reads=%d models=%d before the person", rig.reads, len(rig.models))
		}
		rig.mu.Unlock()
		answer(w, r)
	})
	rig = newMemory4AccessRig(t, store.PersonalMemoryGrant)
	rig.chat(t)
}

func TestOnlyAModelOnThisMachineIsToldThePerson(t *testing.T) {
	asked := 0
	answer := freja(t)
	choose(t, func(w http.ResponseWriter, r *http.Request) { asked++; answer(w, r) })
	worker := workerWithNobodyChosen(http.NotFoundHandler())
	defer worker.Close()
	for _, c := range []struct {
		ollama, worker string
		asked          int
	}{
		{"http://192.168.1.20:11434", worker.URL, 0},
		{"https://ollama.com", worker.URL, 0},
		{"http://127.0.0.1:11434", "http://192.168.1.20:8099", 0},
		{"http://127.0.0.1:11434", worker.URL, 1},
	} {
		asked = 0
		s := &server{Deps: Deps{Ollama: proxy.New(c.ollama, time.Second), Worker: proxy.New(c.worker, time.Second)}}
		r := httptest.NewRequest("POST", "/api/v1/chat", strings.NewReader(personChat))
		rec := httptest.NewRecorder()
		s.putPersonInChat(rec, r)
		body, _ := io.ReadAll(r.Body)
		if want := map[int]string{0: chatPersonNotLocal, 1: chosenHeader}[c.asked]; rec.Header().Get(chatPersonHeader) != want {
			t.Fatalf("%+v: header %q", c, rec.Header().Get(chatPersonHeader))
		}
		if asked != c.asked || strings.Contains(string(body), "Freja") != (c.asked == 1) {
			t.Fatalf("%+v: asked=%d body=%s", c, asked, body)
		}
	}
}

func TestARefusedChatAsksForNobodyAndIsLeftAsItWas(t *testing.T) {
	choose(t, func(http.ResponseWriter, *http.Request) { t.Error("the worker was asked") })
	r := newTurnRig(t)
	for _, body := range []string{
		`not json`, `[]`, `{"model":"qwen"}`, `{"model":"qwen","messages":[]}`, `{"model":"qwen","messages":"x"}`,
		`{"model":"qwen","messages":["x"]}`,
		`{"model":"qwen","messages":[{"role":"user","content":"a"}],"messages":[]}`,
		`{"model":"qwen","messages":[{"role":"user","content":"a"}],"Messages":[{"role":"user","content":"b"}]}`,
	} {
		r.call("POST", "/api/v1/chat", convWinToken, body, nil)
	}
	if rec := r.call("POST", "/api/v1/chat", "wrong", personChat, nil); rec.Code != http.StatusUnauthorized {
		t.Fatalf("unpaired: %d", rec.Code)
	}
}

func TestABodyThatWasCutIsNotPassedOnAsWhole(t *testing.T) {
	cut := errors.New("cut")
	worker := workerWithNobodyChosen(http.NotFoundHandler())
	defer worker.Close()
	s := &server{Deps: Deps{Ollama: proxy.New("http://127.0.0.1:1", time.Second), Worker: proxy.New(worker.URL, time.Second)}}
	r := httptest.NewRequest("POST", "/api/v1/chat", io.MultiReader(strings.NewReader(personChat), errorReader{cut}))
	s.putPersonInChat(httptest.NewRecorder(), r)
	if got, err := io.ReadAll(r.Body); string(got) != personChat || !errors.Is(err, cut) {
		t.Fatalf("%s %v", got, err)
	}
}

func TestALargeChatIsNotCutAndTheLengthFollowsTheBody(t *testing.T) {
	choose(t, freja(t))
	worker := workerWithNobodyChosen(http.NotFoundHandler())
	defer worker.Close()
	s := &server{Deps: Deps{Ollama: proxy.New("http://127.0.0.1:1", time.Second), Worker: proxy.New(worker.URL, time.Second)}}
	const tooLarge = chatGuardMaxBody + 1000
	for _, c := range []struct {
		body string
		want int64
	}{
		{personChat, int64(len(personChat) - len(appPersona) + len(chosenPersona))},
		{strings.Repeat(" ", tooLarge), tooLarge},
	} {
		r := httptest.NewRequest("POST", "/api/v1/chat", strings.NewReader(c.body))
		s.putPersonInChat(httptest.NewRecorder(), r)
		got, err := io.Copy(io.Discard, r.Body)
		if err != nil || got != c.want || r.ContentLength != c.want {
			t.Fatalf("read %d, length %d, want %d (%v)", got, r.ContentLength, c.want, err)
		}
	}
}

func TestWhereThePersonStands(t *testing.T) {
	for name, c := range map[string]struct{ in, want string }{
		"in place of the app's text": {
			`{"model":"m","messages":[{"role":"system","content":"app"},{"role":"user","content":"a"}]}`,
			`{"messages":[{"content":"P","role":"system"},{"role":"user","content":"a"}],"model":"m"}`},
		"before a chat without one": {
			`{"messages":[{"role":"user","content":"a"}]}`,
			`{"messages":[{"content":"P","role":"system"},{"role":"user","content":"a"}]}`},
		"a later system message, pictures and numbers stay": {
			`{"options":{"seed":12345678901234567890,"temperature":0.10},"messages":[{"role":"user","content":"a","images":["QUJD"]},{"role":"system","content":"later"},{"role":"user","content":"< b"}]}`,
			`{"messages":[{"content":"P","role":"system"},{"role":"user","content":"a","images":["QUJD"]},{"role":"system","content":"later"},{"role":"user","content":"< b"}],"options":{"seed":12345678901234567890,"temperature":0.10}}`},
	} {
		got, err := chatBodyAs([]byte(c.in), "P")
		if err != nil || string(got) != c.want {
			t.Fatalf("%s:\n got %s (%v)\nwant %s", name, got, err, c.want)
		}
	}
}

// Clients read the person through the registry's own routes; this one is between the
// backend and its worker.
func TestThePromptRouteIsNotOpenToClients(t *testing.T) {
	choose(t, func(http.ResponseWriter, *http.Request) { t.Error("reached the worker") })
	r := newTurnRig(t)
	if rec := r.call("GET", "/api/v1/persons/active/prompt", convWinToken, "", nil); rec.Code == http.StatusOK {
		t.Fatalf("open: %s", rec.Body.String())
	}
}

// A body Ollama might still answer, but where the person has no certain place.
func TestAChatWithoutAPlaceForThePersonSaysSo(t *testing.T) {
	choose(t, func(http.ResponseWriter, *http.Request) { t.Error("the worker was asked") })
	r := newTurnRig(t)
	body := `{"model":"qwen","Messages":[{"role":"user","content":"a"}]}`
	rec := r.call("POST", "/api/v1/chat", convWinToken, body, nil)
	if rec.Code == http.StatusOK && rec.Header().Get(chatPersonHeader) != chatPersonUnavailable {
		t.Fatalf("header %q", rec.Header().Get(chatPersonHeader))
	}
	s := &server{Deps: Deps{Ollama: proxy.New("http://127.0.0.1:1", time.Second), Worker: proxy.New("http://127.0.0.1:1", time.Second)}}
	w := httptest.NewRecorder()
	req := httptest.NewRequest("POST", "/api/v1/chat", strings.NewReader(body))
	s.putPersonInChat(w, req)
	if got, _ := io.ReadAll(req.Body); string(got) != body || w.Header().Get(chatPersonHeader) != chatPersonUnavailable {
		t.Fatalf("%s header %q", got, w.Header().Get(chatPersonHeader))
	}
}
