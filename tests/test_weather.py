"""Open-Meteo, as Weather and Scene ask it."""
import json
from io import BytesIO
from urllib.parse import parse_qs, urlsplit

from deephack.modes import weather


def test_get_json_asks_with_the_apps_certificates(monkeypatch):
    """Through deephack/net.py (#69): tests/test_net.py has what that trusts."""
    expected = {"current": {"temperature_2m": 21}}
    captured = {}

    def fake_urlopen(request, *, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return BytesIO(json.dumps(expected).encode("utf-8"))

    monkeypatch.setattr(weather.net, "urlopen", fake_urlopen)

    result = weather._get_json(
        weather.GEOCODE_URL,
        {"name": "New York", "count": 1},
    )

    assert result == expected
    assert captured["timeout"] == 10

    request_url = urlsplit(captured["request"].full_url)
    assert request_url.scheme == "https"
    assert request_url.netloc == "geocoding-api.open-meteo.com"
    assert parse_qs(request_url.query) == {"name": ["New York"], "count": ["1"]}
    assert captured["request"].get_header("User-agent") == "deephack"
