package httpapi

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"
	"unicode/utf8"
)

// U4-P2b: plain chat goes to Ollama without passing through the worker, so the
// person chosen on the rig did not answer there, while the same person answered a
// turn with tools, a spoken turn and a question to the documents.
//
// The worker owns the registry and writes the text; this file only puts it where the
// app's own instructions stood.

const (
	chatPersonPath = "/persons/active/prompt"
	// chatPersonHeader says which person revision the model was given, or why the app's text
	// stood although a person may be chosen. A plain chat that is answered
	// without it: there is no registry, or nobody with an active revision is chosen.
	chatPersonHeader = "X-Kaliv-Person"
	// chatPersonNameHeader is that person's name, percent-encoded since a header is not UTF-8.
	// Only beside a person in chatPersonHeader, and left out when there is no name to show.
	chatPersonNameHeader  = "X-Kaliv-Person-Name"
	chatPersonMaxName     = 200
	chatPersonUnavailable = "unavailable"
	chatPersonNotLocal    = "not-local"
	chatPersonMaxResponse = 256 << 10
)

// A worker that hangs may not hold every chat for long.
var chatPersonTimeout = 2 * time.Second

var chatPersonRevisionRe = regexp.MustCompile(`^[A-Za-z0-9._-]{1,128}$`)

type chatPerson struct {
	system string
	id     string // person id and revision, for the header
	name   string // percent-encoded, or empty
}

// chatTurnAsPerson runs a plain chat turn as the person chosen on the rig. It comes
// before everything that reads or attaches memory, so that the body with memory and
// the one without both carry the person, and nothing waits after the last check of
// the right to memory. If the worker does not answer, the app's own text stands: a
// chat is not stopped for it, but the answer says so in a header.
//
// The turn begins here for memory too: a memory that is forgotten while the worker is
// asked was forgotten during the turn, and the turn may not store it again.
func (s *server) chatTurnAsPerson(w http.ResponseWriter, r *http.Request) {
	r = memory4TurnBegins(r)
	s.putPersonInChat(w, r)
	s.consciousnessChatTurn(w, r)
}

func (s *server) putPersonInChat(w http.ResponseWriter, r *http.Request) {
	// The person is only told to a model on this machine, and only asked for here.
	if s.Ollama == nil || !scheduleWorkerIsLoopback(s.Ollama.BaseURL) ||
		s.Worker == nil || !scheduleWorkerIsLoopback(s.Worker.BaseURL) {
		w.Header().Set(chatPersonHeader, chatPersonNotLocal)
		return
	}
	length := r.ContentLength
	raw, err := io.ReadAll(io.LimitReader(r.Body, chatGuardMaxBody+1))
	if err != nil {
		// The next reader meets the same error; a body that was cut is never passed on as whole.
		r.Body = io.NopCloser(io.MultiReader(bytes.NewReader(raw), errorReader{err}))
		return
	}
	if len(raw) > chatGuardMaxBody {
		r.Body = io.NopCloser(io.MultiReader(bytes.NewReader(raw), r.Body))
		return
	}
	r.Body = io.NopCloser(bytes.NewReader(raw))
	r.ContentLength = length

	// A body the guard is going to refuse costs no question to the worker.
	if _, err := chatRequestModel(raw); err != nil {
		return
	}
	if _, err := chatBodyAs(raw, "x"); err != nil {
		w.Header().Set(chatPersonHeader, chatPersonUnavailable)
		return
	}
	person, err := s.requestChatPerson(r.Context())
	if err != nil {
		w.Header().Set(chatPersonHeader, chatPersonUnavailable)
		return
	}
	if person == nil {
		return
	}
	body, err := chatBodyAs(raw, person.system)
	if err != nil {
		return
	}
	w.Header().Set(chatPersonHeader, person.id)
	if person.name != "" {
		w.Header().Set(chatPersonNameHeader, person.name)
	}
	r.Body = io.NopCloser(bytes.NewReader(body))
	r.ContentLength = int64(len(body))
	r.Header.Del("Content-Length")
}

