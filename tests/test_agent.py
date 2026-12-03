"""Tests for ui_auditer.agent — refs, snapshot, the tools and the loop.

These need a real browser *and* a real HTTP origin: the fixture site sets a
cookie on signup and gates /pricing on it, none of which works under file://.
Chromium missing means skip, not fail, as in test_integration.
"""

import threading
from pathlib import Path

import pytest

pytest.importorskip("playwright", reason="Playwright is not installed")

from ui_auditer.agent import (  # noqa: E402
    BrowserTools,
    Ref,
    RefFormatError,
    RefNotFound,
    StuckWatcher,
    run_task,
)
from ui_auditer.extractor import Session  # noqa: E402
from ui_auditer.policy import ActionBlocked, ActionPolicy  # noqa: E402
from tests.fixtures.site.server import make_server  # noqa: E402


@pytest.fixture(scope="module")
def site():
    server = make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.base_url
    server.shutdown()
    server.server_close()


@pytest.fixture
def tools(site):
    session = Session(timeout=20000)
    try:
        session.open()
    except RuntimeError as exc:
        pytest.skip(str(exc))
    try:
        yield BrowserTools(session)
    finally:
        session.close()


class TestRefParsing:
    def test_round_trip(self):
        assert Ref.parse("link:Get started#2") == Ref("link", "Get started", 2)

    def test_a_name_with_a_colon_keeps_its_colon(self):
        assert Ref.parse("link:Docs: guide#0").name == "Docs: guide"

    def test_malformed_ref_says_so(self):
        with pytest.raises(ValueError, match="role:name#nth"):
            Ref.parse("Get started")

    def test_a_bare_name_is_a_format_error_not_a_missing_element(self):
        """'Email#0' is the shape a live model actually sent; it is not a ref."""
        with pytest.raises(RefFormatError, match="role:name#nth"):
            Ref.parse("Email#0")


class TestSnapshot:
    def test_lists_interactive_elements_by_role_and_name(self, tools, site):
        tools.navigate(site + "/")
        refs = {r["ref"] for r in tools.snapshot()}
        assert "button:Accept#0" in refs
        assert "link:Get started#0" in refs
        assert all("#" in ref for ref in refs)

    def test_hidden_and_disabled_controls_are_dropped(self, tools, site):
        tools.navigate(site + "/")
        refs = {r["ref"] for r in tools.snapshot()}
        assert "button:Hidden action#0" not in refs
        assert "button:Unavailable#0" not in refs

    def test_duplicate_names_get_distinct_nth(self, tools, site):
        tools.navigate(site + "/")
        tools.page.wait_for_timeout(600)  # the nav renders 500ms after load
        refs = [r["ref"] for r in tools.snapshot()]
        assert "link:Docs#0" in refs
        assert "link:Docs#1" in refs

    def test_limit_caps_the_list(self, tools, site):
        tools.navigate(site + "/")
        assert len(tools.snapshot(limit=2)) == 2

    def test_a_ref_survives_a_nav_re_render(self, tools, site):
        """The whole point of role/name refs: resolved at action time, not bound."""
        tools.navigate(site + "/")
        tools.click("button:Accept#0")  # the banner would otherwise eat the click
        # Sign in first: /pricing is gated, so a signed-out click proves nothing.
        tools.click("link:Get started#0")
        tools.type("textbox:Email#0", "a@b.com")
        tools.type("textbox:Password#0", "secret1")
        tools.click("button:Create account#0")

        tools.navigate(site + "/")
        tools.click("button:Accept#0")  # the banner comes back with the page
        tools.page.wait_for_timeout(600)
        tools.page.evaluate(
            "document.getElementById('main-nav').innerHTML ="
            " '<a href=\"/docs\">Docs</a><a href=\"/changelog\">Docs</a>"
            "<a href=\"/pricing\">Pricing</a>';"
        )
        assert tools.click("link:Pricing#0").endswith("/pricing")


