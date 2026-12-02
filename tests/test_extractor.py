"""Tests for ui_auditer.extractor — UIProperties, helper logic and Session.

The dataclass tests always run. ``TestSession`` needs Playwright + Chromium;
it skips (rather than fails) on a machine that has not run
``playwright install``, so the suite stays usable before setup is finished.
"""

import threading
from dataclasses import asdict
from pathlib import Path

import pytest

from tests.fixtures.site.server import make_server
from ui_auditer.extractor import Session, UIProperties, extract

FIXTURE = Path(__file__).parent / "fixtures" / "audit_page.html"


class TestUIProperties:
    def test_default_values(self):
        props = UIProperties(url="https://example.com")
        assert props.url == "https://example.com"
        assert props.title == ""
        assert props.colors == []
        assert props.fonts == []
        assert props.font_sizes == []
        assert props.is_dark_mode is False
        assert props.has_animations is False
        assert props.total_elements == 0
        assert props.max_dom_depth == 0
        assert props.buttons_count == 0
        assert props.links_count == 0
        assert props.inputs_count == 0
        assert props.text_density == 0.0
        assert props.contrast_ratios == []
        assert props.contrast_samples == []
        assert props.font_size_weights == {}
        assert props.running_animations == 0
        assert props.keyframe_animations == 0
        assert props.longest_text_block == 0
        assert props.scroll_depth_ratio == 0.0
        assert props.blocking_overlay is False
        assert props.autoplay_media == 0
        assert props.hidden_navigation is False
        assert props.same_origin_links == []
        assert props.tap_targets == []
        assert props.landmarks == {}

    def test_custom_values(self):
        props = UIProperties(
            url="https://test.com",
            title="Test Page",
            is_dark_mode=True,
            has_animations=True,
            fonts=["Inter", "Fira Code"],
            font_sizes=["14px", "16px"],
            total_elements=300,
            max_dom_depth=15,
            buttons_count=10,
            links_count=25,
            inputs_count=3,
            text_density=0.42,
            colors=["rgb(0,0,0)", "rgb(255,255,255)"],
        )
        assert props.url == "https://test.com"
        assert props.title == "Test Page"
        assert props.is_dark_mode is True
        assert len(props.fonts) == 2
        assert props.text_density == 0.42

    def test_dataclass_is_hashable_via_url(self):
        """Ensure we can use props in dicts/sets by URL."""
        props = UIProperties(url="https://example.com")
        d = {props.url: props}
        assert "https://example.com" in d

    def test_multiple_instances_independent(self):
        p1 = UIProperties(url="https://a.com")
        p2 = UIProperties(url="https://b.com")
        p1.fonts.append("Arial")
        assert p2.fonts == []  # no shared state


# Two fields are not byte-stable across two renders of the same page, so they
# are compared loosely instead of exactly:
#   running_animations — depends where the spinner is in its keyframe cycle.
#   text_density       — sums text line boxes over body's box, so font loading
#                        and sub-pixel layout move it in the third decimal.
_VOLATILE = {"running_animations", "text_density"}


def _comparable(props: UIProperties) -> dict:
    """asdict() minus the two fields that jitter between renders."""
    return {k: v for k, v in asdict(props).items() if k not in _VOLATILE}


@pytest.fixture
def session():
    """A real browser for one test; skips when setup is incomplete.

    Function-scoped on purpose: Playwright's sync API allows one driver at a
    time per thread, so a session cannot stay open across tests that launch
    their own browser.
    """
    live = Session(timeout=20000)
    try:
        live.open()
    except RuntimeError as exc:
        pytest.skip(str(exc))
    yield live
    live.close()


class TestSession:
    def test_measure_matches_extract_field_for_field(self):
        """The refactor must not drop, rename or reshape a single field."""

        def _run_with(browser_owner):
            return browser_owner(FIXTURE.as_uri())

        def _via_wrapper(uri):
            return extract(uri, timeout=20000)

        def _via_session(uri):
            with Session(20000) as live:
                return live.measure(uri, timeout=20000)

        # Sequentially: one sync driver per thread at a time.
        wrapper = _run_with(_via_wrapper)
        direct = _run_with(_via_session)
        assert set(asdict(direct)) == set(asdict(wrapper))
        assert _comparable(direct) == _comparable(wrapper)
        assert direct.text_density == pytest.approx(wrapper.text_density, abs=0.01)

    def test_injected_css_does_not_leak_into_the_next_measurement(self, session):
        """Each measure() gets a fresh context, so --apply cannot pollute."""
        uri = FIXTURE.as_uri()
        # The fixture ships a 2.85:1 sample that must survive a fixed re-render.
        assert min(session.measure(uri, timeout=20000).contrast_ratios) < 3

        fixed = session.measure(
            uri,
            timeout=20000,
            inject_css="body * { color: #000 !important; background: #fff !important; }",
        )
        assert min(fixed.contrast_ratios) > 4.5

        assert min(session.measure(uri, timeout=20000).contrast_ratios) < 3

    def test_close_is_idempotent_and_measure_needs_an_open_session(self):
        live = Session()
        with pytest.raises(RuntimeError, match="not open"):
            live.measure(FIXTURE.as_uri())

        live.open()
        live.open()  # reuse, not a second driver
        assert live._browser is not None

        live.close()
        live.close()
        with pytest.raises(RuntimeError, match="not open"):
            live.measure(FIXTURE.as_uri())

    def test_page_is_one_persistent_page_per_session(self, session):
        """The agent needs state to survive between actions."""
        first = session.page()
        assert session.page() is first
        first.set_content("<h1>kept</h1>")
        assert "kept" in session.page().content()


@pytest.fixture(scope="module")
def site():
    """The fixture origin, for tests that need cookies and redirects."""
    server = make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.base_url
    server.shutdown()
    server.server_close()


class TestMeasureCurrentPage:
    """The live-page path: score where the agent is, not a fresh render."""

    def test_reads_the_page_it_is_already_on(self, session, site):
        session.page().goto(site + "/signup", wait_until="domcontentloaded")
        props = session.measure_current_page()
        assert props.url == site + "/signup"
        assert props.title == "Fixture Sign Up"
        assert props.contrast_ratios  # the contrast pipeline still ran
        assert props.buttons_count >= 1

    def test_keeps_the_cookies_the_journey_earned(self, session, site):
        """A fresh context would be redirected straight back to /signup."""
        page = session.page()
        page.goto(site + "/signup", wait_until="domcontentloaded")
        page.fill("#email", "visitor@example.com")
        page.fill("#password", "secret123")
        page.click("button[type=submit]")
        page.wait_for_url("**/pricing")

        props = session.measure_current_page()
        assert props.url == site + "/pricing"
        assert session.page() is page  # same context throughout

    def test_leaves_the_page_usable(self, session, site):
        page = session.page()
        page.goto(site + "/signup", wait_until="domcontentloaded")
        session.measure_current_page()
        assert not page.is_closed()
        page.fill("#email", "still@here.com")
        assert page.input_value("#email") == "still@here.com"
