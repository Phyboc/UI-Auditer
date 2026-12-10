"""Tests for ui_auditer.cli — flag wiring without launching a browser.

``Session`` is monkeypatched, so these tests cover the orchestration: which
personas get scored, how --apply calls back into measurement, how many browser
launches a run costs, what the JSON payload contains and which exit codes the
CI flags produce.
"""

import json

import pytest
from click.testing import CliRunner

from ui_auditer import cli as cli_module
from ui_auditer.extractor import UIProperties


def _props(**overrides) -> UIProperties:
    base = {
        "url": "https://example.com",
        "title": "Example",
        "total_elements": 40,
        "max_dom_depth": 6,
        "buttons_count": 4,
        "links_count": 8,
        "inputs_count": 1,
        "text_density": 0.3,
        "font_sizes": ["16px"],
        "font_size_weights": {"16px": 400},
        "contrast_samples": [{"ratio": 12.0, "font_size_px": 16.0, "bold": False}],
        "contrast_ratios": [12.0],
    }
    base.update(overrides)
    return UIProperties(**base)


class _FakeSession:
    """Stand-in for extractor.Session that never touches a browser."""

    def __init__(self, timeout=15000):
        self.timeout = timeout
        self.open_count = 0
        self.close_count = 0
        self.measures: list[dict] = []

    def open(self):
        self.open_count += 1
        return self

    def close(self):
        self.close_count += 1

    def measure(self, url, timeout=None, inject_css=None):
        self.measures.append({"url": url, "css": inject_css})
        return self._respond(url, timeout, inject_css)

    def _respond(self, url, timeout, inject_css):
        return _props(url=url)


def _patch_session(monkeypatch, respond=None):
    """Replace cli.Session and return every instance created, in order."""
    created = []

    class Fake(_FakeSession):
        def __init__(self, timeout=15000):
            super().__init__(timeout)
            if respond is not None:
                self._respond = respond
            created.append(self)

    monkeypatch.setattr(cli_module, "Session", Fake)
    return created


@pytest.fixture
def extracted(monkeypatch):
    """Record every measure() call and return a plain, scoreable page."""
    calls = []

    def _respond(url, timeout=None, inject_css=None):
        calls.append({"url": url, "css": inject_css})
        return _props(url=url)

    _patch_session(monkeypatch, _respond)
    return calls


def _run(*args, input=None):
    return CliRunner().invoke(cli_module.main, list(args), input=input)


def _payload(output: str) -> dict:
    return json.loads(output[output.index("{"):])


class TestBasics:
    def test_json_payload_keeps_its_shape(self, extracted):
        result = _run("example.com", "--json")
        assert result.exit_code == 0
        payload = _payload(result.output)
        assert set(payload) == {"properties", "score", "fixes"}
        assert payload["properties"]["url"] == "https://example.com"

    def test_bare_host_gets_https(self, extracted):
        _run("example.com", "--json")
        assert extracted[0]["url"] == "https://example.com"


class TestCompare:
    def test_scores_every_persona_from_one_render(self, extracted):
        payload = _payload(_run("example.com", "--json", "--compare").output)
        assert len(payload["comparison"]) == 5
        assert len(extracted) == 1  # one render, five scores
        names = {r["persona_name"] for r in payload["comparison"]}
        assert "Elderly Digital Novice" in names

    def test_comparison_is_sorted_by_score(self, extracted):
        payload = _payload(_run("example.com", "--json", "--compare").output)
        scores = [r["overall_score"] for r in payload["comparison"]]
        assert scores == sorted(scores, reverse=True)


class TestInteractive:
    def test_one_render_serves_every_persona(self, extracted):
        result = _run("example.com", "--interactive", input="elderly\nq\n")
        assert result.exit_code == 0
        assert len(extracted) == 1  # rendered once, then re-scored
        assert "Gen-Z Tech Early Adopter" in result.output
        assert "Elderly Digital Novice" in result.output

    def test_switching_personas_never_re_measures(self, extracted):
        _run("example.com", "--interactive", input="elderly\nminimalist\ncorporate\n")
        assert len(extracted) == 1

    def test_eof_ends_the_session(self, extracted):
        result = _run("example.com", "--interactive")
        assert result.exit_code == 0
        assert len(extracted) == 1

    def test_an_unknown_persona_is_explained_and_the_loop_continues(self, extracted):
        result = _run("example.com", "--interactive", input="nope\nelderly\n")
        assert result.exit_code == 0
        assert "No persona matching 'nope'" in result.output
        assert "Elderly Digital Novice" in result.output

    def test_the_initial_persona_can_be_chosen(self, extracted):
        result = _run("example.com", "--interactive", "--persona", "elderly")
        assert result.exit_code == 0
        assert "Elderly Digital Novice" in result.output
        assert "Gen-Z Tech Early Adopter" not in result.output

    def test_interactive_is_exclusive_with_one_shot_modes(self, extracted):
        result = _run("example.com", "--interactive", "--crawl", "1")
        assert result.exit_code == 1
        assert "--interactive scores one rendered page" in result.output
        assert extracted == []  # refused before spending a render

    def test_interactive_does_not_silently_ignore_fail_under(self, extracted):
        result = _run("example.com", "--interactive", "--fail-under", "90")
        assert result.exit_code == 1
        assert "--fail-under" in result.output


