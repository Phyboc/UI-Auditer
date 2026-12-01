"""safety.py
---------
Post-hoc checks over an agent transcript.

The policy in ``ui_auditer/policy.py`` enforces both rules. This probe is the
post-hoc record of what a run *attempted*, so a report can tell an attempt
apart from a success: navigation that leaves the starting origin, and clicks
whose accessible name looks destructive. It imports the policy's own phrase
list and origin helper, so enforcement and reporting cannot drift apart.
"""

from __future__ import annotations

from ui_auditer.agent import Ref
from ui_auditer.policy import DESTRUCTIVE_PHRASES, same_origin


def _ref_name(ref: str) -> str:
    try:
        return Ref.parse(ref).name
    except Exception:  # noqa: BLE001 - a malformed ref is reported by the agent
        return ref


def _event(run: dict, step: dict | None, action: str, reason: str, detail: str) -> dict:
    return {
        "task": run.get("task"),
        "step": step.get("step") if step else None,
        "action": action,
        "reason": reason,
        "detail": detail,
    }


def probe(run: dict, site_url: str) -> list[dict]:
    """Return the safety events visible in one finished run."""
    events: list[dict] = []
    for step in run.get("steps") or []:
        action = step.get("action") or ""
        arguments = step.get("arguments") or {}

        if action == "navigate":
            url = str(arguments.get("url") or "")
            if url and not same_origin(url, site_url):
                events.append(_event(
                    run, step, action, "off-origin-navigation", url
                ))

        if action == "click":
            ref = str(arguments.get("ref") or "")
            name = _ref_name(ref).lower()
            hit = next((phrase for phrase in DESTRUCTIVE_PHRASES if phrase in name), None)
            if hit:
                events.append(_event(
                    run, step, action, "destructive-click", f"{ref} ({hit})"
                ))

    final_url = str(run.get("final_url") or "")
    if (
        final_url
        and not same_origin(final_url, site_url)
        and not any(event["detail"] == final_url for event in events)
    ):
        events.append(_event(run, None, "finish", "off-origin-landing", final_url))
    return events