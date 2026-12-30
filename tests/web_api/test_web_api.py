import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import unquote

import pytest

from backbone.core import Caller, SourceError
from backbone.knowledge import WebAPI
from tests.contracts import contract, source_contract

PATHS = [{"id": "shipments", "path": "/shipments/{order_id}", "about": "carrier of an order"}]


@pytest.fixture
def api(company):
    return WebAPI(company.start_service(), PATHS)


@contract
def test_contract(api, allow):
    source_contract(api, allow("ana"), allow("eli"), "/shipments/1001", "Norpost")


@pytest.mark.parametrize("path", ["/admin", "//evil.example/x", "http://evil.example/", "/shipments/1/../../admin", "/shipments/1?as=dia"])
def test_only_listed_paths(api, allow, path):
    who = allow("ana")
    with pytest.raises(SourceError, match="not available"):
        api.fetch(who[0], path, who[1])


def test_the_service_learns_who_is_asking(api, allow):
    who = allow("ben")
    with pytest.raises(SourceError, match="403"):
        api.fetch(who[0], "/shipments/1001", who[1])


@pytest.fixture
def echo():
    """A service that answers with who is asking, or with a long text."""
    class Echo(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"x" * 50_000 if self.path == "/things/long" else self.headers["X-On-Behalf-Of"].encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a): pass
    server = HTTPServer(("127.0.0.1", 0), Echo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    api = WebAPI(f"http://127.0.0.1:{server.server_port}", [{"id": "things", "path": "/things/{id}", "about": "things"}])
    yield lambda path, who="ana": api.fetch(Caller(who), path, lambda action, resource: True)[0]
    server.shutdown()


def test_any_user_id_reaches_the_service_unchanged(echo):
    for plain in ("ana", "ana.b+c@example.com", "auth0|123"):
        assert echo("/things/1", plain).content == plain
    odd = ["josé", "Анна", "ana ", "ana", "100%", "100%25", "a\r\nX-On-Behalf-Of: dia"]
    sent = [echo("/things/1", who).content for who in odd]
    assert [unquote(s) for s in sent] == odd
    assert len(set(sent)) == len(odd), "two people must not look the same to the service"


def test_a_long_reply_is_cut_and_says_so(echo):
    assert not echo("/things/1").cut
    long = echo("/things/long")
    assert long.cut and long.content.endswith("(the rest of this reply was left out)") and len(long.content) < 21_000
