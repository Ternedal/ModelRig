package httpapi

import (
	"bytes"
	"log"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"modelrig/internal/auth"
	"modelrig/internal/config"
	"modelrig/internal/proxy"
	"modelrig/internal/store"
)

// A paired device that asks how the rig is must not be told the rig's own addresses, and the
// operator must still find them in the log (review 6543260822 on #2767).
func TestHealthRoutesKeepTransportErrorsInTheLog(t *testing.T) {
	gone, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	address := gone.Addr().String()
	_ = gone.Close() // nobody there: refused

	release := make(chan struct{})
	silent := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { <-release }))
	defer silent.Close()
	defer close(release)

	st, err := store.Open(filepath.Join(t.TempDir(), "state.json"))
	if err != nil {
		t.Fatal(err)
	}
	if err := st.AddDevice(store.Device{
		ID: "dev1", Name: "test", TokenHash: auth.Hash(testToken), CreatedAt: time.Now(), LastSeen: time.Now(),
	}); err != nil {
		t.Fatal(err)
	}
	var said bytes.Buffer
	log.SetOutput(&said)
	defer log.SetOutput(os.Stderr)

	for _, c := range []struct {
		name, upstream, path string
		status               int
		want                 string
	}{
		{"full, refused", "http://" + address, "/api/v1/health/full?deep=true&asked=PRIVATE", http.StatusBadGateway, "upstream unreachable: no connection"},
		{"full, silent", silent.URL, "/api/v1/health/full", http.StatusBadGateway, "upstream unreachable: it did not answer in time"},
		{"deep, refused", "http://" + address, "/api/v1/health/deep", http.StatusOK, `"error":"no connection"`},
	} {
		t.Run(c.name, func(t *testing.T) {
			said.Reset()
			h := New(Deps{
				Cfg: config.Config{ClaimMax: 5, RequestTimeout: 5 * time.Second}, Store: st,
				Ollama: proxy.New(c.upstream, 200*time.Millisecond), Worker: proxy.New(c.upstream, 200*time.Millisecond),
			})
			req := httptest.NewRequest(http.MethodGet, c.path, nil)
			req.Header.Set("Authorization", "Bearer "+testToken)
			rec := httptest.NewRecorder()
			h.ServeHTTP(rec, req)

			answer := rec.Body.String()
			if rec.Code != c.status || !strings.Contains(answer, c.want) {
				t.Errorf("got %d %q, want %d with %q", rec.Code, answer, c.status, c.want)
			}
			if strings.Contains(answer, "127.0.0.1") || strings.Contains(answer, "dial") {
				t.Errorf("the answer holds the transport error: %q", answer)
			}
			if !strings.Contains(said.String(), "upstream unreachable: ") || strings.Contains(said.String(), "PRIVATE") {
				t.Errorf("the log must have the error and not the query: %q", said.String())
			}
			if strings.HasSuffix(c.name, "refused") && !strings.Contains(said.String(), address) {
				t.Errorf("the log lacks the address: %q", said.String())
			}
		})
	}
}
