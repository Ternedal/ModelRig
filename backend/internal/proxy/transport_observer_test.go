package proxy

import (
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

// U1-S2b (#2628, P2.3): a writer that implements TransportObserver learns how
// the relayed body ended: io.EOF only for a clean end.

type endRecorder struct {
	*httptest.ResponseRecorder
	calls int
	err   error
}

func (e *endRecorder) TransportEnded(err error) { e.calls++; e.err = err }

func TestTransportObserverHearsACleanEnd(t *testing.T) {
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		fmt.Fprintln(w, `{"done":true}`)
	}))
	defer up.Close()
	rec := &endRecorder{ResponseRecorder: httptest.NewRecorder()}
	New(up.URL, 5*time.Second).Forward(rec, httptest.NewRequest("POST", "/x", strings.NewReader("{}")), "/x")
	if rec.calls != 1 || !errors.Is(rec.err, io.EOF) {
		t.Fatalf("calls=%d err=%v", rec.calls, rec.err)
	}
}

func TestTransportObserverHearsACutBody(t *testing.T) {
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		conn, buf, _ := w.(http.Hijacker).Hijack()
		defer conn.Close()
		line := `{"done":true}` + "\n"
		fmt.Fprintf(buf, "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n%x\r\n%s\r\n", len(line), line)
		_ = buf.Flush() // no terminating chunk
	}))
	defer up.Close()
	rec := &endRecorder{ResponseRecorder: httptest.NewRecorder()}
	New(up.URL, 5*time.Second).Forward(rec, httptest.NewRequest("POST", "/x", strings.NewReader("{}")), "/x")
	if !strings.Contains(rec.Body.String(), `"done":true`) {
		t.Fatalf("the bytes before the cut should pass: %q", rec.Body.String())
	}
	if rec.calls != 1 || rec.err == nil || errors.Is(rec.err, io.EOF) {
		t.Fatalf("calls=%d err=%v, want one non-EOF error", rec.calls, rec.err)
	}
}

func TestTransportObserverIsNotToldWhenTheUpstreamIsUnreachable(t *testing.T) {
	rec := &endRecorder{ResponseRecorder: httptest.NewRecorder()}
	New("http://127.0.0.1:1", time.Second).Forward(rec, httptest.NewRequest("POST", "/x", strings.NewReader("{}")), "/x")
	if rec.calls != 0 || rec.Code != http.StatusBadGateway {
		t.Fatalf("calls=%d code=%d", rec.calls, rec.Code)
	}
}
