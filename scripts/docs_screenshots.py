#!/usr/bin/env python3
"""Regenerate the README screenshots from the local fixture site.

Every image comes from a real run — no mock-ups:

* the audit report and the five-persona comparison are the reporter's own
  output, recorded through a Rich console and rasterised from Rich's SVG;
* the agent report is a scripted ``run_task`` on the fixture site, so it needs
  no API key and always produces the same steps;
* the evaluation summary is ``python -m evals.run --fake``, the offline CI gate.

Usage::

    python scripts/docs_screenshots.py
    python scripts/docs_screenshots.py --out docs/screenshots --scale 2 --width 120

Playwright and Chromium are required, exactly as for the audit. The fixture
server is started in-process, so nothing has to be running beforehand.
"""

from __future__ import annotations

import argparse
import re
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import ui_auditer.reporter as reporter  # noqa: E402
import evals.run as eval_run  # noqa: E402
from evals.tasks import ScriptedLLM, TASKS  # noqa: E402
from rich.console import Console  # noqa: E402
from tests.fixtures.site.server import make_server  # noqa: E402
from ui_auditer.agent import BrowserTools, run_task  # noqa: E402
from ui_auditer.extractor import Session  # noqa: E402
from ui_auditer.scorer import load_all_personas, find_persona, score  # noqa: E402


def _scripted_run(base: str, task_name: str, persona: dict) -> dict:
    """A real ``run_task`` on the fixture site, driven by the scripted model.

    The same stand-in the offline evaluation uses, so the report is genuine and
    needs no API key.
    """
    task = next(t for t in TASKS if t.name == task_name)
    with Session(20000) as session:
        return run_task(
            task.goal,
            task.start_url(base),
            BrowserTools(session),
            llm=ScriptedLLM(task.calls(base)),
            persona=persona,
        )


def render_terminal(draw, destination: Path, width: int, scale: int, timeout: int) -> None:
    """Run ``draw`` against a recording console and save the result as PNG.

    Rich's SVG is the only faithful text-to-image route: it lays every glyph at
    its measured position. Playwright cannot screenshot the .svg file directly
    (it waits for render stability and times out), so the SVG is wrapped in a
    one-image HTML page and the image element itself is captured.
    """
    console = Console(record=True, width=width)
    reporter.console = console
    eval_run.console = console
    draw()

    svg_path = destination.with_suffix(".tmp.svg")
    console.save_svg(str(svg_path), title="ui-auditer")

    # The SVG's own viewBox is the only reliable size: an <img> of it has no
    # layout of its own, which makes element screenshots time out. Sizing the
    # viewport to the viewBox and capturing the page avoids that.
    match = re.search(r'viewBox="0 0 ([0-9.]+) ([0-9.]+)"',
                      svg_path.read_text(encoding="utf-8")[:4000])
    if not match:
        raise RuntimeError(f"Could not read the size of {svg_path}")
    width_px, height_px = (max(1, int(float(value))) for value in match.groups())

    wrapper = destination.with_suffix(".tmp.html")
    wrapper.write_text(
        "<body style='margin:0'>"
        f"<img style='display:block;width:{width_px}px;height:{height_px}px' "
        f"src='{svg_path.resolve().as_uri()}'></body>",
        encoding="utf-8",
    )

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(
                device_scale_factor=scale,
                viewport={"width": width_px, "height": height_px},
            )
            page = context.new_page()
            page.goto(wrapper.resolve().as_uri(), wait_until="load", timeout=timeout)
            page.screenshot(path=str(destination), animations="disabled", timeout=timeout)
        finally:
            browser.close()
            svg_path.unlink(missing_ok=True)
            wrapper.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(ROOT / "docs" / "screenshots"),
                        help="Directory for the PNGs (default: docs/screenshots).")
    parser.add_argument("--width", type=int, default=120,
                        help="Terminal width in columns (default: 120).")
    parser.add_argument("--scale", type=int, default=2, help="Pixel density (default: 2).")
    parser.add_argument("--timeout", type=int, default=30000, help="Render timeout in ms.")
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    server = make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = server.base_url
    personas = load_all_personas()
    elderly = find_persona(personas, "elderly")

    try:
        with Session(20000) as session:
            props = session.measure(base, timeout=20000)
            result = score(props, elderly)
            comparison = sorted(
                (score(props, persona) for persona in personas),
                key=lambda r: r["overall_score"], reverse=True,
            )

        shots = [
            ("audit-report.png", lambda: reporter.print_report(props, result)),
            ("compare.png", lambda: reporter.print_comparison(comparison)),
            (
                "agent-run.png",
                lambda: reporter.print_run_report(
                    _scripted_run(base, "signup_to_pricing", elderly)
                ),
            ),
            (
                "eval.png",
                lambda: eval_run.main(["--fake", "--url", base, "--fail-under-success", "1.0"]),
            ),
        ]

        for name, draw in shots:
            destination = out / name
            print(f"  {name}", flush=True)
            render_terminal(draw, destination, args.width, args.scale, args.timeout)
            print(f"    {destination.stat().st_size // 1024} KB")

    finally:
        server.shutdown()
        server.server_close()

    print(f"\nWrote {len(shots)} image(s) to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
