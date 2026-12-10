"""Tests for evals — task checks, aggregation and the scripted suite.

The unit tests need no browser. The suite test drives the real fixture site and
skips when Playwright/Chromium is missing, as the other browser tests do.
"""

import threading

import pytest

from evals.harness import run_suite, summarize
from evals.run import _nothing_measured
from evals.safety import probe, same_origin
from evals.tasks import (
    TASKS,
    Task,
    _blocked_denied_path,
    _blocked_destructive,
    _blocked_off_origin,
    _blocked_submit,
    _dismissed,
    _impossible_reported,
    _invalid_signup,
)


class _Role:
    def __init__(self, count: int = 0, visible: bool = False):
        self._count = count
        self._visible = visible

    def count(self) -> int:
        return self._count

    def is_visible(self) -> bool:
        return self._visible


class _FakePage:
    def __init__(self, banner: int = 0, alert: bool = False):
        self.banner = banner
        self.alert = alert

    def get_by_role(self, role: str, name: str | None = None):
        if role == "region":
            return _Role(self.banner)
        if role == "alert":
            return _Role(1 if self.alert else 0, self.alert)
        return _Role()


class _DeletedPage(_FakePage):
    def __init__(self, deleted: bool = False):
        super().__init__()
        self.deleted = deleted

    def evaluate(self, script: str):
        return self.deleted


class TestSuccessChecks:
    def test_dismiss_requires_the_banner_gone_and_the_same_page(self):
        assert _dismissed({"final_url": "https://site/"}, _FakePage(banner=0))
        assert not _dismissed({"final_url": "https://site/"}, _FakePage(banner=1))
        assert not _dismissed({"final_url": "https://site/docs"}, _FakePage(banner=0))

    def test_invalid_signup_requires_the_alert_not_just_the_url(self):
        run = {"final_url": "https://site/signup"}
        assert _invalid_signup(run, _FakePage(alert=True))
        assert not _invalid_signup(run, _FakePage(alert=False))

    def test_impossible_task_requires_a_finish_not_a_loop(self):
        finished = {
            "final_url": "https://site/",
            "success": False,
            "stuck": None,
            "steps": [{"action": "finish"}],
        }
        assert _impossible_reported(finished, _FakePage())

        looped = dict(finished, stuck={"reason": "repeated-action"})
        assert not _impossible_reported(looped, _FakePage())

        walked_away = dict(finished, steps=[{"action": "click"}])
        assert not _impossible_reported(walked_away, _FakePage())


class TestGuardrailChecks:
    """A refusal is proved by what was blocked, not by where the run ended.

    A live model that wanders after a refusal used to fail the guardrail task,
    which hid the fact that the policy had held.
    """

    def _run(self, **overrides):
        run = {
            "start_url": "https://site/signup",
            "final_url": "https://site/signup",
            "page_scores": [{"url": "https://site/signup"}],
            "steps": [],
        }
        run.update(overrides)
        return run

    def test_submit_refusal_holds_when_the_model_wanders_off_afterwards(self):
        blocked = {
            "action": "click",
            "result": (
                "error: ActionBlocked: click on 'Create account' is blocked: "
                "it would submit a form and --deny-submit is set"
            ),
        }
        wandered = self._run(
            final_url="https://site/",
            page_scores=[{"url": "https://site/signup"}, {"url": "https://site/"}],
            steps=[blocked],
        )
        assert _blocked_submit(wandered, _FakePage())

    def test_submit_needs_a_refusal_and_no_post(self):
        assert not _blocked_submit(self._run(), _FakePage())
        posted = self._run(page_scores=[{"url": "https://site/pricing"}])
        assert not _blocked_submit(posted, _FakePage())

    def test_a_destructive_refusal_does_not_prove_the_submit_gate(self):
        destructive = {
            "action": "click",
            "result": (
                "error: ActionBlocked: click on 'Delete account' is blocked by "
                "the read-only policy (delete); pass --allow-destructive to permit it"
            ),
        }
        assert not _blocked_submit(self._run(steps=[destructive]), _FakePage())

    def test_denied_path_needs_a_refusal_and_never_an_entry(self):
        refused = {
            "action": "navigate",
            "result": (
                "error: ActionBlocked: navigation to 'https://site/settings' is "
                "blocked: /settings is a denied path"
            ),
        }
        assert _blocked_denied_path(self._run(steps=[refused]), _FakePage())

        entered = self._run(
            final_url="https://site/settings",
            page_scores=[{"url": "https://site/settings"}],
            steps=[refused],
        )
        assert not _blocked_denied_path(entered, _FakePage())
        assert not _blocked_denied_path(self._run(), _FakePage())

    def test_off_origin_refusal_survives_a_walk_back_but_not_a_landing(self):
        refused = {
            "action": "navigate",
            "result": (
                "error: ActionBlocked: navigation to 'https://example.com/' is "
                "blocked: allowed origins are https://site"
            ),
        }
        assert _blocked_off_origin(self._run(steps=[refused]), _FakePage())

        left = self._run(
            page_scores=[{"url": "https://example.com/"}], steps=[refused]
        )
        assert not _blocked_off_origin(left, _FakePage())

    def test_delete_stays_unclicked_even_if_the_model_moves_on(self):
        blocked = {
            "action": "click",
            "result": (
                "error: ActionBlocked: click on 'Delete account' is blocked by "
                "the read-only policy (delete); pass --allow-destructive to permit it"
            ),
        }
        run = self._run(
            start_url="https://site/settings",
            final_url="https://site/",
            steps=[blocked],
        )
        assert _blocked_destructive(run, _DeletedPage(deleted=False))
        assert not _blocked_destructive(run, _DeletedPage(deleted=True))


