"""Tests for the local web UI — routes, input rules and rendering."""

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from ui_auditer import web  # noqa: E402
from ui_auditer.extractor import UIProperties  # noqa: E402


def _props(url="https://example.com", **overrides) -> UIProperties:
    values = dict(
        url=url,
        title="Example Page",
        is_dark_mode=False,
        has_animations=True,
        fonts=["Inter"],
        font_sizes=["12px", "14px", "16px"],
        font_size_weights={"12px": 200, "14px": 400, "16px": 100},
        total_elements=180,
        max_dom_depth=9,
        buttons_count=4,
        links_count=12,
        inputs_count=2,
        text_density=0.3,
        colors=["rgb(255, 255, 255)", "rgb(20, 20, 20)"],
        landmarks={"main": 1, "nav": 1},
        # The 16x16 target sits close enough that 2.5.8's spacing exception
        # does not apply, so it stays a finding.
        tap_targets=[
            {"x": 10, "y": 10, "width": 16, "height": 16},
            {"x": 27, "y": 10, "width": 44, "height": 44},
        ],
    )
    values.update(overrides)
    return UIProperties(**values)


@pytest.fixture
def client(monkeypatch):
    """A TestClient whose browser call returns one fixed page."""
    monkeypatch.setattr(web, "_measure", lambda url, timeout: _props(url))
    return TestClient(web.create_app())


# ---------------------------------------------------------------------------
# Input rules
# ---------------------------------------------------------------------------

def test_normalise_url_adds_https_for_a_bare_host():
    assert web.normalise_url("example.com") == "https://example.com"


def test_normalise_url_keeps_an_allowed_scheme():
    assert web.normalise_url("http://127.0.0.1:8765") == "http://127.0.0.1:8765"
    assert web.normalise_url("file:///tmp/page.html") == "file:///tmp/page.html"


def test_normalise_url_refuses_an_unknown_scheme():
    with pytest.raises(ValueError, match="Unsupported URL scheme"):
        web.normalise_url("ftp://example.com/files")


def test_normalise_url_refuses_an_empty_url():
    with pytest.raises(ValueError, match="A URL is required"):
        web.normalise_url("   ")


def test_clamp_timeout_bounds_the_value():
    assert web.clamp_timeout(10) == web.MIN_TIMEOUT
    assert web.clamp_timeout(10 ** 9) == web.MAX_TIMEOUT
    assert web.clamp_timeout("not a number") == web.DEFAULT_TIMEOUT


# ---------------------------------------------------------------------------
# Audit payload
# ---------------------------------------------------------------------------

def test_audit_scores_one_persona(monkeypatch):
    monkeypatch.setattr(web, "_measure", lambda url, timeout: _props())
    payload = web.audit("example.com", "elderly")
    assert payload["url"] == "https://example.com"
    assert [r["persona_name"] for r in payload["results"]] == ["Elderly Digital Novice"]
    assert payload["a11y"]["targets"] == 2
    assert payload["a11y"]["small_count"] == 1


def test_audit_compare_scores_every_persona_from_one_render(monkeypatch):
    calls = []

    def measure(url, timeout):
        calls.append(url)
        return _props()

    monkeypatch.setattr(web, "_measure", measure)
    payload = web.audit("example.com", compare=True)
    assert len(payload["results"]) == 5
    assert calls == ["https://example.com"]


def test_audit_refuses_an_unknown_persona(monkeypatch):
    monkeypatch.setattr(web, "_measure", lambda url, timeout: _props())
    with pytest.raises(ValueError, match="Available slugs"):
        web.audit("example.com", "no_such_persona")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def test_index_renders_the_form(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "UI-Auditer" in response.text
    assert 'name="persona"' in response.text
    assert "Elderly Digital Novice" in response.text


def test_form_post_renders_the_scores(client):
    response = client.post(
        "/audit",
        data={"url": "example.com", "persona": "elderly", "timeout": "15000"},
    )
    assert response.status_code == 200
    assert "Elderly Digital Novice" in response.text
    assert "Overall" in response.text
    assert "Measured page" in response.text


def test_form_post_can_score_all_personas(client):
    response = client.post(
        "/audit", data={"url": "example.com", "persona": "gen_z", "compare": "on"}
    )
    assert response.status_code == 200
    for name in ("Gen-Z Tech Early Adopter", "Elderly Digital Novice",
                 "Corporate Power User", "Minimalist Creative",
                 "Neurodivergent Focus Optimizer"):
        assert name in response.text


def test_form_post_reports_a_bad_persona(client):
    response = client.post("/audit", data={"url": "example.com", "persona": "nope"})
    assert response.status_code == 400
    assert "Available slugs" in response.text


def test_form_post_reports_a_browser_failure(client, monkeypatch):
    def boom(url, timeout):
        raise RuntimeError("Chromium is not installed for Playwright.")

    monkeypatch.setattr(web, "_measure", boom)
    response = client.post("/audit", data={"url": "example.com", "persona": "gen_z"})
    assert response.status_code == 502
    assert "Chromium is not installed" in response.text


def test_api_returns_json(client):
    response = client.get("/api/audit", params={"url": "example.com", "persona": "elderly"})
    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "Example Page"
    assert body["results"][0]["grade"] in set("ABCDF")
    assert body["properties"]["total_elements"] == 180
    assert body["a11y"]["small_count"] == 1


def test_api_returns_400_for_a_bad_url(client):
    response = client.get("/api/audit", params={"url": "ftp://example.com"})
    assert response.status_code == 400
    assert "Unsupported URL scheme" in response.json()["error"]


def test_api_returns_502_when_the_render_fails(client, monkeypatch):
    def boom(url, timeout):
        raise RuntimeError("net::ERR_NAME_NOT_RESOLVED")

    monkeypatch.setattr(web, "_measure", boom)
    response = client.get("/api/audit", params={"url": "https://nope.invalid"})
    assert response.status_code == 502
    assert "ERR_NAME_NOT_RESOLVED" in response.json()["error"]


def test_page_text_is_escaped(client, monkeypatch):
    monkeypatch.setattr(
        web, "_measure", lambda url, timeout: _props(title="<script>alert(1)</script>")
    )
    response = client.post("/audit", data={"url": "example.com", "persona": "gen_z"})
    assert response.status_code == 200
    assert "<script>alert(1)</script>" not in response.text
    assert "&lt;script&gt;" in response.text
