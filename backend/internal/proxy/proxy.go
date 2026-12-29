package proxy

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/url"
	"strings"
	"time"
)

// Client forwards HTTP requests to a single upstream base URL and streams the
// response back to the caller (supports NDJSON streaming, e.g. Ollama /api/chat).
type Client struct {
	BaseURL    string
	HealthPath string
	AuthToken  string // if set, sent as "Authorization: Bearer <token>" (e.g. Ollama Cloud)
	http       *http.Client
}

// directTransport is shared by every upstream client (#2545 review P1.1): no proxy
// from the environment, so what a guard verified against BaseURL is exactly where
// the request body goes. One shared transport keeps keep-alive pooling bounded.
var directTransport = func() *http.Transport {
	t := http.DefaultTransport.(*http.Transport).Clone()
	t.Proxy = nil
	return t
}()

// noRedirect: an upstream redirect is an instruction to send the body elsewhere.
// It is returned to the caller as the response it was, never followed.
func noRedirect(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }

// Unreachable says why an upstream did not answer, in words a paired device may read. The
// error itself holds the rig's own addresses and goes to the log, without the request's URL,
// whose query can hold what the caller asked for.
func Unreachable(err error) string {
	cause := err
	var asked *url.Error
	if errors.As(err, &asked) {
		cause = asked.Err
	}
	log.Printf("upstream unreachable: %v", cause)
	var network net.Error
	if errors.As(err, &network) && network.Timeout() {
		return "it did not answer in time"
	}
	return "no connection"
}

func newHTTPClient(timeout time.Duration) *http.Client {
	return &http.Client{Timeout: timeout, Transport: directTransport, CheckRedirect: noRedirect}
}

// New builds a Client. HealthPath defaults to /healthz; override with
// WithHealthPath for Ollama (/api/tags).
func New(baseURL string, timeout time.Duration) *Client {
	return &Client{
		BaseURL:    baseURL,
		HealthPath: "/healthz",
		http:       newHTTPClient(timeout),
	}
}

// WithHealthPath sets the path used by Reachable and returns the client.
func (c *Client) WithHealthPath(p string) *Client {
	c.HealthPath = p
	return c
}

// WithTimeout returns a COPY of the client with a different request timeout.
// Needed because the default (120s) is right for chat but far too short for
// slow upstream work: the first voice turn loads Whisper large-v3 into VRAM
// before it even reaches the LLM, and ingesting a large PDF means many
// embedding calls. Verified on Anders' rig 2026-07-09: the 120s server-side
// timeout cut the voice request and surfaced on the phone as "Software caused
// connection abort" -- fixing only the Android client wasn't enough, because
// the shortest timeout in the chain wins.
func (c *Client) WithTimeout(d time.Duration) *Client {
	clone := *c
	clone.http = newHTTPClient(d)
	return &clone
}

// Timeout is the client's whole-request timeout (0: none). U1-S2b-2 bounds
// how long a chosen tool confirmation can still be under way by it.
func (c *Client) Timeout() time.Duration {
	if c == nil || c.http == nil {
		return 0
	}
	return c.http.Timeout
}

// WithAuthToken sets a bearer token forwarded on every upstream request. Empty
// token is a no-op (local Ollama needs none; Ollama Cloud needs its API key).
func (c *Client) WithAuthToken(t string) *Client {
	c.AuthToken = t
	return c
}

// Forward proxies r to c.BaseURL+upstreamPath and streams the response to w.
func (c *Client) Forward(w http.ResponseWriter, r *http.Request, upstreamPath string) {
	c.forward(w, r, upstreamPath, nil, "", "")
}

// ForwardWithHeaders is the narrow escape hatch for gateway-created internal
// claims. Only the explicitly supplied headers are added; arbitrary client
// headers are still not copied upstream. This lets a handler overwrite a
// spoofed inbound claim instead of widening the generic proxy trust boundary.
func (c *Client) ForwardWithHeaders(
	w http.ResponseWriter,
	r *http.Request,
	upstreamPath string,
	headers map[string]string,
) {
	c.forward(w, r, upstreamPath, headers, "", "")
}

// ForwardWithHeadersAndResponseAttestation forwards gateway-created internal
// headers and refuses to expose the upstream body unless the worker identifies
// the exact implementation that served it. It is intentionally header-specific:
// callers cannot turn this into a generic response-header trust mechanism.
func (c *Client) ForwardWithHeadersAndResponseAttestation(
	w http.ResponseWriter,
	r *http.Request,
	upstreamPath string,
	headers map[string]string,
	requiredHeader string,
	requiredValue string,
) {
	c.forward(w, r, upstreamPath, headers, requiredHeader, requiredValue)
}