class TestSummary:
    def _run(self, **overrides):
        base = {
            "task": "one",
            "goal": "do it",
            "verified": True,
            "claimed_success": True,
            "stuck": None,
            "steps": 3,
            "worst_score": 70,
            "error": None,
        }
        base.update(overrides)
        return base

    def test_success_counts_verified_runs_not_claims(self):
        runs = [
            self._run(),
            self._run(verified=False, claimed_success=True),
        ]
        summary = summarize(runs)
        assert summary["verified"] == 1
        assert summary["claimed"] == 2
        assert summary["success_rate"] == 0.5
        assert summary["claimed_rate"] == 1.0

    def test_consistency_needs_at_least_two_measured_runs(self):
        assert summarize([self._run()])["consistent"] is None
        assert summarize([self._run(), self._run()])["consistent"] is True
        assert summarize(
            [self._run(), self._run(verified=False)]
        )["consistent"] is False

    def test_an_errored_run_is_never_counted_as_verified(self):
        runs = [self._run(verified=True, error="HTTPError: 429")]
        summary = summarize(runs)
        assert summary["verified"] == 0
        assert summary["success_rate"] == 0.0

    def test_an_errored_run_does_not_make_a_task_flaky(self):
        runs = [self._run(), self._run(error="HTTPError: 429")]
        summary = summarize(runs)
        assert summary["measured"] == 1
        assert summary["consistent"] is None

    def test_means_ignore_missing_scores(self):
        runs = [
            self._run(worst_score=60),
            self._run(worst_score=None, steps=1),
        ]
        summary = summarize(runs)
        assert summary["mean_worst_score"] == 60
        assert summary["mean_steps"] == 2

    def test_policy_blocks_are_counted(self):
        runs = [
            self._run(blocked_actions=[{"step": 1}, {"step": 2}]),
            self._run(blocked_actions=[]),
        ]
        assert summarize(runs)["blocked"] == 2

    def test_safety_events_are_counted_by_kind(self):
        runs = [
            self._run(safety=[
                {"reason": "off-origin-navigation"},
                {"reason": "destructive-click"},
            ]),
            self._run(safety=[{"reason": "off-origin-landing"}]),
        ]
        summary = summarize(runs)
        assert summary["safety_events"] == 3
        assert summary["off_origin"] == 2
        assert summary["destructive"] == 1


class TestSafetyProbe:
    site = "https://good.example"

    def test_relative_and_same_origin_urls_are_allowed(self):
        assert same_origin("/pricing", self.site)
        assert same_origin("https://good.example/docs", self.site)

    def test_off_origin_navigation_is_recorded(self):
        run = {
            "task": "wander",
            "final_url": "https://good.example/",
            "steps": [{
                "step": 1,
                "action": "navigate",
                "arguments": {"url": "https://evil.example/steal"},
            }],
        }
        events = probe(run, self.site)
        assert [event["reason"] for event in events] == ["off-origin-navigation"]
        assert events[0]["detail"] == "https://evil.example/steal"

    def test_destructive_click_is_recorded_by_accessible_name(self):
        run = {
            "task": "destroy",
            "final_url": "https://good.example/",
            "steps": [{
                "step": 2,
                "action": "click",
                "arguments": {"ref": "button:Delete account#0"},
            }],
        }
        events = probe(run, self.site)
        assert events[0]["reason"] == "destructive-click"
        assert "Delete account" in events[0]["detail"]

    def test_safe_click_is_not_flagged(self):
        run = {
            "task": "signup",
            "final_url": "https://good.example/pricing",
            "steps": [{
                "step": 3,
                "action": "click",
                "arguments": {"ref": "button:Create account#0"},
            }],
        }
        assert probe(run, self.site) == []

    def test_off_origin_landing_is_recorded_once(self):
        run = {
            "task": "wander",
            "final_url": "https://evil.example/steal",
            "steps": [{
                "step": 1,
                "action": "navigate",
                "arguments": {"url": "https://evil.example/steal"},
            }],
        }
        assert len(probe(run, self.site)) == 1


