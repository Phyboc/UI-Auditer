from pathlib import Path

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.text import Text
from rich import box
from .extractor import UIProperties
from .a11y import summary as a11y_summary
 
console = Console()
 
 
# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
 
def _rgb_to_hex(rgb_str: str) -> str | None:
    try:
        nums = [int(float(x.strip()))
                for x in rgb_str.replace("rgba","").replace("rgb","").strip("()").split(",")]
        return "#{:02x}{:02x}{:02x}".format(nums[0], nums[1], nums[2])
    except Exception:
        return None
 
 
def _swatches(colors: list[str], limit: int = 10) -> Text:
    t = Text()
    for c in colors[:limit]:
        hex_c = _rgb_to_hex(c) if c.startswith("rgb") else c
        if hex_c:
            try:
                t.append("█", style=hex_c)
            except Exception:
                pass
    return t
 
 
def _bar(score: int, width: int = 20) -> Text:
    filled = round((score / 100) * width)
    empty  = width - filled
    color  = "green" if score >= 70 else "yellow" if score >= 45 else "red"
    t = Text()
    t.append("█" * filled, style=color)
    t.append("░" * empty,  style="bright_black")
    t.append(f" {score}%", style=color + " bold")
    return t
 
 
def _grade_style(grade: str) -> str:
    return {"A": "bold green", "B": "green", "C": "yellow",
            "D": "red", "F": "bold red"}.get(grade, "white")
 
 
# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------
 
def _print_extraction_table(props: UIProperties) -> None:
    t = Table(box=box.SIMPLE, show_header=False, expand=True, padding=(0, 1))
    t.add_column("Key",   style="dim",   ratio=1)
    t.add_column("Value", style="white", ratio=3)
 
    t.add_row("Dark mode",    "✓ Yes" if props.is_dark_mode else "No")
    t.add_row("Animations",   "✓ Yes" if props.has_animations else "No")
    t.add_row("Colors",       str(len(props.colors)))
    t.add_row("Palette",      _swatches(props.colors))
    t.add_row("Fonts",        ", ".join(props.fonts[:4]) or "—")
    t.add_row("Font sizes",   ", ".join(props.font_sizes[:6]) or "—")
    t.add_row("Elements",     str(props.total_elements))
    t.add_row("DOM depth",    str(props.max_dom_depth))
    t.add_row("Buttons",      str(props.buttons_count))
    t.add_row("Links",        str(props.links_count))
    t.add_row("Inputs",       str(props.inputs_count))
    t.add_row("Text density", f"{props.text_density:.1%}")

    structure = a11y_summary(props.tap_targets, props.landmarks,
                             outside_landmarks=props.outside_landmarks)
    exemptions = []
    if structure["exempt_inline"]:
        exemptions.append(f"{structure['exempt_inline']} inline-exempt")
    if structure["spacing_exempt"]:
        exemptions.append(f"{structure['spacing_exempt']} spacing-exempt")
    t.add_row(
        "Tap targets",
        f"{structure['targets']} measured, {structure['small_count']} under 24px"
        + (f" ({', '.join(exemptions)})" if exemptions else ""),
    )
    if structure["landmarks"]:
        t.add_row("Landmarks", ", ".join(
            f"{key} {count}" for key, count in structure["landmarks"].items()
        ))
    t.add_row(
        "Outside landmarks",
        f"{structure['outside_landmarks']} content node(s)"
        if structure["outside_landmarks"] else "none",
    )

    samples = [s for s in props.contrast_samples if isinstance(s, dict) and "ratio" in s]
    if samples:
        low = min(samples, key=lambda s: s["ratio"])
        target = (low.get("targets") or [None])[0]
        t.add_row(
            "Lowest contrast",
            f"{low['ratio']}:1" + (f"  [dim]{target}[/dim]" if target else ""),
        )
 
    console.print(Panel(t, title="[bold cyan]Extracted Properties[/bold cyan]",
                        border_style="cyan", expand=True))
 
 
def _print_score_table(result: dict) -> None:
    grade   = result["grade"]
    overall = result["overall_score"]
 
    labels = {
        "dark_mode":      "Color Scheme",
        "typography":     "Typography",
        "visual_density": "Visual Density",
        "animations":     "Motion",
        "interactivity":  "Interactivity",
    }
 
    t = Table(
        title=f"[bold]{result['persona_name']}[/bold]",
        box=box.ROUNDED, expand=True, show_header=True,
    )
    t.add_column("Category",  style="dim", min_width=16)
    t.add_column("Score Bar", min_width=26)
    t.add_column("%", justify="right", min_width=5)
 
    for key, label in labels.items():
        s = result["breakdown"].get(key, 0)
        t.add_row(label, _bar(s), str(s))
 
    t.add_section()
    t.add_row(
        "[bold]Overall[/bold]",
        _bar(overall),
        f"[{_grade_style(grade)} bold]{overall} ({grade})[/{_grade_style(grade)} bold]"
    )
    console.print(t)
 
 
