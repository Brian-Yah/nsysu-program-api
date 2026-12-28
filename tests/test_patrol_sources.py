import io
import urllib.request
from email.message import Message
from urllib.response import addinfourl

import pytest

from nsysu_program_api import core
from nsysu_program_api.core import CATALOG_URL, ProgramSourceFetcher, validate_program_url

PDF = "http://140.117.153.69/ctdr/files/20260813142042992.pdf"


@pytest.fixture
def transport(monkeypatch):
    """Exercise the real opener and redirect handlers, intercepting only the transport."""
    pending = []
    calls = []

    def respond(_self, _connection, request, **kwargs):
        calls.append((request.full_url, request.timeout, request.get_header("User-agent")))
        body, headers, status = pending.pop(0)
        if isinstance(body, Exception):
            raise body
        info = Message()
        for key, value in headers.items():
            info[key] = value
        response = addinfourl(io.BytesIO(body), info, request.full_url, status)
        response.msg = "mock"
        return response

    monkeypatch.setattr(urllib.request.AbstractHTTPHandler, "do_open", respond)
    monkeypatch.setattr(core.time, "sleep", lambda _: None)
    return pending, calls


@pytest.mark.parametrize("url", [
    CATALOG_URL,
    PDF,
    PDF.replace("http:", "https:"),
    "https://ctdr.nsysu.edu.tw/files/program-1.PDF",
    "https://ctdr.nsysu.edu.tw/ctdr/files/program.pdf",
])
def test_official_sources_are_accepted(transport, url):
    pending, calls = transport
    catalog = url == CATALOG_URL
    data = b"<html>catalog</html>" if catalog else b"%PDF-1.4"
    mime = "text/html; charset=utf-8" if catalog else "application/pdf"
    pending.append((data, {"Content-Type": mime, "Content-Length": str(len(data))}, 200))
    response = ProgramSourceFetcher("patrol", timeout=12).get(url)
    assert calls == [(url, 12, "patrol")]
    assert response.url == url
    assert response.body == data


@pytest.mark.parametrize("url", [
    "https://outside.example/files/program.pdf",
    "https://ctdr.nsysu.edu.tw:443/files/program.pdf",
    "https://name@ctdr.nsysu.edu.tw/files/program.pdf",
    "http://ctdr.nsysu.edu.tw/files/program.pdf",
    "https://ctdr.nsysu.edu.tw/files/../program.pdf",
    "https://ctdr.nsysu.edu.tw/files/program.pdf?query=1",
    "https://ctdr.nsysu.edu.tw/files/program.pdf#section",
    "https://ctdr.nsysu.edu.tw/files/%2e%2e%2fprogram.pdf",
    "https://ctdr.nsysu.edu.tw/files/program.pdf\n",
    "http://140.117.153.69/other/files/program.pdf",
    CATALOG_URL + "?other",
])
def test_rejects_unapproved_targets_before_request(transport, url):
    _, calls = transport
    with pytest.raises(ValueError):
        validate_program_url(url)
    with pytest.raises(ValueError):
        ProgramSourceFetcher("patrol").get(url)
    assert not calls


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_never_follows_an_intermediate_hop(transport, status):
    pending, calls = transport
    pending.append((b"", {"Location": "https://outside.example/file.pdf"}, status))
    with pytest.raises(ValueError):
        ProgramSourceFetcher("patrol").get(PDF)
    assert len(calls) == 1


@pytest.mark.parametrize(("body", "headers"), [
    (b"no", {"Content-Type": "application/pdf"}),
    (b"%PDF-1", {"Content-Type": "text/html"}),
    (b"%PDF-1", {"Content-Type": "application/pdf", "Content-Length": "1000000"}),
    (b"%PDF-1", {"Content-Type": "application/pdf", "Content-Length": "7"}),
    (b"%PDF-too big", {"Content-Type": "application/pdf"}),
])
def test_rejects_invalid_pdf_responses(monkeypatch, transport, body, headers):
    pending, calls = transport
    monkeypatch.setattr(core, "_PROGRAM_PDF_LIMIT", 9)
    pending.append((body, headers, 200))
    with pytest.raises(ValueError):
        ProgramSourceFetcher("patrol").get(PDF)
    assert len(calls) == 1


def test_transient_failures_retry_but_have_a_limit(transport):
    pending, calls = transport
    fetcher = ProgramSourceFetcher("patrol", attempts=2)
    pending.extend([
        (TimeoutError(), {}, 0),
        (b"<table></table>", {"Content-Type": "text/html"}, 200),
    ])
    assert fetcher.get(CATALOG_URL).status == 200
    assert len(calls) == 2
    pending.extend([(b"", {}, 503)] * 2)
    with pytest.raises(RuntimeError, match="after 2 attempts"):
        fetcher.get(CATALOG_URL)
    assert len(calls) == 4
