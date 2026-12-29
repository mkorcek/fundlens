"""Downloading the data file, from a small web server inside the test."""

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from fundlens.published import download


class Release(BaseHTTPRequestHandler):
    body, etag, status, cut = b"", "", 200, 0

    def do_GET(self) -> None:  # the name http.server calls
        self.send_response(self.status)
        self.send_header("ETag", self.etag)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body[: len(self.body) - self.cut])

    def log_message(self, *args: object) -> None:
        """Quiet."""


@pytest.fixture
def url() -> Iterator[str]:
    Release.body, Release.etag, Release.status, Release.cut = b"first", '"1"', 200, 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), Release)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/fundlens.duckdb"
    server.shutdown()
    server.server_close()


def test_downloads_once_until_the_file_changes(url: str, tmp_path: Path) -> None:
    first = download(url, tmp_path)
    assert first.read_bytes() == b"first"
    Release.body = b"not sent again: same ETag"
    assert download(url, tmp_path) == first and first.read_bytes() == b"first"
    Release.body, Release.etag = b"second", '"2"'
    second = download(url, tmp_path)
    assert second != first and second.read_bytes() == b"second"
    assert list(tmp_path.iterdir()) == [second]  # the old copy and the partial file are gone


def test_keeps_the_last_copy_when_the_server_fails(url: str, tmp_path: Path) -> None:
    first = download(url, tmp_path)
    Release.status, Release.etag = 500, '"2"'
    assert download(url, tmp_path) == first


def test_no_half_file(url: str, tmp_path: Path) -> None:
    Release.cut = 2
    with pytest.raises(OSError):
        download(url, tmp_path)
    assert list(tmp_path.iterdir()) == []
