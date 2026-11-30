"""Tests for evals — task checks, aggregation and the scripted suite.

The unit tests need no browser. The suite test drives the real fixture site and
skips when Playwright/Chromium is missing, as the other browser tests do.
"""

import threading

import pytest

from evals.harness import run_suite, summarize
from evals.tasks import TASKS, Task, _dismissed, _impossible_reported, _invalid_signup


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

    def test_means_ignore_missing_scores(self):
        runs = [
            self._run(worst_score=60),
            self._run(worst_score=None, steps=1),
        ]
        summary = summarize(runs)
        assert summary["mean_worst_score"] == 60
        assert summary["mean_steps"] == 2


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
        assert [run["task"] for run in result["runs"]] == [task.name for task in TASKS]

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