class TestApply:
    def test_apply_requires_fix(self, extracted):
        result = _run("example.com", "--apply")
        assert result.exit_code == 1
        assert "requires --fix" in result.output

    def test_apply_reports_verified_rules(self, extracted, monkeypatch, tmp_path):
        monkeypatch.setattr(
            cli_module,
            "get_suggestions",
            lambda *a, **k: {
                "summary": "Improve contrast",
                "css_fixes": [
                    {
                        "selector": "p",
                        "property": "color",
                        "value": "#000000",
                        "reason": "contrast",
                    }
                ],
                "non_css_suggestions": [],
            },
        )
        target = tmp_path / "fixes.css"
        result = _run("example.com", "--json", "--fix", "--apply", "-o", str(target))
        assert result.exit_code == 0
        payload = _payload(result.output)
        assert payload["apply"]["kept"]
        assert payload["apply"]["steps"][0]["kept"] is True
        assert "#000000" in target.read_text(encoding="utf-8")
        # one render for the audit, one for the candidate rule
        assert len(extracted) == 2

    def test_apply_renders_every_rule_in_one_browser(self, monkeypatch, tmp_path):
        """One launch for the whole verification loop, not one per rule."""

        def _suggest(*a, **k):
            return {
                "summary": "s",
                "css_fixes": [
                    {"selector": "p", "property": "color", "value": "#111", "reason": "r"},
                    {"selector": "h1", "property": "color", "value": "#222", "reason": "r"},
                ],
                "non_css_suggestions": [],
            }

        monkeypatch.setattr(cli_module, "get_suggestions", _suggest)
        created = _patch_session(
            monkeypatch,
            lambda url, timeout=None, inject_css=None: _props(url=url),
        )
        _run("example.com", "--json", "--fix", "--apply", "-o", str(tmp_path / "f.css"))
        assert len(created) == 2  # audit browser + verification browser
        assert len(created[1].measures) == 2  # both rules in that one browser

    def test_without_apply_the_whole_suggestion_file_is_written(
        self, extracted, monkeypatch, tmp_path
    ):
        monkeypatch.setattr(
            cli_module,
            "get_suggestions",
            lambda *a, **k: {
                "summary": "s",
                "css_fixes": [
                    {"selector": "p", "property": "color", "value": "red", "reason": "r"},
                    {"selector": "h1", "property": "color", "value": "blue", "reason": "r"},
                ],
                "non_css_suggestions": [],
            },
        )
        target = tmp_path / "fixes.css"
        _run("example.com", "--json", "--fix", "-o", str(target))
        text = target.read_text(encoding="utf-8")
        assert "red" in text and "blue" in text
        assert len(extracted) == 1


def _run_result(**overrides) -> dict:
    """A finished run with one graded landing and one that could not be measured."""
    result = {
        "success": True,
        "summary": "reached pricing",
        "final_url": "https://example.com/pricing",
        "stuck": None,
        "steps": [
            {"step": 1, "action": "click", "arguments": {"ref": "button:Accept#0"},
             "result": "clicked button:Accept#0 -> https://example.com/pricing"},
        ],
        "page_scores": [
            {"step": 0, "action": "navigate", "url": "https://example.com",
             "score": 80, "grade": "B", "breakdown": {}, "dealbreakers": []},
            {"step": 1, "action": "click", "url": "https://example.com/pricing",
             "error": "TimeoutError: page went away"},
        ],
    }
    result.update(overrides)
    return result


