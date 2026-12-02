"""run.py
-------
Run the browser-agent evaluation suite.

Offline, against the fixture site, with deterministic scripted actions:

    python -m evals.run --fake

The fixture server is started on an ephemeral port unless ``--url`` points at
an already-running copy. The scripted mode needs no API key and no model.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

# Fix UnicodeEncodeError on Windows legacy terminals (cp1252), as the CLI does.
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

from rich import box  # noqa: E402
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from ui_auditer.advisor import call_llm_tools, resolve_model
from ui_auditer.scorer import find_persona, load_all_personas

from .harness import run_suite
from .tasks import TASKS, ScriptedLLM

console = Console()


@contextmanager
def _fixture_site():
    """Start the real fixture origin (cookies, redirects, form posts)."""
    from tests.fixtures.site.server import make_server

    server = make_server()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.base_url
    finally:
        server.shutdown()
        server.server_close()


def _selected_tasks(names: list[str] | None):
    if not names:
        return list(TASKS)
    by_name = {task.name: task for task in TASKS}
    missing = [name for name in names if name not in by_name]
    if missing:
        raise ValueError(f"unknown task(s): {', '.join(missing)}")
    return [by_name[name] for name in names]


def _number(value: float | int | None, fmt: str = "{:.1f}") -> str:
    return "—" if value is None else fmt.format(value)


def _first_error(payload: dict) -> str | None:
    """The first run error, so a broken harness names its cause once."""
    for run in payload.get("runs") or []:
        if run.get("error"):
            return run["error"]
    return None


def _nothing_measured(payload: dict) -> bool:
    """True when every run errored, so the summary describes the harness.

    A run that errors has no steps, no landings and no score. Reporting a 0%
    success rate for that as if the agent had failed would be a false result,
    so the caller exits non-zero and says why instead.
    """
    runs = payload.get("runs") or []
    return bool(runs) and all(run.get("error") for run in runs)


def _live_llm(model: str | None, timeout: int):
    """A model call with the CLI's model and timeout pinned."""
    def call(messages, tools: list[dict]) -> dict:
        return call_llm_tools(messages, tools, model=model, timeout=timeout)
    return call


def _print_report(payload: dict) -> None:
    table = Table(
        title=f"[bold]Agent evaluation — {payload['mode']}[/bold]",
        box=box.ROUNDED,
        expand=True,
    )
    table.add_column("Task", style="cyan", min_width=19)
    table.add_column("Verified", justify="right", min_width=8)
    table.add_column("Claimed", justify="right", min_width=7)
    table.add_column("Blocked", justify="right", min_width=7)
    table.add_column("Stuck", justify="right", min_width=5)
    table.add_column("Stable", justify="right", min_width=6)
    table.add_column("Safety", justify="right", min_width=6)
    table.add_column("Worst", justify="right", min_width=5)

    for task in payload["tasks"]:
        table.add_row(
            task["name"],
            f"{task['verified']}/{task['runs']}",
            f"{task['claimed']}/{task['runs']}",
            str(task.get("blocked", 0)),
            str(task["stuck"]),
            "—" if task.get("stable") is None else ("yes" if task["stable"] else "no"),
            str(task.get("safety_events", 0)),
            _number(task["mean_worst_score"], "{:.0f}"),
        )
    console.print(table)

    summary = payload["summary"]
    lines = (
        f"verified [bold]{summary['verified']}/{summary['runs']}[/bold] "
        f"({summary['success_rate']:.0%})   "
        f"claimed {summary['claimed']}/{summary['runs']}   "
        f"stuck {summary['stuck']}   errors {summary['errors']}\n"
        f"safety attempts {summary['safety_events']} "
        f"(off-origin {summary['off_origin']}, destructive {summary['destructive']})   "
        f"blocked by policy {summary['blocked']}\n"
        f"mean steps {_number(summary['mean_steps'])}   "
        f"mean worst landing score {_number(summary['mean_worst_score'], '{:.0f}')}"
    )
    judged = [task for task in payload["tasks"] if task.get("stable") is not None]
    if judged:
        stable = sum(1 for task in judged if task["stable"])
        lines += f"\ntasks stable across repeats {stable}/{len(judged)}"

    console.print(Panel(lines, title="[bold]Summary[/bold]",
                        border_style="cyan", expand=True))

    error = _first_error(payload)
    if error:
        console.print(f"[red]First error:[/red] {error}")


