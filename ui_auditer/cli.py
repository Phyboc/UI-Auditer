import io
import json
import sys
from contextlib import contextmanager
from dataclasses import asdict

import click
from rich.console import Console

# Fix UnicodeEncodeError on Windows legacy terminals (cp1252)
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

from .advisor import get_suggestions, write_css_fix_file  # noqa: E402
from .agent import BrowserTools, run_task  # noqa: E402
from .extractor import Session, UIProperties  # noqa: E402
from .policy import ActionPolicy  # noqa: E402
from .fixer import verify_fixes  # noqa: E402
from .reporter import (  # noqa: E402
    print_apply_result,
    print_comparison,
    print_crawl_table,
    print_report,
    print_run_report,
)
from .scorer import _slugify, find_persona, load_all_personas, score  # noqa: E402

console = Console()


def _normalise_url(url: str) -> str:
    if not url.startswith(("http://", "https://", "file://")):
        return "https://" + url
    return url


@contextmanager
def _session(timeout: int):
    """One browser for a block of measurements, closed even on sys.exit().

    Deliberately does not open the session: ``_extract_or_exit`` calls
    ``open()`` so a missing Playwright/Chromium still becomes the friendly
    RuntimeError message instead of a raw traceback.
    """
    session = Session(timeout)
    try:
        yield session
    finally:
        session.close()


def _extract_or_exit(session: Session, url: str, timeout: int) -> UIProperties:
    try:
        session.open()
        return session.measure(url, timeout=timeout)
    except RuntimeError as exc:
        # Setup problems (Playwright / Chromium missing) already carry the fix.
        console.print(f"[red]Cannot run the audit:[/red] {exc}")
    except Exception as exc:  # noqa: BLE001 - surfaced to the user, not swallowed
        message = str(exc)
        if "Executable doesn't exist" in message or "playwright install" in message:
            console.print(
                "[red]Chromium is not installed.[/red] "
                "Run: [bold]playwright install chromium[/bold]"
            )
        else:
            console.print(f"[red]Extraction failed:[/red] {message}")
    sys.exit(1)