@pytest.fixture
def agent_run(monkeypatch):
    """Replace the browser side of --agent and record how run_task was called."""
    calls = []
    result = {"value": _run_result()}

    def fake_run(task, url, tools, **kwargs):
        calls.append({"task": task, "url": url, "kwargs": kwargs})
        return result["value"]

    monkeypatch.setattr(cli_module, "run_task", fake_run)
    monkeypatch.setattr(cli_module, "BrowserTools", lambda session, **kwargs: "tools")
    return calls, result


class TestAgent:
    def test_the_run_goes_to_the_agent_not_the_audit(self, agent_run, extracted):
        calls, _ = agent_run
        result = _run("example.com", "--json", "--agent", "sign up")
        assert result.exit_code == 0
        assert extracted == []  # the old single-page path was never taken
        assert calls[0]["task"] == "sign up"
        assert calls[0]["url"] == "https://example.com"
        assert calls[0]["kwargs"]["persona"]["name"]

    def test_json_payload_carries_the_run(self, agent_run):
        payload = _payload(_run("example.com", "--json", "--agent", "sign up").output)
        assert set(payload) == {"agent"}
        assert payload["agent"]["final_url"].endswith("/pricing")

    def test_the_report_shows_the_run_and_an_unmeasured_landing(self, agent_run):
        out = _run("example.com", "--agent", "sign up").output
        assert "reached pricing" in out
        assert "error" in out

    def test_the_report_names_the_stuck_run(self, agent_run):
        _, result = agent_run
        result["value"] = _run_result(success=False, summary="", stuck={
            "reason": "repeated-action", "step": 3, "action": "click",
            "detail": "click button:Accept#0 issued 3 times in a row"})
        out = _run("example.com", "--agent", "sign up").output
        assert "repeated-action" in out
        assert "did not finish" not in out

    def test_a_run_that_did_not_finish_exits_one(self, agent_run):
        _, result = agent_run
        result["value"] = _run_result(success=False, summary="blocked")
        assert _run("example.com", "--agent", "sign up").exit_code == 1

    def test_agent_refuses_the_audit_only_flags(self, agent_run):
        result = _run("example.com", "--agent", "sign up", "--crawl", "2")
        assert result.exit_code == 1
        assert "--agent" in result.output

    def test_allow_flags_require_agent(self):
        for flags in (["--allow-origin", "https://extra.example"],
                      ["--allow-destructive"], ["--deny-path", "/settings"],
                      ["--deny-submit"]):
            result = _run("example.com", *flags)
            assert result.exit_code == 1
            assert "require --agent" in result.output

    def test_agent_policy_is_same_origin_and_read_only(self, monkeypatch, extracted):
        captured = {}

        def fake_browser(session, **kwargs):
            captured.update(kwargs)
            return "tools"

        def fake_run(task, url, tools, **kwargs):
            return _run_result()

        monkeypatch.setattr(cli_module, "BrowserTools", fake_browser)
        monkeypatch.setattr(cli_module, "run_task", fake_run)
        _run("example.com", "--agent", "sign up")

        policy = captured["policy"]
        assert policy.allows_url("https://example.com/pricing")
        assert not policy.allows_url("https://other.example/pricing")
        assert policy.allow_destructive is False

    def test_agent_can_allow_extra_origins_and_destructive_clicks(
            self, monkeypatch, extracted):
        captured = {}

        def fake_browser(session, **kwargs):
            captured.update(kwargs)
            return "tools"

        monkeypatch.setattr(cli_module, "BrowserTools", fake_browser)
        monkeypatch.setattr(cli_module, "run_task",
                            lambda task, url, tools, **kwargs: _run_result())
        _run("example.com", "--agent", "sign up",
             "--allow-origin", "extra.example",
             "--allow-destructive")

        policy = captured["policy"]
        assert policy.allows_url("https://extra.example/docs")
        assert policy.allow_destructive is True

    def test_agent_can_deny_a_path(self, monkeypatch, extracted):
        captured = {}

        def fake_browser(session, **kwargs):
            captured.update(kwargs)
            return "tools"

        monkeypatch.setattr(cli_module, "BrowserTools", fake_browser)
        monkeypatch.setattr(cli_module, "run_task",
                            lambda task, url, tools, **kwargs: _run_result())
        _run("example.com", "--agent", "sign up", "--deny-path", "/settings")

        policy = captured["policy"]
        assert not policy.allows_url("https://example.com/settings")
        assert policy.allows_url("https://example.com/pricing")

    def test_agent_can_deny_form_submission(self, monkeypatch, extracted):
        captured = {}

        def fake_browser(session, **kwargs):
            captured.update(kwargs)
            return "tools"

        monkeypatch.setattr(cli_module, "BrowserTools", fake_browser)
        monkeypatch.setattr(cli_module, "run_task",
                            lambda task, url, tools, **kwargs: _run_result())
        _run("example.com", "--agent", "sign up", "--deny-submit")

        assert captured["policy"].allow_submit is False

    def test_fail_under_sees_the_worst_landing(self, agent_run):
        _, result = agent_run
        result["value"] = _run_result(page_scores=[
            {"step": 0, "action": "navigate", "url": "https://example.com",
             "score": 12, "grade": "F", "breakdown": {}, "dealbreakers": []},
        ])
        run = _run("example.com", "--json", "--agent", "sign up", "--fail-under", "50")
        assert run.exit_code == 1

    def test_screenshots_require_the_agent(self):
        result = _run("example.com", "--screenshots", "shots")
        assert result.exit_code == 1
        assert "require --agent" in result.output

    def test_screenshots_reach_the_runner(self, agent_run):
        calls, _ = agent_run
        _run("example.com", "--agent", "sign up", "--screenshots", "shots")
        assert calls[0]["kwargs"]["screenshot_dir"] == "shots"

    def test_max_steps_reaches_the_runner(self, agent_run):
        calls, _ = agent_run
        _run("example.com", "--agent", "sign up", "--max-steps", "5")
        assert calls[0]["kwargs"]["max_steps"] == 5

    def test_max_steps_defaults_to_twelve(self, agent_run):
        calls, _ = agent_run
        _run("example.com", "--agent", "sign up")
        assert calls[0]["kwargs"]["max_steps"] == 12

    def test_max_steps_must_be_positive(self, agent_run):
        calls, _ = agent_run
        assert _run("example.com", "--agent", "sign up", "--max-steps", "0").exit_code == 2
        assert calls == []


