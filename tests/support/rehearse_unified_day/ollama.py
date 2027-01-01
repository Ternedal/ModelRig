"""Ollama's list of models, and nothing else: no model answers here. Any other question is refused, and written
down in unknown.txt beside this file, which the rehearsal reads at the end. The file no-embedder, when it is
there, takes the documents' model off the list."""
import json
import pathlib
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = pathlib.Path(__file__).resolve().parent


class Played(BaseHTTPRequestHandler):
    def answer(self):
        known = (self.command, self.path) == ("GET", "/api/tags")
        names = ["played:7b"] + ([] if (HERE / "no-embedder").exists() else ["nomic-embed-text:latest"])
        if not known:
            with (HERE / "unknown.txt").open("a", encoding="utf-8") as book:
                book.write(f"ollama: {self.command} {self.path}\n")
        body = json.dumps({"models": [{"name": name} for name in names]} if known else {"error": "not played"}).encode()
        self.send_response(200 if known else 404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = answer

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(sys.argv[1])), Played).serve_forever()
