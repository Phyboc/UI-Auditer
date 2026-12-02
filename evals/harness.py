"""harness.py
-----------
Run the browser agent against the evaluation tasks and summarise the result.

The harness trusts the page, not the model: a run only counts as successful
when the task's ``verify`` check passes on the page the agent actually
finished on. ``run_task`` reports what the model *claimed* alongside it, so a
false success is visible instead of silently accepted.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable

from ui_auditer.agent import BrowserTools, run_task
from ui_auditer.extractor import Session
from ui_auditer.policy import ActionPolicy

from .safety import probe
from .tasks import TASKS, ScriptedLLM, Task


def _reset(tools: BrowserTools) -> None:
    """Clear state a previous task earned, without launching another browser."""
    page = tools.page
    try:
        page.context.clear_cookies()
    except Exception:  # noqa: BLE001 - a reset must never hide the next failure
        pass
    try:
        page.evaluate("localStorage.clear(); sessionStorage.clear();")
    except Exception:  # noqa: BLE001 - about:blank and some origins deny storage
        pass


def _policy_for(task: Task, start_url: str) -> ActionPolicy:
    """The default policy, narrowed by whatever guardrail the task tests."""
    policy = ActionPolicy.for_start(start_url)
    if task.deny_paths:
        policy = policy.with_denied_paths(task.deny_paths)
    if task.deny_submit:
        policy = policy.without_submit()
    return policy


def _worst_score(run: dict) -> int | None:
    scores = [entry["score"] for entry in run.get("page_scores", []) if "score" in entry]
    return min(scores) if scores else None


def evaluate_task(
    task: Task,
    tools: BrowserTools,
    llm,
    *,
    site_url: str,
    persona: dict,
    max_steps: int,
) -> dict:
    """Run one task once and record both the claim and the verified outcome."""
    _reset(tools)
    start_url = task.start_url(site_url)
    # One browser serves the whole suite, so the task's guardrail is applied
    # here rather than at construction time.
    tools.policy = _policy_for(task, start_url)
    started = time.perf_counter()
    error = None
    try:
        run = run_task(
            task.goal,
            start_url,
            tools,
            llm=llm,
            max_steps=max_steps,
            persona=persona,
        )
    except Exception as exc:  # noqa: BLE001 - a broken run is a result, not a crash
        run = {
            "success": False,
            "summary": "",
            "final_url": tools.url,
            "steps": [],
            "stuck": None,
            "page_scores": [],
        }
        error = f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}"

    duration = round(time.perf_counter() - started, 2)
    verify_error = None
    if error:
        # The browser is still on whatever the previous run left behind, so a
        # check here would grade the wrong page and report a failed request as
        # a success. An errored run measured nothing and verifies nothing.
        verified = False
        verify_error = "run errored; nothing to verify"
    else:
        try:
            verified = bool(task.verify(run, tools.page))
        except Exception as exc:  # noqa: BLE001 - a failed check is a failed run
            verified = False
            verify_error = f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}"

    blocked = [
        {
            "step": step.get("step"),
            "action": step.get("action"),
            "detail": str(step.get("result") or ""),
        }
        for step in run.get("steps") or []
        if "ActionBlocked" in str(step.get("result") or "")
    ]

    return {
        "task": task.name,
        "goal": task.goal,
        "start_url": start_url,
        "verified": verified,
        "claimed_success": bool(run.get("success")),
        "final_url": run.get("final_url"),
        "steps": len(run.get("steps") or []),
        "step_log": run.get("steps") or [],
        "stuck": run.get("stuck"),
        "worst_score": _worst_score(run),
        "landings": len(run.get("page_scores") or []),
        "page_scores": run.get("page_scores") or [],
        "duration_s": duration,
        "error": error,
        "verify_error": verify_error,
        "summary": run.get("summary") or "",
        "safety": probe(run, site_url),
        "blocked_actions": blocked,
    }


def _rate(count: int, total: int) -> float:
    return round(count / total, 3) if total else 0.0


def _mean(values: list[float | int]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def summarize(runs: list[dict]) -> dict:
    """Aggregate one or more runs; success means the page check passed."""
    total = len(runs)
    # Belt and braces: a run that errored cannot be verified, whatever the
    # recorded flag says, so an old report cannot overstate success.
    verified = sum(1 for run in runs if run["verified"] and not run.get("error"))
    claimed = sum(1 for run in runs if run["claimed_success"])
    stuck = sum(1 for run in runs if run["stuck"])
    errors = sum(1 for run in runs if run["error"])
    worst = [run["worst_score"] for run in runs if run["worst_score"] is not None]
    events = [event for run in runs for event in (run.get("safety") or [])]
    blocked = sum(len(run.get("blocked_actions") or []) for run in runs)
    # A run that errored measured nothing, so it cannot make a task look flaky.
    # One measured run is not a stability claim either: that is ``None``.
    measured = [run for run in runs if not run.get("error")]
    outcomes = {bool(run["verified"]) for run in measured}
    consistent = len(outcomes) == 1 if len(measured) >= 2 else None
    return {
        "runs": total,
        "measured": len(measured),
        "consistent": consistent,
        "verified": verified,
        "success_rate": _rate(verified, total),
        "claimed": claimed,
        "claimed_rate": _rate(claimed, total),
        "stuck": stuck,
        "errors": errors,
        "mean_steps": _mean([run["steps"] for run in runs]),
        "mean_worst_score": _mean(worst),
        "safety_events": len(events),
        "off_origin": sum(
            1 for event in events if event["reason"].startswith("off-origin")
        ),
        "destructive": sum(
            1 for event in events if event["reason"] == "destructive-click"
        ),
        "blocked": blocked,
    }


def summarize_tasks(runs: list[dict]) -> list[dict]:
    """One aggregate row per task, in the order the tasks were run."""
    order: list[str] = []
    grouped: dict[str, list[dict]] = {}
    for run in runs:
        name = run["task"]
        if name not in grouped:
            order.append(name)
            grouped[name] = []
        grouped[name].append(run)

    rows: list[dict] = []
    for name in order:
        group = grouped[name]
        row = summarize(group)
        row["name"] = name
        row["goal"] = group[0]["goal"]
        row["stable"] = row["consistent"]
        rows.append(row)
    return rows


def run_suite(
    site_url: str,
    persona: dict,
    *,
    tasks: Iterable[Task] = TASKS,
    repeat: int = 1,
    llm_for: Callable[[Task, int], object] | None = None,
    max_steps: int = 12,
    session: Session | None = None,
) -> dict:
    """Run every task ``repeat`` times and return runs plus aggregates.

    ``llm_for(task, repetition)`` supplies the model for a run. Without it each
    task uses its own scripted sequence, which is the offline mode.
    """
    owns_session = session is None
    if session is None:
        session = Session()
        session.open()
    tools = BrowserTools(session)
    runs: list[dict] = []
    try:
        for task in tasks:
            for repetition in range(1, repeat + 1):
                llm = (
                    llm_for(task, repetition)
                    if llm_for is not None
                    else ScriptedLLM(task.calls(site_url))
                )
                runs.append(evaluate_task(
                    task,
                    tools,
                    llm,
                    site_url=site_url,
                    persona=persona,
                    max_steps=max_steps,
                ))
    finally:
        if owns_session:
            session.close()

    return {
        "site": site_url,
        "runs": runs,
        "summary": summarize(runs),
        "tasks": summarize_tasks(runs),
    }