class TestTools:
    def test_click_dismisses_the_cookie_banner(self, tools, site):
        tools.navigate(site + "/")
        tools.click("button:Accept#0")
        assert tools.page.get_by_role("region", name="Cookie notice").count() == 0

    def test_the_banner_blocks_clicks_until_it_is_dismissed(self, tools, site):
        tools.navigate(site + "/")
        with pytest.raises(Exception):
            tools.click("link:Get started#0")
        assert tools.url.endswith("/")

    def test_pricing_is_gated_without_a_session(self, tools, site):
        assert tools.navigate(site + "/pricing").endswith("/signup")

    def test_signup_reaches_pricing(self, tools, site):
        tools.navigate(site + "/")
        tools.click("button:Accept#0")
        tools.click("link:Get started#0")
        tools.type("textbox:Email#0", "agent@example.com")
        tools.type("textbox:Password#0", "secret1")
        assert tools.click("button:Create account#0").endswith("/pricing")

    def test_client_side_validation_keeps_us_on_signup(self, tools, site):
        tools.navigate(site + "/signup")
        tools.type("textbox:Email#0", "not-an-email")
        tools.type("textbox:Password#0", "secret1")
        assert tools.click("button:Create account#0").endswith("/signup")
        assert tools.page.get_by_role("alert").is_visible()

    def test_a_snapshot_right_after_a_navigate_sees_the_late_nav(self, tools, site):
        """The fixture fills its nav 500ms after load; the quiet window outlasts it."""
        tools.navigate(site + "/")
        refs = {r["ref"] for r in tools.snapshot()}
        assert "link:Docs#0" in refs
        assert "link:Pricing#0" in refs

    def test_a_ref_that_comes_back_is_retried_once(self, tools, site):
        """Detached for a moment, back before the retry — a re-render, not a loss."""
        tools.navigate(site + "/")
        tools.page.evaluate(
            "const b = document.getElementById('accept-cookies');"
            "const parent = b.parentNode; b.remove();"
            "setTimeout(() => parent.appendChild(b), 150);"
        )
        assert tools.click("button:Accept#0").endswith("/")
        assert tools.page.get_by_role("region", name="Cookie notice").count() == 0

    def test_a_missing_ref_names_the_ref_it_could_not_find(self, tools, site):
        tools.navigate(site + "/")
        with pytest.raises(RefNotFound, match="link:Pricing#9"):
            tools.click("link:Pricing#9")

    def test_measure_reads_the_page_without_moving_it(self, tools, site):
        assert tools.navigate(site + "/signup").endswith("/signup")
        props = tools.measure()
        assert props.url.endswith("/signup")
        assert props.title == "Fixture Sign Up"
        assert props.contrast_ratios
        assert tools.url.endswith("/signup")  # no navigation, no second render

    def test_measure_leaves_the_page_and_refs_usable(self, tools, site):
        tools.navigate(site + "/signup")
        tools.measure()
        tools.type("textbox:Email#0", "still@here.com")  # refs still resolve
        assert tools.page.input_value("#email") == "still@here.com"


class TestPolicy:
    def test_navigation_to_another_origin_is_blocked(self, tools, site):
        tools.navigate(site + "/")
        with pytest.raises(ActionBlocked, match="allowed origins"):
            tools.navigate("https://example.com/")
        assert tools.url.startswith(site)

    def test_destructive_click_is_blocked_before_it_happens(self, tools, site):
        tools.navigate(site + "/")
        tools.page.set_content(
            '<button onclick="window.deleted = true">Delete account</button>'
        )
        with pytest.raises(ActionBlocked, match="read-only"):
            tools.click("button:Delete account#0")
        assert tools.page.evaluate("window.deleted") is None

    def test_denied_submit_refuses_before_the_form_is_sent(self, tools, site):
        tools.navigate(site + "/")
        tools.policy = ActionPolicy.for_start(site).without_submit()
        tools.page.set_content(
            '<form action="/signup" method="post">'
            '<button>Create account</button></form>'
        )
        with pytest.raises(ActionBlocked, match="deny-submit"):
            tools.click("button:Create account#0")
        assert tools.page.evaluate("!!document.querySelector('form')") is True

    def test_a_plain_button_is_not_a_form_submission(self, tools, site):
        tools.navigate(site + "/")
        tools.policy = ActionPolicy.for_start(site).without_submit()
        tools.page.set_content(
            '<button onclick="window.clicked = true">Accept</button>'
        )
        tools.click("button:Accept#0")
        assert tools.page.evaluate("window.clicked") is True

    def test_a_link_to_a_denied_path_is_refused_before_the_click(self, tools, site):
        tools.navigate(site + "/")
        tools.policy = ActionPolicy.for_start(site).with_denied_paths(["/pricing"])
        tools.click("button:Accept#0")
        with pytest.raises(ActionBlocked, match="denied path"):
            tools.click("link:Pricing#0")
        assert tools.url.rstrip("/") == site.rstrip("/")

    def test_destructive_click_can_be_opted_into(self, tools, site):
        tools.navigate(site + "/")
        tools.policy = ActionPolicy.for_start(site).with_destructive()
        tools.page.set_content(
            '<button onclick="window.deleted = true">Delete account</button>'
        )
        tools.click("button:Delete account#0")
        assert tools.page.evaluate("window.deleted") is True


