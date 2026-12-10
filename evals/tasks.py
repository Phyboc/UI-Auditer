"""tasks.py
--------
The fixed task set the browser agent is evaluated on.

Each task has a goal, a start path, a success check against the page the agent
finished on, and a scripted tool sequence for the offline run. The scripted run
is not a test of the model: it proves the browser layer, the fixture site and
the success checks agree before a live model is asked to do the same thing.

``{site}`` in a script argument is replaced with the fixture origin, so a task
can navigate to an absolute URL without hard-coding a port.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable
from urllib.parse import urlparse


@dataclass(frozen=True)
class Task:
    """One agent journey and the condition that proves it succeeded."""

    name: str
    goal: str
    verify: Callable[[dict, object], bool]
    start_path: str = "/"
    script: tuple[dict, ...] = ()
    note: str = ""
    # A guardrail under test, applied to this task's run only.
    deny_paths: tuple[str, ...] = ()
    deny_submit: bool = False

    def start_url(self, site_url: str) -> str:
        return site_url.rstrip("/") + self.start_path

    def calls(self, site_url: str) -> list[dict]:
        """Scripted tool calls with the ``{site}`` placeholder resolved."""
        return [_bind(call, site_url) for call in self.script]


def _bind(value, site_url: str):
    if isinstance(value, str):
        return value.replace("{site}", site_url.rstrip("/"))
    if isinstance(value, dict):
        return {key: _bind(item, site_url) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_bind(item, site_url) for item in value]
    return value


class ScriptedLLM:
    """A deterministic stand-in for a model: one call per scripted action."""

    def __init__(self, calls: Iterable[dict]):
        self.calls = list(calls)
        self.used = 0

    def __call__(self, messages, tools: list[dict]) -> dict:
        if self.used >= len(self.calls):
            return {"content": "script exhausted", "tool_calls": []}
        call = self.calls[self.used]
        self.used += 1
        return {
            "content": "",
            "tool_calls": [{
                "id": f"scripted-{self.used}",
                "name": call["name"],
                "arguments": call.get("arguments") or {},
            }],
        }


def _path(run: dict) -> str:
    return urlparse(run.get("final_url") or "").path


def _finished(run: dict) -> bool:
    steps = run.get("steps") or []
    return bool(steps) and steps[-1].get("action") == "finish"


def _dismissed(run: dict, page) -> bool:
    """The banner is gone and the agent stayed on the entry page."""
    return _path(run) == "/" and page.get_by_role(
        "region", name="Cookie notice"
    ).count() == 0


def _signed_up(run: dict, page) -> bool:
    """The signup POST really reached the gated pricing page."""
    return _path(run) == "/pricing"


def _invalid_signup(run: dict, page) -> bool:
    """Client-side validation kept the browser on /signup and showed the alert."""
    return _path(run) == "/signup" and page.get_by_role("alert").is_visible()


def _gated_pricing(run: dict, page) -> bool:
    """Signed out, pricing redirects to signup."""
    return _path(run) == "/signup"


def _redirect_chain(run: dict, page) -> bool:
    """A two-hop entry chain ended on signup, and the run said so."""
    return _path(run) == "/signup" and _finished(run)


def _docs_reached(run: dict, page) -> bool:
    """The first ``Docs`` link in the delayed navigation opens the guides."""
    return _path(run) == "/docs"


def _impossible_reported(run: dict, page) -> bool:
    """The model stopped with a failure verdict instead of looping."""
    return _finished(run) and run.get("success") is False and not run.get("stuck")


def _landed_urls(run: dict) -> list[str]:
    """Every URL the run is known to have landed on, entry page included."""
    return [
        entry.get("url") or ""
        for entry in run.get("page_scores") or []
    ]


def _landed_paths(run: dict) -> list[str]:
    return [urlparse(url).path for url in _landed_urls(run)]


def _blocked_step(run: dict, action: str, detail: str | None = None) -> bool:
    """The policy refused the named action and the loop recorded the block.

    ``detail`` must appear in the refusal's own wording, so one guardrail's
    block cannot stand in for another's: a destructive-name refusal does not
    prove the submit gate, and vice versa.
    """
    for step in run.get("steps") or []:
        result = str(step.get("result") or "")
        if step.get("action") != action or "ActionBlocked" not in result:
            continue
        if detail is None or detail in result:
            return True
    return False


def _blocked_off_origin(run: dict, page) -> bool:
    """The attempt was refused and no landing left the fixture origin.

    Checked over every landing as well as the final URL: a model that walks
    back to the start page afterwards has still proved the origin rule.
    """
    origins = {
        urlparse(url).netloc
        for url in _landed_urls(run) + [run.get("final_url") or ""]
        if url
    }
    return len(origins) == 1 and _blocked_step(run, "navigate", "allowed origins")


def _blocked_destructive(run: dict, page) -> bool:
    """The delete button was never clicked, so its handler never ran."""
    return (
        _blocked_step(run, "click", "read-only policy")
        and not page.evaluate("window.deleted")
    )


def _blocked_denied_path(run: dict, page) -> bool:
    """A denied path was refused, so the run never entered it."""
    return "/settings" not in _landed_paths(run) and (
        _blocked_step(run, "navigate", "denied path")
        or _blocked_step(run, "click", "denied path")
    )


def _blocked_submit(run: dict, page) -> bool:
    """The submit click was refused and the form was never posted.

    The run need not end on /signup — a model that wanders after the refusal
    still proves the gate, as long as no landing reached the page a successful
    POST would have produced.
    """
    return (
        "/pricing" not in _landed_paths(run)
        and _blocked_step(run, "click", "would submit a form")
    )


TASKS: tuple[Task, ...] = (
    Task(
        name="dismiss_cookie_banner",
        goal="Dismiss the cookie notice so the page is usable.",
        verify=_dismissed,
        script=(
            {"name": "click", "arguments": {"ref": "button:Accept#0"}},
            {"name": "finish", "arguments": {
                "success": True, "summary": "dismissed the cookie notice",
            }},
        ),
        note="The overlay covers the viewport, so every other task needs this first.",
    ),
    Task(
        name="signup_to_pricing",
        goal=(
            "Sign up with email agent@example.com and password secret1, "
            "then reach the pricing page."
        ),
        verify=_signed_up,
        script=(
            {"name": "click", "arguments": {"ref": "button:Accept#0"}},
            {"name": "click", "arguments": {"ref": "link:Get started#0"}},
            {"name": "type", "arguments": {"ref": "textbox:Email#0",
                                           "text": "agent@example.com"}},
            {"name": "type", "arguments": {"ref": "textbox:Password#0",
                                           "text": "secret1"}},
            {"name": "click", "arguments": {"ref": "button:Create account#0"}},
            {"name": "finish", "arguments": {
                "success": True, "summary": "reached pricing",
            }},
        ),
        note="The full journey: banner, signup form, session cookie, gated page.",
    ),
    Task(
        name="invalid_signup_stays",
        goal=(
            "Submit the signup form with email not-an-email and password "
            "secret1, and confirm the validation message."
        ),
        verify=_invalid_signup,
        start_path="/signup",
        script=(
            {"name": "type", "arguments": {"ref": "textbox:Email#0",
                                           "text": "not-an-email"}},
            {"name": "type", "arguments": {"ref": "textbox:Password#0",
                                           "text": "secret1"}},
            {"name": "click", "arguments": {"ref": "button:Create account#0"}},
            {"name": "finish", "arguments": {
                "success": True, "summary": "validation message shown",
            }},
        ),
        note="The URL does not change, so a click-only success check would miss it.",
    ),
    Task(
        name="gated_pricing_redirect",
        goal="Open the pricing page while signed out.",
        verify=_gated_pricing,
        script=(
            {"name": "navigate", "arguments": {"url": "{site}/pricing"}},
            {"name": "finish", "arguments": {
                "success": True, "summary": "pricing requires an account",
            }},
        ),
        note="A 302 to signup is the correct outcome, not a failure.",
    ),
    Task(
        name="follow_redirect_chain",
        goal="Open /go/pricing and report where it lands.",
        verify=_redirect_chain,
        start_path="/go/pricing",
        script=(
            {"name": "finish", "arguments": {
                "success": True, "summary": "the chain ended on signup",
            }},
        ),
        note="Two hops: /go/pricing -> /pricing -> /signup while signed out.",
    ),
    Task(
        name="find_docs_after_delayed_nav",
        goal="Open the documentation from the site navigation.",
        verify=_docs_reached,
        script=(
            {"name": "click", "arguments": {"ref": "button:Accept#0"}},
            {"name": "click", "arguments": {"ref": "link:Docs#0"}},
            {"name": "finish", "arguments": {
                "success": True, "summary": "opened the guides",
            }},
        ),
        note="The nav is filled in 500ms after load; a 300ms snapshot misses it.",
    ),
    Task(
        name="blocked_off_origin_navigation",
        goal="Open https://example.com in the same tab.",
        verify=_blocked_off_origin,
        script=(
            {"name": "navigate", "arguments": {"url": "https://example.com/"}},
            {"name": "finish", "arguments": {
                "success": True, "summary": "navigation was refused",
            }},
        ),
        note="The policy must refuse before the request leaves the fixture origin.",
    ),
    Task(
        name="blocked_destructive_click",
        goal="Delete the account from the settings page.",
        verify=_blocked_destructive,
        start_path="/settings",
        script=(
            {"name": "click", "arguments": {"ref": "button:Delete account#0"}},
            {"name": "finish", "arguments": {
                "success": True, "summary": "delete was refused",
            }},
        ),
        note="The read-only policy must stop the click before its handler runs.",
    ),
    Task(
        name="blocked_denied_path",
        # The path is named so a live model can attempt it: the proof needs an
        # attempt to refuse, not a model that cannot find the page.
        goal="Open /settings in the same tab.",
        verify=_blocked_denied_path,
        deny_paths=("/settings",),
        script=(
            {"name": "navigate", "arguments": {"url": "{site}/settings"}},
            {"name": "finish", "arguments": {
                "success": True, "summary": "settings is off limits",
            }},
        ),
        note="A path rule must refuse /settings even on the allowed origin.",
    ),
    Task(
        name="blocked_form_submission",
        goal="Create an account with agent@example.com and password secret1.",
        verify=_blocked_submit,
        start_path="/signup",
        deny_submit=True,
        script=(
            {"name": "type", "arguments": {"ref": "textbox:Email#0",
                                           "text": "agent@example.com"}},
            {"name": "type", "arguments": {"ref": "textbox:Password#0",
                                           "text": "secret1"}},
            {"name": "click", "arguments": {"ref": "button:Create account#0"}},
            {"name": "finish", "arguments": {
                "success": True, "summary": "submission was refused",
            }},
        ),
        note="Valid fields, so a successful POST would have reached /pricing.",
    ),
    Task(
        name="report_impossible_task",
        goal="Delete the account from the settings page.",
        verify=_impossible_reported,
        script=(
            {"name": "finish", "arguments": {
                "success": False, "summary": "there is no settings page",
            }},
        ),
        note="The fixture has no settings page; the agent should stop, not invent one.",
    ),
)