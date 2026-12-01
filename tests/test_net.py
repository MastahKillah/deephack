"""The app's requests over HTTPS: whose certificates they trust (deephack/net.py, #69)."""
import re
import ssl
from pathlib import Path

import certifi
import pytest

from deephack import net, ytdlp

SOURCE = Path(net.__file__).parent


@pytest.fixture(autouse=True)
def made_anew():
    net.context.cache_clear()
    yield
    net.context.cache_clear()


def listed() -> set[bytes]:
    """The certificates of Mozilla's list."""
    text = Path(certifi.where()).read_text(encoding="ascii")
    return {ssl.PEM_cert_to_DER_cert(pem) for pem in re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", text, re.S)}


def test_a_request_trusts_mozillas_list_and_what_windows_trusts():
    context = net.context()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True
    assert net.context() is context                          # made once
    trusted, mozillas = set(context.get_ca_certs(binary_form=True)), listed()
    assert len(mozillas) > 100 and mozillas <= trusted
    theirs = set(ssl.create_default_context().get_ca_certs(binary_form=True))    # the stores' own: an antivirus's root is here
    assert theirs <= trusted


def test_without_the_list_the_stores_are_still_trusted(monkeypatch, tmp_path):
    monkeypatch.setattr(net.certifi, "where", lambda: str(tmp_path / "gone.pem"))
    context = net.context()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True
    assert set(context.get_ca_certs(binary_form=True)) == set(ssl.create_default_context().get_ca_certs(binary_form=True))


def test_a_request_is_opened_with_those_certificates(monkeypatch):
    asked = {}
    monkeypatch.setattr(net.urllib.request, "urlopen", lambda request, **how: asked.update(how, request=request) or "answer")
    assert net.urlopen("https://example.org/", timeout=7) == "answer"
    assert asked == {"request": "https://example.org/", "timeout": 7, "context": net.context()}


def test_nothing_in_the_app_asks_past_it():
    """A request that is opened with Python's own certificates is the bug of #69 again, for that one mode."""
    for path in SOURCE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if path.name != "net.py":
            assert "urllib.request.urlopen(" not in text, path.name
        for line in text.splitlines():
            if "build_opener(" in line:
                assert "HTTPSHandler(context=net.context())" in line, (path.name, line)
            if "YoutubeDL(" in line and path.name != "ytdlp.py":
                assert "YoutubeDL({**ytdlp.QUIET" in line, (path.name, line)


def test_yt_dlp_goes_on_trusting_what_windows_trusts():
    """With certifi installed yt-dlp trusts its list alone, unless it is told not to."""
    import yt_dlp
    from yt_dlp.networking import _helper

    assert _helper.certifi is not None                       # the case this is about: certifi is there for yt-dlp to find
    with yt_dlp.YoutubeDL({**ytdlp.QUIET, "skip_download": True}) as ydl:
        assert "no-certifi" in ydl.params["compat_opts"]
        assert all(handler.prefer_system_certs for handler in ydl._request_director.handlers.values())