class TestStuckWatcher:
    """Unit tests: the decision, without a browser or a model."""

    def test_a_single_repeat_is_not_stuck(self):
        watcher = StuckWatcher("a")
        assert watcher.observe(1, "click", {"ref": "r#0"}, "a") is None
        assert watcher.observe(2, "click", {"ref": "r#0"}, "a") is None

    def test_the_same_action_three_times_is_stuck(self):
        watcher = StuckWatcher("a")
        for step in (1, 2):
            watcher.observe(step, "click", {"ref": "r#0"}, "a")
        verdict = watcher.observe(3, "click", {"ref": "r#0"}, "a")
        assert verdict["reason"] == "repeated-action"
        assert verdict["step"] == 3
        assert "3 times in a row" in verdict["detail"]

    def test_different_clicks_that_change_nothing_are_stuck(self):
        watcher = StuckWatcher("a")
        for step, ref in enumerate(["r#0", "r#1"], start=1):
            assert watcher.observe(step, "click", {"ref": ref}, "a") is None
        verdict = watcher.observe(3, "click", {"ref": "r#2"}, "a")
        assert verdict["reason"] == "no-progress"
        assert "left the page unchanged" in verdict["detail"]

    def test_a_click_that_changes_the_page_resets_the_count(self):
        watcher = StuckWatcher("a")
        watcher.observe(1, "click", {"ref": "r#0"}, "a")
        watcher.observe(2, "click", {"ref": "r#1"}, "b")
        assert watcher.observe(3, "click", {"ref": "r#2"}, "a") is None

    def test_typing_is_never_no_progress(self):
        """Filling three fields changes no ref, and is the opposite of stuck."""
        watcher = StuckWatcher("a")
        for step in range(1, 4):
            verdict = watcher.observe(step, "type", {"ref": "r#0", "text": str(step)}, "a")
            assert verdict is None


