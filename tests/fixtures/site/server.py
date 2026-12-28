"""A local web site for tests. It listens on 127.0.0.1 only."""
import gzip
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from linkgraph.net.guard import Guard


class LocalGuard(Guard):
    """Lets tests reach the fixture server under the name ``site.test``. Nothing else changes."""

    def __init__(self):
        self.answers = {"site.test": ["127.0.0.1"]}

    def resolve(self, host, port):
        return self.answers[host] if host in self.answers else super().resolve(host, port)

    def allows(self, host, address):
        return (host == "site.test" and address == "127.0.0.1") or super().allows(host, address)


def html(title, body):
    return f"<!doctype html><html><head><title>{title}</title></head><body>{body}</body></html>"


class Site:
    def __init__(self):
        self.pages = {}                  # path -> (status, headers, body) or callable
        self.requests = []               # (path, headers)
        self.git_root = None
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                site.handle(self)

            def do_POST(self):
                site.handle(self)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://site.test:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def add(self, path, body="", status=200, headers=None, content_type="text/html"):
        data = body.encode() if isinstance(body, str) else body
        self.pages[path] = (status, {"Content-Type": content_type, **(headers or {})}, data)

    def redirect(self, path, to, status=302):
        self.pages[path] = (status, {"Location": to}, b"")

    def paths(self):
        return [p for p, _ in self.requests if p != "/robots.txt"]

    def handle(self, request):
        path = urlsplit(request.path).path
        self.requests.append((path, dict(request.headers)))
        if self.git_root and path.startswith("/git/"):
            return self.git(request)
        entry = self.pages.get(request.path) or self.pages.get(path)
        if callable(entry):
            entry = entry(request)
        if entry is None:
            entry = (404, {"Content-Type": "text/plain"}, b"missing")
        status, headers, body = entry
        etag = headers.get("ETag")
        if etag and request.headers.get("If-None-Match") == etag:
            status, body = 304, b""
        request.send_response(status)
        for name, value in headers.items():
            request.send_header(name, value)
        if status != 304:
            request.send_header("Content-Length", str(len(body)))
        request.end_headers()
        try:
            request.wfile.write(body)
        except OSError:
            pass

    def git(self, request):
        """Smart HTTP through git's own CGI program, so shallow clones work."""
        split = urlsplit(request.path)
        length = int(request.headers.get("Content-Length") or 0)
        env = {**os.environ, "GIT_PROJECT_ROOT": str(self.git_root), "GIT_HTTP_EXPORT_ALL": "1",
               "PATH_INFO": split.path[len("/git"):], "QUERY_STRING": split.query,
               "REQUEST_METHOD": request.command, "REMOTE_ADDR": "127.0.0.1",
               "CONTENT_TYPE": request.headers.get("Content-Type", ""),
               "CONTENT_LENGTH": str(length),
               "HTTP_CONTENT_ENCODING": request.headers.get("Content-Encoding", ""),
               "GIT_PROTOCOL": request.headers.get("Git-Protocol", "")}
        out = subprocess.run(["git", "http-backend"], input=request.rfile.read(length), env=env,
                             capture_output=True, check=True).stdout
        head, _, body = out.partition(b"\r\n\r\n")
        lines = head.decode().split("\r\n")
        status = next((int(x.split()[1]) for x in lines if x.startswith("Status:")), 200)
        request.send_response(status)
        for line in lines:
            name, _, value = line.partition(": ")
            if name != "Status":
                request.send_header(name, value)
        request.send_header("Content-Length", str(len(body)))
        request.end_headers()
        request.wfile.write(body)


def gzipped(data: bytes):
    return gzip.compress(data)


def slow(seconds):
    def handler(_request):
        time.sleep(seconds)
        return 200, {"Content-Type": "text/plain"}, b"late"
    return handler
