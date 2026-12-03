"""agent.py
--------
Drive a real browser by *ref* instead of by selector.

The unit of address is ``role:name#nth`` — a snapshot of Playwright's own
accessibility tree, re-resolved against the live page at action time. That is
what makes the agent survive a nav that re-renders after load: a CSS selector
or a DOM id would be dangling, a role+name pair is not.

Three layers, each usable on its own:

* ``snapshot(page)``  -> ``[{ref, role, name}]``, visible and enabled only.
* ``BrowserTools``    -> ``navigate`` / ``click`` / ``type`` / ``snapshot`` / ``measure``.
* ``run_task(...)``   -> a model picks tools until it calls ``finish``.

Week 1 is the loop. Week 2 grades every page the agent lands on, so
``run_task`` can report a score per landing alongside the transcript. Week 3
adds ``StuckWatcher``: a model that loops is stopped and named instead of
burning the rest of the budget. Week 5 adds the ``ActionPolicy`` guardrail from
``policy.py``: same-origin navigation, a read-only click policy, an optional
form-submission gate and denied paths, with a link's destination checked
before it is followed. A model that
goes quiet mid-task gets one corrective turn, and a malformed ref is answered
with the form to copy. Vision is still absent — the evaluation
harness decides whether it is needed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urljoin

from .advisor import call_llm_tools
from .policy import ActionPolicy
from .scorer import score

if TYPE_CHECKING:  # typing only: the extractor must never depend on the agent
    from .extractor import UIProperties

# Roles the agent can act on. Everything else in the aria tree (headings,
# paragraphs, text) is context, and context is what the token budget cannot
# afford to dump in full.
INTERACTIVE_ROLES = frozenset({
    "button", "checkbox", "combobox", "link", "listbox", "menuitem",
    "menuitemcheckbox", "menuitemradio", "option", "radio", "searchbox",
    "slider", "spinbutton", "switch", "tab", "textbox", "treeitem",
})

# aria_snapshot() is a YAML-ish tree nested by DOM structure, so an element can
# sit at any depth:
#   - region "Cookie notice":
#     - button "Accept"
#   - link "Docs":
#     - /url: /docs
#   - button "Unavailable" [disabled]
_ENTRY = re.compile(
    r'^\s*- (?P<role>[A-Za-z][\w-]*)'
    r'(?: "(?P<name>(?:\\.|[^"\\])*)")?'
    r'(?: \[(?P<flags>[^\]]*)\])?'
    r'(?::|$)'
)

# Reports quiet when the DOM has not mutated for `quiet` ms, and always
# resolves by `maxMs` so a ticking clock cannot hang the loop.
_SETTLE_JS = """
([quiet, maxMs]) => new Promise((resolve) => {
  const deadline = performance.now() + maxMs;
  let timer = null;
  let interval = null;
  const finish = () => {
    if (timer) clearTimeout(timer);
    if (interval) clearInterval(interval);
    observer.disconnect();
    resolve(true);
  };
  const reset = () => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(finish, quiet);
  };
  const observer = new MutationObserver(reset);
  observer.observe(document.documentElement, {
    childList: true, subtree: true, attributes: true, characterData: true,
  });
  interval = setInterval(() => { if (performance.now() > deadline) finish(); }, 150);
  reset();
})
"""


class RefNotFound(RuntimeError):
    """A snapshot ref no longer resolves — the page changed under the agent."""


class RefFormatError(ValueError):
    """A ref string was not in ``role:name#nth`` form.

    Distinct from ``RefNotFound`` because the page is fine: the model wrote a
    ref it never saw. The loop answers it with the form it should have used.
    """


@dataclass(frozen=True)
class Ref:
    role: str
    name: str
    nth: int = 0

    @property
    def key(self) -> str:
        return f"{self.role}:{self.name}#{self.nth}"

    def as_dict(self) -> dict:
        return {"ref": self.key, "role": self.role, "name": self.name}

    @classmethod
    def parse(cls, key: str) -> "Ref":
        role, _, rest = key.partition(":")
        name, _, nth = rest.rpartition("#")
        if not role or not name or not nth.isdigit():
            raise RefFormatError(f"Ref {key!r} is not in 'role:name#nth' form")
        return cls(role=role, name=name.replace('\\"', '"'), nth=int(nth))


def _parse_tree(tree: str) -> list[Ref]:
    """Turn an aria_snapshot() document into refs, in DOM order.

    Depth is ignored: elements nest inside their landmarks (a button lives
    under ``region``), so a column check would lose almost everything.
    Properties like ``/url`` and ``/placeholder`` fail the role pattern and
    fall out on their own.
    """
    seen: dict[tuple[str, str], int] = {}
    refs: list[Ref] = []
    for line in tree.splitlines():
        match = _ENTRY.match(line)
        if not match:
            continue
        role = match.group("role")
        raw_name, flags = match.group("name"), match.group("flags") or ""
        if role not in INTERACTIVE_ROLES or not raw_name:
            continue
        if "disabled" in flags.split():
            continue
        name = raw_name.replace('\\"', '"')
        nth = seen.get((role, name), 0)
        seen[(role, name)] = nth + 1
        refs.append(Ref(role=role, name=name, nth=nth))
    return refs


def locator_for(page, ref: Ref):
    """Resolve a ref against the live page, or raise RefNotFound."""
    group = (
        page.get_by_role(ref.role, name=ref.name, exact=True)
        if ref.name
        else page.get_by_role(ref.role)
    )
    if group.count() <= ref.nth:
        raise RefNotFound(
            f"{ref.key} does not resolve: the page has {group.count()} "
            f"{ref.role!r} element(s) named {ref.name!r}"
        )
    return group.nth(ref.nth)


def snapshot(page, limit: int = 60) -> list[dict]:
    """Visible, enabled, actionable elements as ``{ref, role, name}``.

    Elements below the fold are kept — Playwright scrolls them into view — but
    they are listed last, so the cap drops the least reachable ones instead of
    hiding them entirely.
    """
    viewport_height = (page.viewport_size or {}).get("height", 0)
    ranked: list[tuple[bool, Ref]] = []
    for ref in _parse_tree(page.locator("body").aria_snapshot()):
        try:
            box = locator_for(page, ref).bounding_box()
        except Exception:  # noqa: BLE001 - a ref that will not resolve is not actionable
            continue
        if box is None:  # display:none, zero-size, aria-hidden
            continue
        ranked.append((box["y"] >= viewport_height, ref))
    ranked.sort(key=lambda pair: pair[0])  # stable: keeps DOM order inside each group
    return [ref.as_dict() for _, ref in ranked[:limit]]


def count_refs(page, limit: int = 60) -> tuple[int, int]:
    """(interactive entries in the tree, refs a snapshot keeps) — the week-1 number.

    The gap is what filtering removes: disabled controls and anything past the
    cap. Playwright's aria tree has already dropped display:none up front, so
    those never reach this count.
    """
    tree = page.locator("body").aria_snapshot()
    candidates = sum(
        1
        for line in tree.splitlines()
        if (match := _ENTRY.match(line))
        and match.group("role") in INTERACTIVE_ROLES
        and match.group("name")
    )
    return candidates, len(snapshot(page, limit=limit))


# A button without a type submits its form; ``input`` submits only when its
# type says so. A control outside a form navigates or does nothing instead.
_SUBMIT_JS = """el => {
  const tag = el.tagName.toLowerCase();
  const type = (el.getAttribute('type') || '').toLowerCase();
  if (tag === 'button') return (type || 'submit') === 'submit' && !!el.form;
  if (tag === 'input') return type === 'submit' || type === 'image';
  return false;
}"""


def _submits(element) -> bool:
    """True when clicking this control would submit the form it belongs to."""
    try:
        return bool(element.evaluate(_SUBMIT_JS))
    except Exception:  # noqa: BLE001 - a detached element fails the click anyway
        return False


class BrowserTools:
    """What the agent may do, and nothing else."""

    def __init__(self, session, *, settle_ms: int = 300, nav_settle_ms: int = 700,
                 action_timeout: int = 5000, policy: ActionPolicy | None = None):
        self.session = session
        # An unsealed policy pins the first navigate() to that origin.
        self.policy = policy or ActionPolicy()
        self.settle_ms = settle_ms
        # A page that fills its nav from a timer after load is quiet at 300ms and
        # noisy at 500ms. The quieter window is only paid once per navigation.
        self.nav_settle_ms = nav_settle_ms
        self.action_timeout = action_timeout
        self.page = session.page(timeout=action_timeout)

    @property
    def url(self) -> str:
        return self.page.url

    def _require_page(self) -> None:
        """Refuse to read or act on a page outside the allowlist."""
        self.policy.require_url(self.page.url)

    def navigate(self, url: str) -> str:
        # Resolve relative URLs against the current page, then pin the first
        # origin and refuse anything outside the allowlist.
        target = urljoin(self.page.url, url)
        self.policy = self.policy.seal(target)
        self.policy.require_url(target)
        # domcontentloaded + a longer quiet window, never networkidle: a polling
        # page would otherwise never finish navigating.
        self.page.goto(target, wait_until="domcontentloaded")
        # A same-origin request can still redirect off-origin; refuse the
        # landing rather than letting a measurement silently run elsewhere.
        self.policy.require_url(self.page.url)
        self._settle(quiet_ms=self.nav_settle_ms)
        return self.page.url

    def click(self, ref: str) -> str:
        self._require_page()
        parsed = Ref.parse(ref)
        element = self._resolve(ref)
        self.policy.require_click(parsed.name, submits=_submits(element))
        # A link's destination is knowable before the click. Checking it here
        # refuses a denied path while the page is still where the agent thinks
        # it is, instead of after the navigation has already happened.
        href = element.get_attribute("href")
        if href:
            self.policy.require_url(urljoin(self.page.url, href))
        element.click(timeout=self.action_timeout)
        self._settle()
        # A link that looked harmless can still land on another origin.
        self.policy.require_url(self.page.url)
        return self.page.url

    def type(self, ref: str, text: str) -> str:
        self._require_page()
        self._resolve(ref).fill(text, timeout=self.action_timeout)
        return self.page.url

    def _resolve(self, ref: str):
        """Resolve a ref, giving the page one chance to finish re-rendering.

        A ref describes the page as it was when the model read the snapshot. If
        the page has re-rendered since — a nav that fills itself in after load,
        a list that swaps its rows — the name can be back a moment later. One
        quiet window and one re-resolve turns that into a retry instead of a
        failure; a ref that is really gone still raises ``RefNotFound``.
        """
        parsed = Ref.parse(ref)
        try:
            return locator_for(self.page, parsed)
        except RefNotFound:
            self._settle()
            return locator_for(self.page, parsed)

    def snapshot(self, limit: int = 60) -> list[dict]:
        self._require_page()
        return snapshot(self.page, limit=limit)

    def measure(self) -> UIProperties:
        """Score the page the agent is standing on, without navigating away.

        The session's live-page path is used rather than a fresh render, so the
        cookies, redirects and form state the journey has earned are all still
        in force when the measurement is taken.
        """
        self._require_page()
        return self.session.measure_current_page()

    def _settle(self, quiet_ms: int | None = None, max_ms: int = 3000) -> None:
        self.page.evaluate(_SETTLE_JS, [quiet_ms or self.settle_ms, max_ms])


def render_refs(refs: list[dict]) -> str:
    return "\n".join(ref["ref"] for ref in refs) or "(no interactive elements)"


# Actions that land somewhere. A click counts even when the URL does not
# change: client-side validation and modals are the states a report needs.
SCORED_ACTIONS = frozenset({"navigate", "click"})


class PageScores:
    """A grade for every page the agent has landed on.

    ``step`` 0 is the entry page, measured before the first tool call. A
    measurement that fails is recorded as an ``error`` on that entry instead of
    ending the run: a gap in the report beats no report.
    """

    def __init__(self, tools: BrowserTools, persona: dict,
                 screenshot_dir: str | Path | None = None):
        self.tools = tools
        self.persona = persona
        self.entries: list[dict] = []
        # Opt-in: a run without a directory pays for no screenshots at all.
        self.screenshot_dir = Path(screenshot_dir) if screenshot_dir else None

    def record(self, step: int, action: str) -> dict:
        entry: dict = {"step": step, "action": action, "url": self.tools.url}
        try:
            props = self.tools.measure()
        except Exception as exc:  # noqa: BLE001 - see class docstring
            entry["error"] = f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}"
        else:
            result = score(props, self.persona)
            entry.update({
                "url": props.url,  # the landing page, not the one requested
                "score": result["overall_score"],
                "grade": result["grade"],
                "breakdown": result["breakdown"],
                "dealbreakers": result["dealbreakers_triggered"],
            })
        if self.screenshot_dir is not None:
            self._capture(step, entry)
        self.entries.append(entry)
        return entry

    def _capture(self, step: int, entry: dict) -> None:
        """Save the landing as ``step-NN.png``, next to a failure note.

        A screenshot is documentation, not a measurement: a page that renders
        but cannot be captured keeps its score and records why the image is
        missing instead of ending the run.
        """
        path = self.screenshot_dir / f"step-{step:02d}.png"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.tools.page.screenshot(
                path=str(path), full_page=True, animations="disabled"
            )
        except Exception as exc:  # noqa: BLE001 - see the method docstring
            entry["screenshot_error"] = (
                f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}"
            )
        else:
            entry["screenshot"] = str(path)


def _page_key(url: str, refs: list[dict]) -> str:
    """What the agent can see: the URL plus every ref on it, in order."""
    return url + "\n" + "\n".join(ref["ref"] for ref in refs)


class StuckWatcher:
    """Notices a model that is looping, so the budget is not spent on it.

    Two shapes of stuck: the same action issued ``repeat_limit`` times in a row,
    and ``still_limit`` clicks or navigations in a row that leave the page
    exactly as it was. Typing is exempt from the second: filling a field changes
    no ref and is still progress. A single repeat is never stuck — clicking
    Accept twice, or retrying after an alert, is normal.
    """

    def __init__(self, page_key: str, *, repeat_limit: int = 3, still_limit: int = 3):
        self.repeat_limit = repeat_limit
        self.still_limit = still_limit
        self._signature: tuple[str, str] | None = None
        self._repeats = 0
        self._key = page_key
        self._still = 0

    def observe(self, step: int, name: str, args: dict, page_key: str) -> dict | None:
        """Record one step; return the reason it is stuck, or None."""
        signature = (name, json.dumps(args, sort_keys=True))
        self._repeats = self._repeats + 1 if signature == self._signature else 1
        self._signature = signature

        if name in SCORED_ACTIONS:
            self._still = self._still + 1 if page_key == self._key else 0
        else:
            self._still = 0
        self._key = page_key

        if self._repeats >= self.repeat_limit:
            return {"reason": "repeated-action", "step": step, "action": name,
                    "detail": f"{name} {json.dumps(args, sort_keys=True)} "
                              f"issued {self._repeats} times in a row"}
        if self._still >= self.still_limit:
            return {"reason": "no-progress", "step": step, "action": name,
                    "detail": f"{self._still} {name} actions in a row left "
                              f"the page unchanged"}
        return None


SYSTEM_PROMPT = """You operate a real browser to complete a task one action at a time.