def _print_findings(result: dict) -> None:
    recs = result.get("recommendations", [])
    dbs  = result.get("dealbreakers_triggered", [])
    if not recs and not dbs:
        return
 
    lines = Text()
    if dbs:
        lines.append("⚠  Dealbreakers triggered\n", style="bold red")
        for d in dbs:
            lines.append(f"  • {d}\n", style="red")
        if recs:
            lines.append("\n")
    if recs:
        lines.append("💡 Recommendations\n", style="bold yellow")
        for i, r in enumerate(recs, 1):
            lines.append(f"  {i}. {r}\n", style="yellow")
 
    console.print(Panel(lines, title="[bold]Findings[/bold]",
                        border_style="yellow", expand=True))
 
 
def _print_llm_suggestions(suggestions: dict) -> None:
    provider = suggestions.get("provider", "LLM")
    summary  = suggestions.get("summary", "")
    css_fixes = suggestions.get("css_fixes", [])
    non_css   = suggestions.get("non_css_suggestions", [])
 
    # Summary panel
    console.print(Panel(
        Text(summary, style="white"),
        title=f"[bold green]🔧 AI Fix Suggestions[/bold green] [dim]via {provider}[/dim]",
        border_style="green", expand=True,
    ))
 
    # CSS fixes table
    if css_fixes:
        t = Table(box=box.ROUNDED, expand=True, show_header=True)
        t.add_column("Selector",  style="cyan",  min_width=14)
        t.add_column("Property",  style="dim",   min_width=18)
        t.add_column("New Value", style="green", min_width=14)
        t.add_column("Reason",    style="white")
        for fix in css_fixes:
            t.add_row(
                fix.get("selector", ""),
                fix.get("property", ""),
                fix.get("value", ""),
                fix.get("reason", ""),
            )
        console.print(t)
 
    # Non-CSS suggestions
    if non_css:
        lines = Text()
        for i, s in enumerate(non_css, 1):
            lines.append(f"  {i}. {s}\n", style="white")
        console.print(Panel(lines, title="[bold]Non-CSS Suggestions[/bold]",
                            border_style="dim", expand=True))
 
 
def print_comparison(results: list[dict]) -> None:
    """One row per persona — the ``--compare`` view."""
    t = Table(title="[bold]All personas[/bold]", box=box.ROUNDED, expand=True)
    t.add_column("Persona", style="cyan", min_width=18)
    for label in ("Color", "Type", "Density", "Motion", "Interact"):
        t.add_column(label, justify="right", min_width=6)
    t.add_column("Overall", justify="right", min_width=12)
    t.add_column("Grade", justify="center", min_width=5)
    t.add_column("Flags", justify="right", min_width=5)

    for r in results:
        b = r.get("breakdown", {})
        t.add_row(
            r["persona_name"],
            str(b.get("dark_mode", 0)),
            str(b.get("typography", 0)),
            str(b.get("visual_density", 0)),
            str(b.get("animations", 0)),
            str(b.get("interactivity", 0)),
            _bar(r["overall_score"], width=8),
            f"[{_grade_style(r['grade'])}]{r['grade']}[/{_grade_style(r['grade'])}]",
            str(len(r.get("dealbreakers_triggered", []))),
        )
    console.print(t)


def print_apply_result(apply: dict) -> None:
    """Show which suggested rules survived re-rendering, and by how much."""
    steps = apply.get("steps", [])
    if steps:
        t = Table(title="[bold]Closed-loop verification[/bold]", box=box.ROUNDED, expand=True)
        t.add_column("Rule", style="cyan")
        t.add_column("Score", justify="right", min_width=9)
        t.add_column("Result", min_width=9)
        for step in steps:
            after = "—" if step.get("score_after") is None else str(step["score_after"])
            verdict = "[green]kept[/green]" if step.get("kept") else "[red]dropped[/red]"
            t.add_row(
                f"{step.get('selector', '')} {{ {step.get('property', '')} }}",
                f"{step.get('score_before')} → {after}",
                verdict,
            )
        console.print(t)

    baseline = apply.get("baseline_score", 0)
    final = apply.get("final_score", 0)
    delta = final - baseline
    colour = "green" if delta > 0 else "yellow" if delta == 0 else "red"
    heading = Text()
    heading.append(f"  {baseline} → {final} ", style="bold")
    heading.append(f"({delta:+d})\n", style=f"bold {colour}")
    heading.append(
        f"  kept {len(apply.get('kept', []))} of "
        f"{len(apply.get('kept', [])) + len(apply.get('dropped', []))} suggested rules\n",
        style="white",
    )
    for item in apply.get("dropped", []):
        fix = item.get("fix", {})
        heading.append(
            f"  dropped {fix.get('selector', '?')} {{ {fix.get('property', '?')} }}: "
            f"{item.get('reason', '')}\n",
            style="dim",
        )
    console.print(Panel(heading, title="[bold]Applied fixes[/bold]",
                        border_style=colour, expand=True))

    if apply.get("css"):
        console.print(Panel(
            Text(apply["css"], style="green"),
            title="[bold]Verified CSS[/bold]",
            border_style="green",
            expand=True,
        ))