func (c *Client) forward(
	w http.ResponseWriter,
	r *http.Request,
	upstreamPath string,
	headers map[string]string,
	requiredHeader string,
	requiredValue string,
) {
	target := c.BaseURL + upstreamPath
	if r.URL.RawQuery != "" {
		if strings.Contains(upstreamPath, "?") {
			target += "&" + r.URL.RawQuery
		} else {
			target += "?" + r.URL.RawQuery
		}
	}
	req, err := http.NewRequestWithContext(r.Context(), r.Method, target, r.Body)
	if err != nil {
		http.Error(w, "bad upstream request", http.StatusInternalServerError)
		return
	}
	// Preserve the incoming body length so the upstream request is sent with a
	// Content-Length instead of being forced to chunked transfer encoding. Some
	// upstreams (and simple test servers) don't decode chunked request bodies.
	req.ContentLength = r.ContentLength
	if ct := r.Header.Get("Content-Type"); ct != "" {
		req.Header.Set("Content-Type", ct)
	}
	if acc := r.Header.Get("Accept"); acc != "" {
		req.Header.Set("Accept", acc)
	}
	if rid := r.Header.Get("X-Request-ID"); rid != "" {
		req.Header.Set("X-Request-ID", rid)
	}
	for name, value := range headers {
		name = strings.TrimSpace(name)
		if name == "" || strings.ContainsAny(name, "\r\n") || strings.ContainsAny(value, "\r\n") {
			http.Error(w, "invalid internal upstream header", http.StatusInternalServerError)
			return
		}
		req.Header.Set(name, value)
	}
	if c.AuthToken != "" {
		req.Header.Set("Authorization", "Bearer "+c.AuthToken)
	}

	resp, err := c.http.Do(req)
	if err != nil {
		http.Error(w, "upstream unreachable: "+Unreachable(err), http.StatusBadGateway)
		return
	}
	defer resp.Body.Close()

	if requiredHeader != "" {
		if strings.ContainsAny(requiredHeader, "\r\n") || strings.ContainsAny(requiredValue, "\r\n") {
			http.Error(w, "invalid upstream response attestation", http.StatusInternalServerError)
			return
		}
		if resp.Header.Get(requiredHeader) != requiredValue {
			http.Error(w, "upstream response attestation missing", http.StatusBadGateway)
			return
		}
	}
	if ct := resp.Header.Get("Content-Type"); ct != "" {
		w.Header().Set("Content-Type", ct)
	}
	// Integrity attestations for renderer clients (body id, package and
	// member digests) ride on X-BodyRig-* and are meaningless without a way
	// to reach the client. A prefix, not a blanket copy: upstream internals
	// still stop here.
	for name, values := range resp.Header {
		if !strings.HasPrefix(http.CanonicalHeaderKey(name), "X-Bodyrig-") {
			continue
		}
		for _, v := range values {
			w.Header().Add(name, v)
		}
	}
	w.WriteHeader(resp.StatusCode)

	flusher, _ := w.(http.Flusher)
	ended, _ := w.(TransportObserver)
	buf := make([]byte, 4096)
	for {
		n, rerr := resp.Body.Read(buf)
		if n > 0 {
			if _, werr := w.Write(buf[:n]); werr != nil {
				if ended != nil {
					ended.TransportEnded(werr)
				}
				return
			}
			if flusher != nil {
				flusher.Flush()
			}
		}
		if rerr != nil {
			if ended != nil {
				ended.TransportEnded(rerr)
			}
			return
		}
	}
}

// TransportObserver is implemented by a ResponseWriter that must know how the
// relayed body ended (U1-S2b: a turn is recorded only when the upstream body
// ended cleanly). TransportEnded is called once after the status was written:
// with io.EOF when the upstream body ended normally, with any other error when
// reading it or writing to the client failed. A writer that never hears it
// (the upstream was not reached, or answered before the body) must treat the
// body as not complete.
type TransportObserver interface {
	TransportEnded(err error)
}

// Reachable does a short GET against HealthPath to check upstream availability.
// GetJSON reads an upstream endpoint into out. Unlike Forward it does not
// touch the caller's ResponseWriter — the backend needs the DATA when it acts
// on the upstream's behalf (e.g. unloading models) rather than relaying.
func (c *Client) GetJSON(ctx context.Context, upstreamPath string, out any) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.BaseURL+upstreamPath, nil)
	if err != nil {
		return err
	}
	if c.AuthToken != "" {
		req.Header.Set("Authorization", "Bearer "+c.AuthToken)
	}
	resp, err := c.http.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 300 {
		return fmt.Errorf("upstream %s returned %d", upstreamPath, resp.StatusCode)
	}
	return json.NewDecoder(resp.Body).Decode(out)
}

// PostJSON sends body as JSON and discards the response body, returning an
// error for any non-2xx status so callers cannot mistake a refusal for success.
func (c *Client) PostJSON(ctx context.Context, upstreamPath string, body any) error {
	payload, err := json.Marshal(body)
	if err != nil {
		return err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.BaseURL+upstreamPath, bytes.NewReader(payload))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	if c.AuthToken != "" {
		req.Header.Set("Authorization", "Bearer "+c.AuthToken)
	}
	resp, err := c.http.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, resp.Body)
	if resp.StatusCode >= 300 {
		return fmt.Errorf("upstream %s returned %d", upstreamPath, resp.StatusCode)
	}
	return nil
}

func (c *Client) Reachable() bool {
	// Same direct transport as every other upstream call (#2546 P2.2): the bearer
	// token never goes through an environment proxy or follows a redirect.
	client := newHTTPClient(3 * time.Second)
	req, err := http.NewRequest(http.MethodGet, c.BaseURL+c.HealthPath, nil)
	if err != nil {
		return false
	}
	if c.AuthToken != "" {
		req.Header.Set("Authorization", "Bearer "+c.AuthToken)
	}
	resp, err := client.Do(req)
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	return resp.StatusCode < 500
}

// DirectForTest reports whether c uses the shared direct transport and refuses
// redirects. Tests only.
func DirectForTest(c *Client) bool {
	t, ok := c.http.Transport.(*http.Transport)
	return ok && t == directTransport && t.Proxy == nil && c.http.CheckRedirect != nil
}