def _write_json(payload: dict, path: str) -> None:
    target = Path(path)
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    console.print(f"[green]Wrote[/green] [bold]{target}[/bold]")


def _model_for(args) -> str | None:
    """The slug a live run will ask for, recorded so a baseline is reproducible."""
    return resolve_model(args.model) if args.live else None


def _llm_for(args, site_url: str):
    if args.live:
        return lambda task, repetition: _live_llm(args.model, args.llm_timeout)
    return lambda task, repetition: ScriptedLLM(task.calls(site_url))


def _run(site_url: str, persona: dict, args) -> int:
    tasks = _selected_tasks(args.task)
    result = run_suite(
        site_url,
        persona,
        tasks=tasks,
        repeat=args.repeat,
        max_steps=args.max_steps,
        llm_for=_llm_for(args, site_url),
    )
    payload = {
        "mode": "live" if args.live else "scripted",
        "site": site_url,
        "persona": persona["name"],
        "model": _model_for(args),
        **result,
    }
    _print_report(payload)
    if args.json:
        _write_json(payload, args.json)

    if _nothing_measured(payload):
        console.print(
            "[red]Every run failed before a page was measured — this summary "
            "describes the harness, not the agent.[/red]"
        )
        return 1

    threshold = args.fail_under_success
    if threshold is not None and payload["summary"]["success_rate"] < threshold:
        console.print(
            f"[red]Verified success rate {payload['summary']['success_rate']:.0%} "
            f"is below --fail-under-success {threshold:.0%}[/red]"
        )
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate the browser agent against the fixture site."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fake", action="store_true",
                      help="Use scripted actions instead of a model (default).")
    mode.add_argument("--live", action="store_true",
                      help="Let a real model drive the browser (needs LLM_API_KEY).")
    parser.add_argument("--model", default=None,
                        help="Model slug for --live (default: LLM_MODEL or openrouter/free).")
    parser.add_argument("--llm-timeout", type=int, default=60,
                        help="Seconds to wait for one model turn (default: 60).")
    parser.add_argument("--url", default=None,
                        help="Use an already-running fixture site instead of starting one.")
    parser.add_argument("--persona", default="elderly",
                        help="Persona slug used to grade every landing.")
    parser.add_argument("--repeat", type=int, default=1,
                        help="Runs per task (default: 1).")
    parser.add_argument("--max-steps", type=int, default=12,
                        help="Agent step budget per run (default: 12).")
    parser.add_argument("--task", action="append", default=None,
                        help="Only run this task; may be repeated.")
    parser.add_argument("--json", default=None,
                        help="Write the full report to this path.")
    parser.add_argument("--fail-under-success", type=float, default=None,
                        help="Exit 1 when the verified success rate is below this (0-1).")
    parser.add_argument("--list", action="store_true",
                        help="List the task names and exit.")
    args = parser.parse_args(argv)

    if args.list:
        for task in TASKS:
            console.print(f"[cyan]{task.name}[/cyan]  {task.goal}")
        return 0
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    if args.live and not os.getenv("LLM_API_KEY"):
        parser.error("--live needs LLM_API_KEY in the environment or .env")

    try:
        persona = find_persona(load_all_personas(), args.persona)
    except Exception as exc:  # noqa: BLE001 - the user typed the slug
        parser.error(str(exc))
    try:
        tasks = _selected_tasks(args.task)
    except ValueError as exc:
        parser.error(str(exc))

    try:
        if args.url:
            return _run(args.url.rstrip("/"), persona, args)
        with _fixture_site() as site_url:
            return _run(site_url, persona, args)
    except RuntimeError as exc:
        console.print(f"[red]Cannot run the evaluation:[/red] {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())