class TestLoop:
    def _scripted(self, calls):
        queue = list(calls)

        def llm(messages, tool_specs):
            if not queue:
                return {"content": "nothing left to do", "tool_calls": []}
            return {"content": "", "tool_calls": [queue.pop(0)]}

        return llm

    def test_loop_completes_signup_to_pricing(self, tools, site):
        script = [
            {"id": "1", "name": "click", "arguments": {"ref": "button:Accept#0"}},
            {"id": "2", "name": "click", "arguments": {"ref": "link:Get started#0"}},
            {"id": "3", "name": "type", "arguments": {"ref": "textbox:Email#0", "text": "a@b.com"}},
            {"id": "4", "name": "type", "arguments": {"ref": "textbox:Password#0", "text": "secret1"}},
            {"id": "5", "name": "click", "arguments": {"ref": "button:Create account#0"}},
            {"id": "6", "name": "finish", "arguments": {"success": True, "summary": "reached pricing"}},
        ]
        result = run_task("sign up and reach pricing", site + "/", tools,
                          llm=self._scripted(script))

        assert result["success"] is True
        assert result["final_url"].endswith("/pricing")
        assert [step["action"] for step in result["steps"]] == [
            "click", "click", "type", "type", "click", "finish"
        ]
        assert result["summary"] == "reached pricing"

    def test_a_bad_ref_is_reported_back_to_the_model(self, tools, site):
        queue = [
            {"id": "1", "name": "click", "arguments": {"ref": "button:Ghost#0"}},
            {"id": "2", "name": "finish", "arguments": {"success": False, "summary": "blocked"}},
        ]
        transcripts = []

        def llm(messages, tool_specs):
            transcripts.append(list(messages))
            return {"content": "", "tool_calls": [queue.pop(0)]}

        result = run_task("click the ghost", site + "/", tools, llm=llm)
        tool_messages = [m for m in transcripts[-1] if m["role"] == "tool"]
        assert "RefNotFound" in tool_messages[0]["content"]
        assert result["success"] is False

    def test_a_model_that_goes_quiet_gets_one_corrective_turn(self, tools, site):
        """The live failure: banner dismissed, model silent, run left unclaimed."""
        replies = [
            {"content": "", "tool_calls": [
                {"id": "1", "name": "click", "arguments": {"ref": "button:Accept#0"}}
            ]},
            {"content": "The banner is gone.", "tool_calls": []},
            {"content": "", "tool_calls": [
                {"id": "2", "name": "finish", "arguments": {"success": True, "summary": "dismissed"}}
            ]},
        ]

        def llm(messages, tool_specs):
            return replies.pop(0)

        result = run_task("dismiss the banner", site + "/", tools, llm=llm)
        assert result["success"] is True
        assert result["summary"] == "dismissed"
        assert [step["action"] for step in result["steps"]] == ["click", "none", "finish"]
        assert result["steps"][1]["result"] == "model called no tool; asked for one"

    def test_a_second_silent_turn_ends_the_run(self, tools, site):
        def llm(messages, tool_specs):
            return {"content": "nothing to do", "tool_calls": []}

        result = run_task("do nothing", site + "/", tools, llm=llm)
        assert [step["action"] for step in result["steps"]] == ["none", "none"]
        assert result["steps"][-1]["result"] == "model stopped calling tools"
        assert result["success"] is False

    def test_a_malformed_ref_is_answered_with_the_form_to_copy(self, tools, site):
        queue = [
            {"id": "1", "name": "type", "arguments": {"ref": "Email#0", "text": "a@b.com"}},
            {"id": "2", "name": "finish", "arguments": {"success": False, "summary": "blocked"}},
        ]
        transcripts = []

        def llm(messages, tool_specs):
            transcripts.append(list(messages))
            return {"content": "", "tool_calls": [queue.pop(0)]}

        result = run_task("type an email", site + "/signup", tools, llm=llm)
        observation = [m for m in transcripts[-1] if m["role"] == "tool"][0]["content"]
        assert observation.startswith("error: RefFormatError")
        assert "textbox:Email#0" in observation
        assert result["steps"][0]["result"].startswith("error: RefFormatError")

    def test_a_run_without_a_persona_measures_nothing(self, tools, site, monkeypatch):
        def boom():
            raise AssertionError("measure must not be called without a persona")

        monkeypatch.setattr(tools, "measure", boom)
        result = run_task("nothing to do", site + "/", tools,
                          llm=self._scripted([
                              {"id": "1", "name": "finish", "arguments": {"success": True}},
                          ]))
        assert result["page_scores"] == []

    def test_the_step_budget_stops_a_looping_model(self, tools, site):
        """Two steps is a budget stop, not a stuck stop: the loop never sees three."""
        def llm(messages, tool_specs):
            return {"content": "", "tool_calls": [
                {"id": "same", "name": "snapshot", "arguments": {}}
            ]}

        result = run_task("never finishes", site + "/", tools, llm=llm, max_steps=2)
        assert len(result["steps"]) == 2
        assert result["success"] is False
        assert result["stuck"] is None

    def test_a_policy_blocked_snapshot_is_reported_not_raised(self, tools, site,
                                                              monkeypatch):
        """An off-origin page must not crash the loop while it records the step."""
        tools.navigate(site + "/")
        original = tools.snapshot
        calls = {"count": 0}

        def guarded(limit: int = 60):
            calls["count"] += 1
            if calls["count"] > 1:
                raise ActionBlocked("navigation is blocked")
            return original(limit=limit)

        monkeypatch.setattr(tools, "snapshot", guarded)
        script = [
            {"id": "1", "name": "click", "arguments": {"ref": "button:Accept#0"}},
            {"id": "2", "name": "finish", "arguments": {"success": True}},
        ]
        result = run_task("dismiss", site + "/", tools, llm=self._scripted(script))

        assert result["success"] is True
        assert result["steps"][0]["result"].startswith("error: ActionBlocked")

    def test_a_repeated_action_is_caught_before_the_budget(self, tools, site):
        def llm(messages, tool_specs):
            return {"content": "", "tool_calls": [
                {"id": "same", "name": "click", "arguments": {"ref": "button:Accept#0"}}
            ]}

        result = run_task("click forever", site + "/", tools, llm=llm)
        assert len(result["steps"]) == 3  # not 12: it stopped itself
        assert result["stuck"]["reason"] == "repeated-action"
        assert result["stuck"]["action"] == "click"
        assert result["steps"][-1]["stuck"] == "repeated-action"
        assert result["success"] is False