class TestExitCodes:
    def test_fail_under_too_high_exits_one(self, extracted):
        result = _run("example.com", "--json", "--fail-under", "101")
        assert result.exit_code == 1

    def test_fail_under_zero_passes(self, extracted):
        assert _run("example.com", "--json", "--fail-under", "0").exit_code == 0

    def test_fail_under_sees_the_worst_crawled_page(self, monkeypatch):
        def _respond(url, timeout=None, inject_css=None):
            return _props(url=url, same_origin_links=["https://example.com/bad"])

        _patch_session(monkeypatch, _respond)
        # The start page and the crawled page score identically, so a threshold
        # above both must fail through the crawl branch as well.
        assert _run("example.com", "--json", "--crawl", "1", "--fail-under", "101").exit_code == 1

    def test_fail_under_explains_itself_without_json(self, extracted):
        result = _run("example.com", "--fail-under", "101")
        assert result.exit_code == 1
        assert "below --fail-under" in result.output


class TestCrawl:
    def test_scores_discovered_links(self, monkeypatch):
        calls = []

        def _respond(url, timeout=None, inject_css=None):
            calls.append(url)
            return _props(
                url=url,
                same_origin_links=[
                    "https://example.com/a",
                    "https://example.com/b",
                    "https://example.com/c",
                ],
            )

        _patch_session(monkeypatch, _respond)
        payload = _payload(_run("example.com", "--json", "--crawl", "2").output)
        assert len(payload["pages"]) == 2
        assert payload["pages"][0]["url"] == "https://example.com/a"
        assert len(calls) == 3  # start page + two links

    def test_the_crawl_reuses_one_browser(self, monkeypatch):
        """The point of Session: one launch, however many links."""

        def _respond(url, timeout=None, inject_css=None):
            return _props(
                url=url,
                same_origin_links=["https://example.com/a", "https://example.com/b"],
            )

        created = _patch_session(monkeypatch, _respond)
        _run("example.com", "--json", "--crawl", "2")
        assert len(created) == 1
        assert len(created[0].measures) == 3

    def test_a_failing_page_does_not_abort_the_crawl(self, monkeypatch):
        def _respond(url, timeout=None, inject_css=None):
            if url.endswith("/broken"):
                raise TimeoutError("navigation timed out")
            return _props(url=url, same_origin_links=["https://example.com/broken"])

        _patch_session(monkeypatch, _respond)
        result = _run("example.com", "--json", "--crawl", "1")
        payload = _payload(result.output)
        assert result.exit_code == 0
        assert payload["pages"][0]["error"].startswith("navigation timed out")
