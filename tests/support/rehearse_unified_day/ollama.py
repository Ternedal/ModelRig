"""Ollama's list of models, and nothing else: no model answers here. The file no-embedder beside this one, when it
is there, takes the documents' model off the list."""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

from book import HERE, write_down


class Played(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.requestline != "GET /api/tags HTTP/1.1":  # as it was sent: the server mends self.path
            self.send_error(404)
            return
        names = ["played:7b"] + ([] if (HERE / "no-embedder").exists() else ["nomic-embed-text:latest"])
        body = json.dumps({"models": [{"name": name} for name in names]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def parse_request(self):
        good = super().parse_request()
        if not good and not self.requestline.strip():
            write_down("ollama", "an empty line")
        return good

    def send_error(self, code, message=None, explain=None):
        """Every refusal ends here, also the server's own: a method it has no answer for, a line it cannot read."""
        write_down("ollama", f"{self.requestline!r} ({code})")
        super().send_error(code, message, explain)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(sys.argv[1])), Played).serve_forever()
