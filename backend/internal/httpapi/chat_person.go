package httpapi

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"regexp"
	"strings"
	"time"
)

// U4-P2b: plain chat goes to Ollama without passing through the worker, so the
// person chosen on the rig did not answer there, while the same person answered a
// turn with tools, a spoken turn and a question to the documents.
//
// The worker owns the registry and writes the text; this file only puts it where the
// app's own instructions stood.

const (
	chatPersonPath = "/persons/active/prompt"
	// chatPersonHeader says which person revision the model was given, or that the rig
	// could not be asked. No header: no person is chosen, and the app's text stood.
	chatPersonHeader      = "X-Kaliv-Person"
	chatPersonUnavailable = "unavailable"
	chatPersonMaxResponse = 256 << 10
)

// A worker that hangs may not hold every chat for long.
var chatPersonTimeout = 2 * time.Second

var chatPersonRevisionRe = regexp.MustCompile(`^[A-Za-z0-9._-]{1,128}$`)

type chatPerson struct {
	system string
	id     string // person id and revision, for the header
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

// requestChatPerson asks the worker who is chosen; nil without an error is nobody.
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
	var answer struct {
		System *string          `json:"system"`
		Person *json.RawMessage `json:"person"`
	}
	if err := json.Unmarshal(raw, &answer); err != nil {
		return nil, err
	}
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(raw, &fields); err != nil {
		return nil, err
	}
	if _, ok := fields["person"]; !ok {
		return nil, errors.New("worker answer has no person")
	}
	if answer.Person == nil {
		return nil, nil
	}
	var person struct {
		ID       string `json:"person_id"`
		Revision string `json:"person_revision"`
	}
	if err := json.Unmarshal(*answer.Person, &person); err != nil {
		return nil, err
	}
	if !personIDRe.MatchString(person.ID) || !chatPersonRevisionRe.MatchString(person.Revision) {
		return nil, errors.New("worker answer names no valid person")
	}
	if answer.System == nil || strings.TrimSpace(*answer.System) == "" {
		return nil, nil // a person without a text of their own: the app's stands, as in the worker
	}
	return &chatPerson{system: *answer.System, id: person.ID + "/" + person.Revision}, nil
}
