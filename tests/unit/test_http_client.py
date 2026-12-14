"""The SaaS connectors' HTTPS client (connectors/http.py): a body that ends short of its
Content-Length is refused, never read as a shorter file (gap T116, CLAUDE.md: never silently
truncate); stream() gives the whole body a block at a time, throttling retried before it starts;
capped() takes one byte past the limit and closes the stream. A local server, invented bytes."""

import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from pii_app.connectors import http
from pii_app.connectors.http import Http, HttpStatus, capped


@pytest.fixture
def server():
    state = {"body": b"", "extra": 0, "throttle": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if state["throttle"]:
                state["throttle"] -= 1
                self.send_response(429)
                self.send_header("Retry-After", "1")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(state["body"]) + state["extra"]))
            self.end_headers()
            self.wfile.write(state["body"])  # then the connection closes (HTTP/1.0)

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield state, f"http://127.0.0.1:{httpd.server_port}/file"
    httpd.shutdown()


def client():
    return Http({}, sleep=lambda seconds: None)


def test_whole_bodies_are_sent_and_streamed(server):
    state, url = server
    state["body"] = bytes(range(256)) * 9_000  # past one READ_BLOCK
    assert client().send(urllib.request.Request(url)) == state["body"]
    chunks = list(client().stream(urllib.request.Request(url)))
    assert b"".join(chunks) == state["body"] and len(chunks) > 1


@pytest.mark.parametrize("how", ["send", "stream"])
def test_a_body_short_of_its_length_is_refused(server, how):
    state, url = server
    state["body"], state["extra"] = b"name,email\nAsha,asha@example.com\n", 500
    with pytest.raises(HttpStatus) as error:
        if how == "send":
            client().send(urllib.request.Request(url))
        else:
            b"".join(client().stream(urllib.request.Request(url)))
    assert error.value.status == 0


def test_a_stream_retries_throttling_before_the_body(server):
    state, url = server
    state["body"], state["throttle"] = b"hello", 2
    c = client()
    assert b"".join(c.stream(urllib.request.Request(url))) == b"hello"
    assert c.stats["throttled_retries"] == 2
    assert c.stats["http_requests"] == 3
    assert c.stats["http_failures"] == 2
    assert c.stats["throttle_retry_wait_ms"] == 2_000


def test_capped_takes_one_byte_past_the_limit_and_closes(monkeypatch):
    monkeypatch.setattr(http, "MAX_BYTES", 10)
    closed = []

    def chunks():
        try:
            for _ in range(100):
                yield b"abcd"
        finally:
            closed.append(True)

    assert capped(chunks()) == b"abcdabcdabc" and closed == [True]
    assert capped(iter([b"abc"])) == b"abc"