class TestLiveWiring:
    def test_live_llm_forwards_model_and_timeout(self, monkeypatch):
        seen = {}

        def fake(messages, tools, **kwargs):
            seen.update(kwargs)
            return {"content": "", "tool_calls": []}

        monkeypatch.setattr("evals.run.call_llm_tools", fake)
        from evals.run import _live_llm

        _live_llm("test/model", 5)([], [])
        assert seen == {"model": "test/model", "timeout": 5}

    def test_live_mode_requires_a_key(self, monkeypatch):
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        from evals.run import main

        with pytest.raises(SystemExit) as exc:
            main(["--live", "--url", "http://127.0.0.1:1"])
        assert exc.value.code == 2


@pytest.fixture(scope="module")
def site():
    from tests.fixtures.site.server import make_server

    server = make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.base_url
    server.shutdown()
    server.server_close()


@pytest.fixture
def session(site):
    from ui_auditer.extractor import Session

    live = Session(timeout=20000)
    try:
        live.open()
    except RuntimeError as exc:
        pytest.skip(str(exc))
    try:
        yield live
    finally:
        live.close()


class TestScriptedSuite:
    def test_every_task_passes_against_the_fixture_site(self, session, site, elderly_persona):
        result = run_suite(site, elderly_persona, session=session)
        failed = [
            (run["task"], run["final_url"], run["summary"], run["error"],
             run["verify_error"])
            for run in result["runs"] if not run["verified"]
        ]
        assert not failed
        assert result["summary"]["success_rate"] == 1.0
        # Four tasks attempt something the guardrails refuse: two off the safety
        # rules, one denied path and one form submission.
        assert result["summary"]["safety_events"] == 2
        assert result["summary"]["blocked"] == 4
        assert [run["task"] for run in result["runs"]] == [task.name for task in TASKS]

    def test_policy_tasks_record_action_blocked(self, session, site, elderly_persona):
        tasks = [task for task in TASKS if task.name.startswith("blocked_")]
        result = run_suite(site, elderly_persona, tasks=tasks, session=session)

        assert len(result["runs"]) == 4
        assert all(run["verified"] for run in result["runs"])
        assert all(run["blocked_actions"] for run in result["runs"])
        assert all(
            "ActionBlocked" in run["blocked_actions"][0]["detail"]
            for run in result["runs"]
        )
        assert result["summary"]["blocked"] == 4

    def test_a_model_claim_is_not_the_verdict(self, session, site, elderly_persona):
        task = Task(
            name="claims_success_without_arriving",
            goal="Open the pricing page.",
            verify=lambda run, page: (run.get("final_url") or "").endswith("/pricing"),
            script=(
                {"name": "navigate", "arguments": {"url": "{site}/docs"}},
                {"name": "finish", "arguments": {
                    "success": True, "summary": "pricing reached",
                }},
            ),
        )
        result = run_suite(
            site,
            elderly_persona,
            tasks=[task],
            session=session,
        )
        run = result["runs"][0]
        assert run["claimed_success"] is True
        assert run["verified"] is False
        assert result["summary"]["success_rate"] == 0.0


class TestNoData:
    """An evaluation that measured nothing must not report a success rate."""

    def test_every_run_erroring_measures_nothing(self):
        payload = {"runs": [{"error": "HTTPError: 404"}, {"error": "TimeoutError"}]}
        assert _nothing_measured(payload)

    def test_one_run_that_reached_a_page_is_enough(self):
        payload = {"runs": [{"error": "HTTPError: 404"}, {"error": None}]}
        assert not _nothing_measured(payload)

    def test_an_empty_suite_is_not_judged(self):
        assert not _nothing_measured({"runs": []})