def _crawl(session: Session, first: UIProperties, count: int, timeout: int,
           persona: dict) -> list[dict]:
    """Audit up to ``count`` same-origin links discovered on the start page."""
    pages: list[dict] = []
    for link in first.same_origin_links[:count]:
        try:
            page_props = session.measure(link, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - one bad page must not stop the run
            pages.append({"url": link, "error": str(exc).splitlines()[0][:200]})
            continue
        page_result = score(page_props, persona)
        pages.append({
            "url": link,
            "title": page_props.title,
            "score": page_result["overall_score"],
            "grade": page_result["grade"],
            "flags": len(page_result["dealbreakers_triggered"]),
        })
    return pages


def _interactive_pass(props: UIProperties, personas: list[dict], persona: dict) -> None:
    """Re-score one rendered page as the persona changes.

    The page is rendered once, before the loop. Every persona after the first
    is a re-score of the same ``UIProperties``, so a switch costs a report and
    nothing else — no navigation and no new browser context.
    """
    slugs = [_slugify(p["name"]) for p in personas]
    print_report(props, score(props, persona))
    console.print(
        f"[dim]Scored for[/dim] {_slugify(persona['name'])}[dim]. "
        f"Type a persona to re-score: {', '.join(slugs)} — or 'q' to quit.[/dim]"
    )

    while True:
        sys.stdout.write("persona> ")
        sys.stdout.flush()
        line = sys.stdin.readline()
        if not line:  # EOF: a closed pipe ends the session instead of hanging
            console.print()
            return
        slug = line.strip()
        if slug.lower() in {"q", "quit", "exit"}:
            return
        if not slug:
            continue
        try:
            persona = find_persona(personas, slug)
        except ValueError as exc:
            console.print(f"[yellow]{exc}[/yellow]")
            continue
        print_report(props, score(props, persona))


def _run_agent_or_exit(url: str, task: str, persona: dict, timeout: int,
                       allow_origins: tuple[str, ...] = (),
                       allow_destructive: bool = False,
                       deny_paths: tuple[str, ...] = (),
                       deny_submit: bool = False,
                       max_steps: int = 12,
                       screenshot_dir: str | None = None) -> dict:
    """Drive the site once with a model and return ``run_task``'s result."""
    try:
        policy = ActionPolicy.for_start(url).with_origins(
            _normalise_url(origin) for origin in allow_origins
        )
        if allow_destructive:
            policy = policy.with_destructive()
        if deny_paths:
            policy = policy.with_denied_paths(deny_paths)
        if deny_submit:
            policy = policy.without_submit()
    except ValueError as exc:
        console.print(f"[red]Policy error:[/red] {exc}")
        sys.exit(1)

    with _session(timeout) as session:
        with console.status(f"[cyan]Driving {url}…[/cyan]"):
            try:
                session.open()
                return run_task(task, url, BrowserTools(session, policy=policy),
                                persona=persona, max_steps=max_steps,
                                screenshot_dir=screenshot_dir)
            except RuntimeError as exc:
                # Setup problems (Playwright / Chromium missing) already carry the fix.
                console.print(f"[red]Cannot run the agent:[/red] {exc}")
            except Exception as exc:  # noqa: BLE001 - a reason, not a traceback
                console.print(
                    f"[red]Agent failed:[/red] {str(exc).splitlines()[0][:300]}"
                )
    sys.exit(1)


@click.command()
@click.argument("url")
@click.option("--persona", "-p", default="gen_z",
              help="Target audience slug: gen_z | elderly | corporate | minimalist | neurodivergent")
@click.option("--timeout", type=click.INT, default=15000, show_default=True,
              help="Page load timeout in milliseconds.")
@click.option("--json", "output_json", is_flag=True,
              help="Output raw JSON instead of the rich report.")
@click.option("--fix", "suggest_fix", is_flag=True, default=False, help="Generate CSS fix suggestions via LLM.")
@click.option("--apply", "apply_fixes", is_flag=True, default=False,
              help="With --fix: render each rule, keep only the ones that do not lower the score.")
@click.option("--compare", is_flag=True, default=False,
              help="Score against all five personas in one run.")
@click.option("--interactive", "interactive_mode", is_flag=True, default=False,
              help="Render once, then re-score the same page as you switch personas.")
@click.option("--crawl", type=click.INT, default=0, show_default=True,
              help="Also audit up to N same-origin links found on the page.")
@click.option("--agent", "agent_task", default=None,
              help="Let a model drive the browser to complete TASK, grading every landing.")
@click.option("--allow-origin", "allow_origins", multiple=True,
              help="Additional origin the agent may visit (repeatable).")
@click.option("--allow-destructive", is_flag=True, default=False,
              help="Permit clicks on delete/logout/pay controls (default: blocked).")
@click.option("--deny-path", "deny_paths", multiple=True,
              help="Path the agent may not navigate to, e.g. /settings (repeatable).")
@click.option("--deny-submit", "deny_submit", is_flag=True, default=False,
              help="Refuse clicks that submit a form (default: allowed).")
@click.option("--max-steps", "max_steps", type=click.IntRange(min=1), default=12,
              show_default=True, help="Step budget for --agent.")
@click.option("--screenshots", "screenshot_dir", default=None, metavar="DIR",
              help="With --agent: save a full-page PNG of every landing to DIR.")
@click.option("--fail-under", "fail_under", type=click.INT, default=None,
              help="Exit with status 1 when any audited page scores below this.")
@click.option("--output", "-o", "output_path", default=None,
              help="Output path for suggested CSS fixes (default: suggested_fixes.css).")
def main(url, persona, timeout, output_json, suggest_fix, apply_fixes, compare, crawl,
         interactive_mode, agent_task, allow_origins, allow_destructive, deny_paths,
         deny_submit, max_steps, screenshot_dir, fail_under, output_path):
    """Evaluate a webpage's UI against a target audience persona."""

    console.quiet = bool(output_json)  # keep stdout clean for piping

    if apply_fixes and not suggest_fix:
        console.print("[red]--apply requires --fix[/red] to generate the rules it verifies.")
        sys.exit(1)

    if not agent_task and (allow_origins or allow_destructive or deny_paths
                           or deny_submit or screenshot_dir):
        console.print("[red]These flags require --agent: --allow-origin, "
                      "--allow-destructive, --deny-path, --deny-submit, "
                      "--screenshots.[/red]")
        sys.exit(1)

    url = _normalise_url(url)

    # Load all personas and find the one requested
    try:
        all_personas = load_all_personas()
        persona_data = find_persona(all_personas, persona)
    except Exception as e:
        console.print(f"[red]Persona error:[/red] {e}")
        sys.exit(1)

    if interactive_mode:
        # One render, many scores: the flags below each mean a different pass
        # over the site (or a single machine-readable payload), which a loop
        # cannot honour.
        if (agent_task or crawl or compare or suggest_fix or apply_fixes
                or output_json or fail_under is not None):
            console.print("[red]--interactive scores one rendered page in a loop: drop "
                          "--agent, --crawl, --compare, --fix, --apply, --json and "
                          "--fail-under.[/red]")
            sys.exit(1)
        with _session(timeout) as session:
            with console.status(f"[cyan]Rendering {url}…[/cyan]"):
                props = _extract_or_exit(session, url, timeout)
        _interactive_pass(props, all_personas, persona_data)
        sys.exit(0)

    if agent_task:
        # --agent is its own pass over the site: the model decides what to see,
        # so crawling, comparing and fixing would each be answering a question
        # the run has already answered.
        if crawl or compare or suggest_fix or apply_fixes:
            console.print("[red]--agent drives the browser itself: drop "
                          "--crawl, --compare, --fix and --apply.[/red]")
            sys.exit(1)
        run = _run_agent_or_exit(url, agent_task, persona_data, timeout,
                                 allow_origins, allow_destructive, deny_paths,
                                 deny_submit, max_steps,
                                 screenshot_dir=screenshot_dir)
        if output_json:
            print(json.dumps({"agent": run}, indent=2))
        else:
            print_run_report(run)
        if fail_under is not None:
            graded = [e["score"] for e in run["page_scores"] if "score" in e]
            worst = min(graded) if graded else 100
            if worst < fail_under:
                console.print(f"[red]Score {worst} is below --fail-under {fail_under}[/red]")
                sys.exit(1)
        # A run that stopped short is a failed run, whatever the pages scored.
        sys.exit(0 if run["success"] and not run["stuck"] else 1)

    # One browser renders the start page and every crawled link, then closes
    # before the (slow, optional) LLM call so no process sits idle in between.
    with _session(timeout) as session:
        with console.status(f"[cyan]Rendering {url}…[/cyan]"):
            props = _extract_or_exit(session, url, timeout)
        pages = _crawl(session, props, crawl, timeout, persona_data) if crawl else None

    result = score(props, persona_data)
    comparison = None
    if compare:
        comparison = sorted(
            (score(props, p) for p in all_personas),
            key=lambda r: r["overall_score"],
            reverse=True,
        )

    llm_suggestions = None
    apply_result = None
    if suggest_fix:
        with console.status("[yellow]Asking LLM for fix suggestions…[/yellow]"):
            try:
                llm_suggestions = get_suggestions(props, persona_data, result)
            except Exception as e:
                console.print(f"[yellow]⚠ LLM fix failed:[/yellow] {e}")
                console.print("[dim]Set LLM_API_KEY in your .env file to use AI suggestions.[/dim]")

    if llm_suggestions:
        fixes = llm_suggestions.get("css_fixes", [])
        if apply_fixes:
            with console.status("[magenta]Re-rendering each suggested fix…[/magenta]"), \
                    _session(timeout) as session:
                apply_result = verify_fixes(
                    fixes,
                    result,
                    lambda css: score(
                        session.measure(url, timeout=timeout, inject_css=css),
                        persona_data,
                    ),
                )
            css_path = write_css_fix_file(
                {
                    "summary": llm_suggestions.get("summary", ""),
                    "css_fixes": apply_result["kept"],
                },
                output_path=output_path,
            )
            console.print(
                f"[green]✓ {len(apply_result['kept'])}/{len(fixes)} fixes verified[/green] "
                f"[bold]{css_path}[/bold]"
            )
        else:
            css_path = write_css_fix_file(llm_suggestions, output_path=output_path)
            console.print(f"[green]✓ CSS fixes written to[/green] [bold]{css_path}[/bold]")

    if output_json:
        payload = {
            "properties": asdict(props),
            "score": result,
            "fixes": llm_suggestions,
        }
        if comparison is not None:
            payload["comparison"] = comparison
        if apply_result is not None:
            payload["apply"] = apply_result
        if pages is not None:
            payload["pages"] = pages
        print(json.dumps(payload, indent=2))
    else:
        print_report(props, result, suggestions=llm_suggestions)
        if comparison:
            console.print()
            print_comparison(comparison)
        if apply_result:
            console.print()
            print_apply_result(apply_result)
        if pages:
            console.print()
            print_crawl_table(pages)

    if fail_under is not None:
        scores = [result["overall_score"]]
        if comparison:
            scores += [r["overall_score"] for r in comparison]
        if pages:
            scores += [p["score"] for p in pages if "score" in p]
        worst = min(scores)
        if worst < fail_under:
            console.print(f"[red]Score {worst} is below --fail-under {fail_under}[/red]")
            sys.exit(1)


if __name__ == "__main__":
    main()
