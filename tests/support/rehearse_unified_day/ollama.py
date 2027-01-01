"""Ollama's list of models, and nothing else: no model answers here."""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"models": [{"name": "played:7b"}, {"name": "nomic-embed-text:latest"}]}).encode())

    def log_message(self, *a):
        pass


HTTPServer(("127.0.0.1", 11434), H).serve_forever()