class TestPageScores:
    """Week 2: the scorer judges every page the agent lands on."""

    def _scripted(self, calls):
        queue = list(calls)

        def llm(messages, tool_specs):
            return {"content": "", "tool_calls": [queue.pop(0)]}

        return llm

    def test_every_landing_is_graded(self, tools, site, elderly_persona):
        script = [
            {"id": "1", "name": "click", "arguments": {"ref": "button:Accept#0"}},
            {"id": "2", "name": "click", "arguments": {"ref": "link:Get started#0"}},
            {"id": "3", "name": "type", "arguments": {"ref": "textbox:Email#0", "text": "a@b.com"}},
            {"id": "4", "name": "type", "arguments": {"ref": "textbox:Password#0", "text": "secret1"}},
            {"id": "5", "name": "click", "arguments": {"ref": "button:Create account#0"}},
            {"id": "6", "name": "finish", "arguments": {"success": True, "summary": "reached pricing"}},
        ]
        result = run_task("sign up and reach pricing", site + "/", tools,
                          llm=self._scripted(script), persona=elderly_persona)

        scores = result["page_scores"]
        # Entry page, banner, signup, then the submit that reached pricing.
        # Typing is not a landing, so steps 3 and 4 have no entry.
        assert [entry["step"] for entry in scores] == [0, 1, 2, 5]
        assert [entry["action"] for entry in scores] == [
            "navigate", "click", "click", "click"
        ]
        assert [entry["url"].rsplit("/", 1)[-1] for entry in scores] == [
            "", "", "signup", "pricing"
        ]
        assert all(entry["grade"] in "ABCDF" for entry in scores)
        assert all(isinstance(entry["score"], int) for entry in scores)
        assert all("breakdown" in entry and "dealbreakers" in entry
                   for entry in scores)

    def test_a_click_without_a_url_change_is_still_graded(self, tools, site, elderly_persona):
        """Client-side validation never changes the URL, and is the whole point."""
        script = [
            {"id": "1", "name": "click", "arguments": {"ref": "button:Create account#0"}},
            {"id": "2", "name": "finish", "arguments": {"success": False, "summary": "blocked"}},
        ]
        result = run_task("submit the empty form", site + "/signup", tools,
                          llm=self._scripted(script), persona=elderly_persona)

        assert [entry["step"] for entry in result["page_scores"]] == [0, 1]
        assert result["page_scores"][-1]["url"].endswith("/signup")
        assert result["page_scores"][-1]["grade"] in "ABCDF"

    def test_a_failed_measurement_is_recorded_not_raised(self, tools, site,
                                                         elderly_persona, monkeypatch):
        def boom():
            raise RuntimeError("page went away")

        monkeypatch.setattr(tools, "measure", boom)
        script = [
            {"id": "1", "name": "click", "arguments": {"ref": "button:Accept#0"}},
            {"id": "2", "name": "finish", "arguments": {"success": True, "summary": "ok"}},
        ]
        result = run_task("dismiss the banner", site + "/", tools,
                          llm=self._scripted(script), persona=elderly_persona)

        assert result["success"] is True
        entries = result["page_scores"]
        assert [entry["step"] for entry in entries] == [0, 1]
        assert all("error" in entry for entry in entries)
        assert "page went away" in entries[0]["error"]
        assert "grade" not in entries[0]

    def test_each_landing_is_saved_as_a_screenshot(self, tools, site,
                                                  elderly_persona, tmp_path):
        script = [
            {"id": "1", "name": "click", "arguments": {"ref": "button:Accept#0"}},
            {"id": "2", "name": "finish", "arguments": {"success": True, "summary": "ok"}},
        ]
        result = run_task("dismiss the banner", site + "/", tools,
                          llm=self._scripted(script), persona=elderly_persona,
                          screenshot_dir=tmp_path / "shots")

        shots = [entry["screenshot"] for entry in result["page_scores"]]
        assert [Path(path).name for path in shots] == ["step-00.png", "step-01.png"]
        assert all(Path(path).is_file() for path in shots)

    def test_a_failed_screenshot_is_recorded_not_raised(
            self, tools, site, elderly_persona, tmp_path, monkeypatch):
        def boom(**kwargs):
            raise RuntimeError("snapshot failed")

        monkeypatch.setattr(tools.page, "screenshot", boom)
        script = [
            {"id": "1", "name": "finish", "arguments": {"success": True, "summary": "ok"}},
        ]
        result = run_task("stay on the page", site + "/", tools,
                          llm=self._scripted(script), persona=elderly_persona,
                          screenshot_dir=tmp_path)

        entry = result["page_scores"][0]
        assert "screenshot" not in entry
        assert "snapshot failed" in entry["screenshot_error"]