Refs look like role:name#nth and only exist if a snapshot listed them; never invent one.
Call exactly one tool per turn. After each action you get the resulting URL and a fresh ref
list. When the task is done, or is impossible with the elements available, call finish.
Do not repeat an action that produced no change."""

# Sent once when a model answers with no tool call at all. The live baseline
# showed this after a successful click: the page check said done, the model
# said nothing, and the run was recorded as unclaimed.
QUIET_NUDGE = (
    "You returned no tool call. Call exactly one tool now. If the task is "
    "already complete, call finish with success true and a summary; if it "
    "cannot be done, call finish with success false and say what blocked it."
)

TOOL_SPECS = [
    {"type": "function", "function": {
        "name": "snapshot",
        "description": "List the interactive elements on the current page as refs.",
        "parameters": {"type": "object", "properties": {
            "limit": {"type": "integer", "description": "Max refs to return."}}},
    }},
    {"type": "function", "function": {
        "name": "click",
        "description": "Click the element a ref points at, then wait for the page to settle.",
        "parameters": {"type": "object", "properties": {
            "ref": {"type": "string"}}, "required": ["ref"]},
    }},
    {"type": "function", "function": {
        "name": "type",
        "description": "Replace the text of a text field.",
        "parameters": {"type": "object", "properties": {
            "ref": {"type": "string"}, "text": {"type": "string"}},
            "required": ["ref", "text"]},
    }},
    {"type": "function", "function": {
        "name": "navigate",
        "description": "Load a URL in the same tab.",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"}}, "required": ["url"]},
    }},
    {"type": "function", "function": {
        "name": "finish",
        "description": "Stop. Call this when the task is complete or cannot be done.",
        "parameters": {"type": "object", "properties": {
            "success": {"type": "boolean"},
            "summary": {"type": "string"}}, "required": ["success"]},
    }},
]


def run_task(
    task: str,
    url: str,
    tools: BrowserTools,
    *,
    llm=call_llm_tools,
    max_steps: int = 12,
    limit: int = 60,
    on_step=None,
    persona: dict | None = None,
    screenshot_dir: str | Path | None = None,
) -> dict:
    """Let a model drive ``tools`` until it calls finish, or the budget runs out.

    ``llm(messages, tool_specs)`` returns ``{content, tool_calls}``, so the loop
    is testable with a scripted fake and no network.

    With ``persona``, the entry page and every navigation or click after it are
    measured in place and graded, and the result carries one ``page_scores``
    entry per landing. Without a persona nothing is measured at all.

    With ``screenshot_dir``, each landing is also saved as a full-page PNG
    (``step-00.png`` for the entry page), and its path is recorded on the
    landing. A capture that fails is noted instead of ending the run.

    A model that keeps issuing the same action, or keeps clicking without the
    page changing, is stopped early and named in ``stuck``; the last step then
    carries a ``stuck`` key of its own.
    """
    tools.navigate(url)
    board = (PageScores(tools, persona, screenshot_dir=screenshot_dir)
             if persona else None)
    if board is not None:
        board.record(0, "navigate")  # the entry page is a landing too

    opening_refs = tools.snapshot(limit)
    watcher = StuckWatcher(_page_key(tools.url, opening_refs))
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": (
            f"Task: {task}\n\nPage: {tools.url}\n\n"
            f"Interactive elements:\n{render_refs(opening_refs)}"
        )},
    ]
    steps: list[dict] = []
    success, summary, stuck = False, "", None
    nudged = False

    for step_no in range(1, max_steps + 1):
        reply = llm(messages, TOOL_SPECS)
        calls = reply.get("tool_calls") or []

        # A turn with no tool call must not carry an empty ``tool_calls``
        # array, and a turn with neither text nor a call is rejected by strict
        # providers, so the message is built only from what actually arrived.
        assistant = {"role": "assistant", "content": reply.get("content") or None}
        if calls:
            assistant["tool_calls"] = [
                {"id": call["id"], "type": "function", "function": {
                    "name": call["name"],
                    "arguments": json.dumps(call.get("arguments") or {}),
                }}
                for call in calls
            ]
        elif assistant["content"] is None:
            assistant["content"] = "(no reply)"
        messages.append(assistant)

        if not calls:
            # One silence usually means the model thinks it is done but did not
            # say so; a second means it has given up. The nudge costs a step,
            # so at the last step there is nothing left to spend it on.
            if nudged or step_no == max_steps:
                steps.append({"step": step_no, "action": "none",
                              "result": "model stopped calling tools"})
                break
            nudged = True
            steps.append({"step": step_no, "action": "none",
                          "result": "model called no tool; asked for one"})
            messages.append({"role": "user", "content": QUIET_NUDGE})
            continue

        call = calls[0]  # one action per step keeps the transcript readable
        name, args = call["name"], call.get("arguments") or {}
        observation = _execute(tools, name, args, limit)
        steps.append({"step": step_no, "action": name,
                      "arguments": args, "result": observation.splitlines()[0]})
        if on_step is not None:
            on_step(steps[-1])
        if board is not None and name in SCORED_ACTIONS:
            board.record(step_no, name)

        messages.append({"role": "tool", "tool_call_id": call["id"], "content": observation})
        for extra in calls[1:]:  # answer every call or the next request is malformed
            messages.append({"role": "tool", "tool_call_id": extra["id"],
                             "content": "skipped: one action per step"})

        if name == "finish":
            success = bool(args.get("success"))
            summary = str(args.get("summary") or "")
            break

        try:
            page_key = _page_key(tools.url, tools.snapshot(limit))
        except Exception:  # noqa: BLE001 - the next tool call reports the block
            page_key = tools.url
        stuck = watcher.observe(step_no, name, args, page_key)
        if stuck is not None:
            steps[-1]["stuck"] = stuck["reason"]
            break

    return {"success": success, "summary": summary,
            "final_url": tools.url, "steps": steps, "stuck": stuck,
            "page_scores": board.entries if board is not None else []}


def _execute(tools: BrowserTools, name: str, args: dict, limit: int) -> str:
    """Run one tool call and describe what happened, including failures."""
    try:
        if name == "snapshot":
            return render_refs(tools.snapshot(int(args.get("limit") or limit)))
        if name == "finish":
            return "finished"
        if name == "click":
            landed = tools.click(args["ref"])
            return f"clicked {args['ref']} -> {landed}\n\n{render_refs(tools.snapshot(limit))}"
        if name == "type":
            landed = tools.type(args["ref"], str(args.get("text") or ""))
            return f"typed into {args['ref']} -> {landed}\n\n{render_refs(tools.snapshot(limit))}"
        if name == "navigate":
            landed = tools.navigate(args["url"])
            return f"navigated -> {landed}\n\n{render_refs(tools.snapshot(limit))}"
        return f"unknown tool {name!r}; use one of the listed tools"
    except RefFormatError as exc:
        # Naming the rule was not enough: one live run sent 'Email#0' three
        # times until the stuck watcher fired. Show a ref in the right shape.
        return (f"error: {type(exc).__name__}: {exc}"
                f"\nUse a ref exactly as a snapshot listed it, e.g. 'textbox:Email#0'.")
    except Exception as exc:  # noqa: BLE001 - the model needs the error, not a traceback
        return f"error: {type(exc).__name__}: {str(exc).splitlines()[0][:200]}"
