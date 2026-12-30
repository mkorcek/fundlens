"""The ISIN look-up, against a small web server inside the test. The ISINs are made up."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from fundlens.openfigi import LookupUnavailable, Security, look_up

KNOWN = {
    "US0000000002": [
        {"ticker": "AAAG", "exchCode": "GR", "name": "FUND A"},
        {"ticker": "AAA", "exchCode": "US", "name": "FUND A"},
    ],
    # Not a US security: its ticker is not trusted, as it may be another fund's in the US.
    "ZZ0000000008": [{"ticker": "AAA", "exchCode": "US", "name": "OTHER FUND"}],
}


class Figi(BaseHTTPRequestHandler):
    status, requests = 200, []

    def do_POST(self) -> None:  # the name http.server calls
        jobs = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.requests.append(jobs)
        answers = [
            {"data": KNOWN[job["idValue"]]}
            if job["idValue"] in KNOWN
            else {"warning": "No identifier found."}
            for job in jobs
        ]
        self.send_response(self.status)
        self.end_headers()
        self.wfile.write(json.dumps(answers).encode())

    def log_message(self, *args: object) -> None:
        """Quiet."""


@pytest.fixture
def url() -> Iterator[str]:
    Figi.status, Figi.requests = 200, []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Figi)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()
    server.server_close()


def test_only_the_us_listing_of_a_us_security_gives_a_ticker(url: str) -> None:
    assert look_up(["US0000000002", "ZZ0000000008", "ZZ0000000016"], url) == {
        "US0000000002": Security("FUND A", "AAA"),
        "ZZ0000000008": Security("OTHER FUND", None),
        "ZZ0000000016": None,
    }
    # Nothing but the ISINs leaves the app.
    assert Figi.requests[0][0] == {"idType": "ID_ISIN", "idValue": "US0000000002"}


def test_at_most_ten_per_request(url: str) -> None:
    look_up([f"ZZ{i:010}" for i in range(12)], url)
    assert [len(jobs) for jobs in Figi.requests] == [10, 2]


def test_no_answer(url: str) -> None:
    Figi.status = 429  # too many requests
    with pytest.raises(LookupUnavailable):
        look_up(["ZZ0000000008"], url)