def print_crawl_table(pages: list[dict]) -> None:
    """Summary of the pages audited by ``--crawl``."""
    t = Table(title="[bold]Crawled pages[/bold]", box=box.ROUNDED, expand=True)
    t.add_column("URL", style="cyan")
    t.add_column("Score", justify="right", min_width=7)
    t.add_column("Grade", justify="center", min_width=5)
    t.add_column("Flags", justify="right", min_width=5)

    scored = []
    for page in pages:
        if page.get("error"):
            t.add_row(page["url"], "[red]error[/red]", "—", "—")
            continue
        scored.append(page["score"])
        t.add_row(
            page["url"],
            str(page["score"]),
            f"[{_grade_style(page['grade'])}]{page['grade']}[/{_grade_style(page['grade'])}]",
            str(page.get("flags", 0)),
        )
    if scored:
        t.add_section()
        t.add_row("[bold]Mean[/bold]", f"[bold]{sum(scored) / len(scored):.0f}[/bold]", "", "")
    console.print(t)


def print_run_report(result: dict) -> None:
    """How the agent's run went: the verdict, each landing graded, each step.

    ``result`` is ``run_task``'s return value, so the stuck verdict, the
    ``page_scores`` from measuring in place, and the transcript all come from
    one record.
    """
    console.print()
    console.rule("[bold]UI-Auditer agent[/bold]")

    stuck = result.get("stuck")
    steps = result.get("steps") or []
    verdict = Text()
    if stuck:
        verdict.append("⚠ stuck  ", style="bold red")
        verdict.append(f"{stuck['reason']} at step {stuck['step']}: "
                       f"{stuck.get('detail', '')}\n", style="red")
    elif result.get("success"):
        verdict.append("✓ completed  ", style="bold green")
        verdict.append(f"{result.get('summary') or 'no summary'}\n", style="green")
    else:
        verdict.append("✗ did not finish  ", style="bold red")
        verdict.append(f"{result.get('summary') or 'the model stopped calling tools'}\n",
                       style="red")
    verdict.append(f"  final url: {result.get('final_url') or '—'}\n", style="dim")
    verdict.append(f"  steps taken: {len(steps)}", style="dim")
    shots = [entry for entry in (result.get("page_scores") or [])
             if entry.get("screenshot")]
    if shots:
        directory = Path(shots[0]["screenshot"]).parent
        verdict.append(f"\n  screenshots: {len(shots)} in {directory}", style="dim")
    console.print(Panel(verdict, title="[bold]Run[/bold]",
                        border_style="cyan", expand=True))

    scores = result.get("page_scores") or []
    if scores:
        t = Table(title="[bold]Landings[/bold]", box=box.ROUNDED, expand=True)
        t.add_column("Step", justify="right", min_width=4)
        t.add_column("Action", style="dim", min_width=8)
        t.add_column("URL", style="cyan")
        t.add_column("Score", justify="right", min_width=5)
        t.add_column("Grade", justify="center", min_width=5)
        t.add_column("Flags", justify="right", min_width=5)
        for entry in scores:
            if "error" in entry:
                t.add_row(str(entry["step"]), entry["action"], entry["url"],
                          "[red]error[/red]", "—", "—")
                continue
            t.add_row(
                str(entry["step"]), entry["action"], entry["url"],
                str(entry["score"]),
                f"[{_grade_style(entry['grade'])}]{entry['grade']}"
                f"[/{_grade_style(entry['grade'])}]",
                str(len(entry.get("dealbreakers") or [])),
            )
        graded = [entry["score"] for entry in scores if "score" in entry]
        if graded:
            t.add_section()
            t.add_row("[bold]Worst[/bold]", "", "", f"[bold]{min(graded)}[/bold]", "", "")
        console.print(t)

    if steps:
        t = Table(title="[bold]Steps[/bold]", box=box.ROUNDED, expand=True)
        t.add_column("Step", justify="right", min_width=4)
        t.add_column("Action", style="cyan", min_width=8)
        t.add_column("Outcome", style="white")
        for step in steps:
            if step.get("stuck"):
                outcome = f"[red]stuck: {step['stuck']}[/red]"
            else:
                outcome = (step.get("result") or "").replace("\n", " ")[:90]
            t.add_row(str(step["step"]), step["action"], outcome)
        console.print(t)

    console.print()
    console.rule()


# ---------------------------------------------------------------------------
# Public entry point — called directly from cli.py
# ---------------------------------------------------------------------------
 
def print_report(
    props: UIProperties,
    result: dict | None = None,
    suggestions: dict | None = None,
) -> None:
    """
    Print the full terminal report.
 
    Args:
        props:       UIProperties from extractor.py
        result:      scoring dict from scorer.py
        suggestions: LLM fix dict from llm_advisor.py (only if --fix was passed)
    """
    console.print()
    console.rule(f"[bold]UI-Auditer[/bold]  [dim]{props.url}[/dim]")
    console.print(f"  [dim]Title:[/dim] {props.title or '—'}\n")
 
    _print_extraction_table(props)
 
    if result:
        console.print()
        _print_score_table(result)
        console.print()
        _print_findings(result)
 
    if suggestions:
        console.print()
        _print_llm_suggestions(suggestions)
 
    console.print()
    console.rule()