type errorReader struct{ err error }

func (e errorReader) Read([]byte) (int, error) { return 0, e.err }

// chatBodyAs is the chat body with system in place of the app's own instructions: the
// first message when it is a system message, otherwise put before it. Every other
// message and field keeps its value as it was written.
func chatBodyAs(raw []byte, system string) ([]byte, error) {
	var top map[string]json.RawMessage
	if err := json.Unmarshal(raw, &top); err != nil {
		return nil, err
	}
	for key := range top {
		// Ollama reads names in any case; two of them would be two readings.
		if key != "messages" && strings.EqualFold(key, "messages") {
			return nil, errors.New("messages key in another case")
		}
	}
	var messages []json.RawMessage
	if err := json.Unmarshal(top["messages"], &messages); err != nil || len(messages) == 0 {
		return nil, errors.New("chat messages invalid")
	}
	var first struct {
		Role string `json:"role"`
	}
	if err := json.Unmarshal(messages[0], &first); err != nil {
		return nil, errors.New("first chat message invalid")
	}
	instructions, err := marshalAsWritten(map[string]string{"role": "system", "content": system})
	if err != nil {
		return nil, err
	}
	if first.Role == "system" {
		messages = messages[1:]
	}
	top["messages"], err = marshalAsWritten(append([]json.RawMessage{instructions}, messages...))
	if err != nil {
		return nil, err
	}
	return marshalAsWritten(top)
}

// marshalAsWritten does not rewrite < > & inside what the user wrote.
func marshalAsWritten(v any) ([]byte, error) {
	var out bytes.Buffer
	enc := json.NewEncoder(&out)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return nil, err
	}
	return bytes.TrimRight(out.Bytes(), "\n"), nil
}

// requestChatPerson asks the worker who is chosen. Nil without an error only when the worker
// has read its registry and nobody is; everything it cannot vouch for is an error.
func (s *server) requestChatPerson(ctx context.Context) (*chatPerson, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, s.Worker.BaseURL+chatPersonPath, nil)
	if err != nil {
		return nil, err
	}
	resp, err := memory4WorkerHTTPClient(chatPersonTimeout).Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, errors.New("worker did not say who is chosen")
	}
	raw, err := io.ReadAll(io.LimitReader(resp.Body, chatPersonMaxResponse+1))
	if err != nil {
		return nil, err
	}
	if len(raw) > chatPersonMaxResponse {
		return nil, errors.New("person text exceeds bound")
	}
	// The names exactly as they are, and both of them: null is an answer, a missing one is not.
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(raw, &fields); err != nil {
		return nil, err
	}
	systemRaw, hasSystem := fields["system"]
	personRaw, hasPerson := fields["person"]
	if !hasSystem || !hasPerson {
		return nil, errors.New("worker answer is not whole")
	}
	var system *string
	if err := json.Unmarshal(systemRaw, &system); err != nil {
		return nil, err
	}
	var person *struct {
		ID       string `json:"person_id"`
		Revision string `json:"person_revision"`
		Name     string `json:"display_name"`
	}
	if err := json.Unmarshal(personRaw, &person); err != nil {
		return nil, err
	}
	if system == nil && person == nil {
		return nil, nil
	}
	if system == nil || person == nil || strings.TrimSpace(*system) == "" {
		return nil, errors.New("worker answer has a person without a text, or a text without a person")
	}
	if !personIDRe.MatchString(person.ID) || !chatPersonRevisionRe.MatchString(person.Revision) {
		return nil, errors.New("worker answer names no valid person")
	}
	return &chatPerson{system: *system, id: person.ID + "/" + person.Revision, name: chatPersonName(person.Name)}, nil
}

// chatPersonName is a name as it can stand in a header. One that is too long is left out and
// not cut: half a name is another name.
func chatPersonName(name string) string {
	name = strings.TrimSpace(name)
	if utf8.RuneCountInString(name) > chatPersonMaxName {
		return ""
	}
	return url.PathEscape(name)
}
