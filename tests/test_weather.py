"""Tests for the shared Open-Meteo HTTP client and TLS configuration."""
import json
import ssl
from io import BytesIO
from urllib.parse import parse_qs, urlsplit

from deephack.modes import weather


def test_ssl_context_is_built_from_certifi_bundle(monkeypatch):
    expected_bundle = "/test/certifi/cacert.pem"
    captured = {}
    sentinel = object()

    monkeypatch.setattr(weather.certifi, "where", lambda: expected_bundle)

    def fake_create_default_context(**kwargs):
        captured.update(kwargs)
        return sentinel

    monkeypatch.setattr(weather.ssl, "create_default_context", fake_create_default_context)

    assert weather._create_ssl_context() is sentinel
    assert captured == {
        "purpose": ssl.Purpose.SERVER_AUTH,
        "cafile": expected_bundle,
    }


def test_shared_ssl_context_verifies_certificates_and_hostnames():
    assert weather.SSL_CONTEXT.verify_mode == ssl.CERT_REQUIRED
    assert weather.SSL_CONTEXT.check_hostname is True
    assert weather.SSL_CONTEXT.get_ca_certs()


def test_get_json_passes_the_shared_ssl_context(monkeypatch):
    expected = {"current": {"temperature_2m": 21}}
    captured = {}

    def fake_urlopen(request, *, timeout, context):
        captured["request"] = request
        captured["timeout"] = timeout
        captured["context"] = context
        return BytesIO(json.dumps(expected).encode("utf-8"))

    monkeypatch.setattr(weather.urllib.request, "urlopen", fake_urlopen)

    result = weather._get_json(
        weather.GEOCODE_URL,
        {"name": "New York", "count": 1},
    )

    assert result == expected
    assert captured["timeout"] == 10
    assert captured["context"] is weather.SSL_CONTEXT

    request_url = urlsplit(captured["request"].full_url)
    assert request_url.scheme == "https"
    assert request_url.netloc == "geocoding-api.open-meteo.com"
    assert parse_qs(request_url.query) == {"name": ["New York"], "count": ["1"]}
    assert captured["request"].get_header("User-agent") == "deephack"
