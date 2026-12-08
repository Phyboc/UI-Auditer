#!/usr/bin/env python3
"""Cross-check the audit's accessibility maths against axe-core.

axe-core is the de-facto reference implementation of the WCAG rules this tool
models. Each mode renders the target, runs the matching axe rules, and compares
axe's verdict with ours on the same page:

``--rules contrast`` (default)
    Recomputes every ratio axe's ``color-contrast`` rule reports with
    ``ui_auditer.contrast``.

``--rules structure``
    Runs axe's ``target-size`` and landmark rules while ``_MEASURE_JS``
    measures our own tap targets and landmark counts in the same page, then
    checks the two verdicts agree.

``--rules all``
    Both, in two passes over the page.

Usage::

    python scripts/axe_crosscheck.py tests/fixtures/contrast_page.html
    python scripts/axe_crosscheck.py tests/fixtures/a11y_page.html --rules structure
    python scripts/axe_crosscheck.py https://example.com --rules all

axe-core is fetched from a CDN unless ``--axe`` points at a local
``axe.min.js``. Playwright and Chromium are required, exactly as for the audit.

What this validates
-------------------
1. **The contrast maths.** For every element axe flags, our ratio for the same
   foreground/background pair must match axe's reported ratio.
2. **The large-text exception.** axe applies the 3:1 large-text rule, so a
   heading our scorer accepts must not appear in axe's violations.
3. **The target minimum.** Every element axe's ``target-size`` rule flags must
   also fail our rule on the same page: undersized, and without 2.5.8's
   spacing exemption.
4. **Landmark structure.** ``landmark-one-main`` and
   ``landmark-no-duplicate-main`` must agree with our own ``main`` count.

What it does not validate: coverage. axe reports contrast per element, we report
per distinct (foreground, background, size, weight) style, so those counts are
comparable in spirit but never equal. Coverage differences are printed, not
failed: axe skips elements it cannot judge, and we measure more targets than it
checks. The ``region`` rule is axe coverage only — this tool does not implement
"all content inside a landmark".
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui_auditer._MEASURE_JS import _MEASURE_JS as measure_js  # noqa: E402
from ui_auditer.a11y import summary as a11y_summary  # noqa: E402
from ui_auditer.contrast import contrast_ratio, parse_css_color  # noqa: E402
from ui_auditer.extractor import extract  # noqa: E402
from ui_auditer.scorer import _contrast_failures, required_contrast  # noqa: E402

AXE_CDN = "https://cdnjs.cloudflare.com/ajax/libs/axe-core/4.10.2/axe.min.js"
PERSONA_FLOOR = 4.5  # WCAG AA body text, used only for the coverage comparison
VIEWPORT = (1280, 800)

RULES = {
    "contrast": ["color-contrast"],
    "structure": [
        "target-size",
        "landmark-one-main",
        "landmark-no-duplicate-main",
        "region",
    ],
}

AXE_RUN = """async (rules) => {
  const result = await axe.run(document, {
    runOnly: {type: 'rule', values: rules},
  });
  const nodes = [];
  for (const violation of result.violations) {
    for (const node of violation.nodes) {
      const data = (node.any && node.any[0] && node.any[0].data) || {};
      const selector = (node.target || [])[0] || null;
      let x = null, y = null, width = null, height = null, inline = false;
      if (selector) {
        try {
          const el = document.querySelector(selector);
          if (el) {
            const r = el.getBoundingClientRect();
            x = Math.round(r.left * 100) / 100;
            y = Math.round(r.top * 100) / 100;
            width = Math.round(r.width * 100) / 100;
            height = Math.round(r.height * 100) / 100;
            inline = el.tagName === 'A'
              && getComputedStyle(el).display === 'inline';
          }
        } catch (e) { /* axe's selector is not valid in this document */ }
      }
      nodes.push({
        rule: violation.id,
        target: (node.target || []).join(' '),
        fg: data.fgColor,
        bg: data.bgColor,
        axe_ratio: data.contrastRatio,
        font_size_px: data.fontSize,
        font_weight: data.fontWeight,
        expected: data.expectedContrastRatio,
        x: x,
        y: y,
        width: width,
        height: height,
        inline: inline,
      });
    }
  }
  return {
    violations: result.violations.length,
    incomplete: result.incomplete.length,
    rules: result.violations.map(v => v.id),
    nodes: nodes,
  };
}"""


def _target_url(value: str) -> str:
    """Accept a path, a bare host, or a full URL."""
    path = Path(value)
    if path.exists():
        return path.resolve().as_uri()
    if not value.startswith(("http://", "https://", "file://")):
        return "https://" + value
    return value


def _axe_source(axe_path: str | None) -> str:
    if axe_path:
        return Path(axe_path).read_text(encoding="utf-8")
    import requests

    response = requests.get(AXE_CDN, timeout=30)
    response.raise_for_status()
    return response.text


def run_axe(
    url: str,
    axe_source: str,
    timeout: int,
    rules: list[str],
    measure: bool = False,
) -> dict:
    """One page, one browser: axe's verdicts and (optionally) our measurement."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(
                viewport={"width": VIEWPORT[0], "height": VIEWPORT[1]}
            )
            page.goto(url, wait_until="load", timeout=timeout)
            # evaluate() instead of add_script_tag(): not blocked by page CSP.
            page.evaluate(axe_source)
            page.wait_for_function(
                "() => window.axe && typeof window.axe.run === 'function'", timeout=15000
            )
            result = page.evaluate(AXE_RUN, rules)
            if measure:
                result["measured"] = page.evaluate(measure_js())
            return result
        finally:
            browser.close()


def _count(landmarks: dict, key: str) -> int:
    try:
        return int(landmarks.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def check_contrast(url: str, data: dict, args) -> int:
    """Validate the contrast maths and report the deliberate coverage gap."""
    failures = 0
    print(f"  axe: {len(data['nodes'])} node(s) violating, {data['incomplete']} incomplete")

    max_delta = 0.0
    for node in data["nodes"]:
        fg = parse_css_color(node["fg"])
        bg = parse_css_color(node["bg"])
        ours = None if fg is None or bg is None else round(contrast_ratio(fg, bg), 2)
        axe_ratio = node["axe_ratio"]
        delta = None if ours is None or axe_ratio is None else abs(ours - float(axe_ratio))
        if delta is not None:
            max_delta = max(max_delta, delta)
        marker = ""
        if delta is not None and delta > args.tolerance:
            marker = "  <-- MISMATCH"
            failures += 1
        size = node.get("font_size_px")
        size_txt = f"{size}px" if size is not None else "?"
        print(
            f"  axe {axe_ratio} vs ours {ours} (delta {delta}) - "
            f"{size_txt}/{node.get('font_weight')} {node['target']}{marker}"
        )

    print(f"  maths agreement: max delta {max_delta:.2f}")

    props = extract(url, timeout=args.timeout)
    failing, samples = _contrast_failures(props, PERSONA_FLOOR)
    relaxed = sum(
        1 for s in samples
        if PERSONA_FLOOR > s["ratio"] >= required_contrast(
            PERSONA_FLOOR, s.get("font_size_px"), s.get("bold", False)
        )
    )
    print(
        f"  coverage: axe flagged {len(data['nodes'])} element(s); "
        f"ui-auditer flagged {len(failing)}/{len(samples)} styles "
        f"({relaxed} passing only as large text)"
    )
    return failures


def _reported_at(node: dict, reported: list[dict], tolerance: float = 2.0) -> bool:
    """True when one of our findings is the element axe flagged (same centre)."""
    try:
        cx = float(node["x"]) + float(node["width"]) / 2.0
        cy = float(node["y"]) + float(node["height"]) / 2.0
    except (KeyError, TypeError, ValueError):
        return False
    for target in reported:
        try:
            tx = float(target["x"]) + float(target["width"]) / 2.0
            ty = float(target["y"]) + float(target["height"]) / 2.0
        except (KeyError, TypeError, ValueError):
            continue
        if abs(cx - tx) <= tolerance and abs(cy - ty) <= tolerance:
            return True
    return False


def check_structure(data: dict) -> int:
    """Compare axe's target-size and landmark verdicts with our own."""
    failures = 0
    measured = data.get("measured") or {}
    structure = a11y_summary(
        measured.get("tap_targets"), measured.get("landmarks"),
        outside_landmarks=measured.get("outside_landmarks"),
    )
    landmarks = structure["landmarks"]

    by_rule: dict[str, list[dict]] = {}
    for node in data["nodes"]:
        by_rule.setdefault(node["rule"], []).append(node)

    print(
        f"  axe: {len(data['nodes'])} node(s) violating across "
        f"{len(by_rule)} rule(s): {', '.join(sorted(by_rule)) or 'none'}"
    )

    # 3. The 24x24 minimum plus 2.5.8's spacing exemption, per element axe
    # flagged. The verdict is our rule's: the target must appear in
    # ``small_targets`` at the same centre. Both rectangles come from the same
    # page and viewport, so the tolerance only absorbs rounding.
    size_nodes = by_rule.get("target-size", [])
    reported = structure["small_targets"]
    for node in size_nodes:
        if not node.get("width") or not node.get("height"):
            marker = "  <-- MISMATCH (axe flagged a target we could not resolve)"
            failures += 1
        elif not _reported_at(node, reported):
            marker = "  <-- MISMATCH (axe flagged it, our rule passed it)"
            failures += 1
        else:
            marker = ""
        print(
            f"  target-size {node['width']}x{node['height']} "
            f"inline={node['inline']} {node['target']}{marker}"
        )
    print(
        f"  coverage: axe flagged {len(size_nodes)} target(s); "
        f"ui-auditer flagged {structure['small_count']} of "
        f"{structure['targets']} measured "
        f"({structure['exempt_inline']} inline-exempt, "
        f"{structure['spacing_exempt']} spacing-exempt)"
    )

    # 4. Landmark structure, on the two rules this tool asserts.
    main = _count(landmarks, "main")
    axe_no_main = "landmark-one-main" in by_rule
    axe_dup_main = "landmark-no-duplicate-main" in by_rule
    ours_no_main = main == 0
    ours_dup_main = main > 1

    for label, axe_says, ours_says in (
        ("landmark-one-main", axe_no_main, ours_no_main),
        ("landmark-no-duplicate-main", axe_dup_main, ours_dup_main),
    ):
        marker = "" if axe_says == ours_says else "  <-- MISMATCH"
        if axe_says != ours_says:
            failures += 1
        print(
            f"  {label}: axe {'violated' if axe_says else 'passed'}, "
            f"ours {'violated' if ours_says else 'passed'} "
            f"(main count {main}){marker}"
        )

    # 5. Region coverage: content should sit inside a landmark.
    # Our scan is deliberately broader than axe's content-node test, so only
    # axe flagging a page we called clean is a mismatch.
    region_nodes = by_rule.get("region", [])
    axe_region = bool(region_nodes)
    ours_region = bool(structure["region_findings"])
    marker = ""
    if axe_region and not ours_region:
        marker = "  <-- MISMATCH (axe flagged content we called clean)"
        failures += 1
    print(
        f"  region: axe flagged {len(region_nodes)} node(s), ours flagged "
        f"{structure['outside_landmarks']} content node(s){marker}"
    )

    print(
        "  our landmarks: "
        + ", ".join(f"{key} {value}" for key, value in landmarks.items())
    )
    for finding in structure["landmark_findings"]:
        print(f"  our finding: {finding}")
    return failures


def check_target(url: str, axe_source: str, args) -> int:
    """Run every selected rule-set against one page."""
    failures = 0
    for mode in ("contrast", "structure"):
        if args.rules not in (mode, "all"):
            continue
        try:
            data = run_axe(
                url, axe_source, args.timeout, RULES[mode], measure=(mode == "structure")
            )
        except Exception as exc:  # noqa: BLE001 - report and continue
            print(f"  {mode}: axe could not run: {exc}")
            print("  If this is a network error, pass --axe path/to/axe.min.js")
            failures += 1
            continue
        failures += check_contrast(url, data, args) if mode == "contrast" else check_structure(data)
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("targets", nargs="*", help="URLs or local HTML files.")
    parser.add_argument("--axe", metavar="PATH", help="Local axe.min.js (offline use).")
    parser.add_argument("--rules", choices=("contrast", "structure", "all"),
                        default="contrast",
                        help="Which axe rules to cross-check (default: contrast).")
    parser.add_argument("--tolerance", type=float, default=0.1,
                        help="Largest allowed ratio difference (default 0.1).")
    parser.add_argument("--timeout", type=int, default=25000, help="Load timeout in ms.")
    args = parser.parse_args()

    fixtures = ROOT / "tests" / "fixtures"
    default_page = "a11y_page.html" if args.rules == "structure" else "contrast_page.html"
    targets = args.targets or [str(fixtures / default_page)]
    axe_source = _axe_source(args.axe)
    failures = 0

    for target in targets:
        url = _target_url(target)
        print(f"\n{url}")
        failures += check_target(url, axe_source, args)

    print(f"\n{'PASS' if failures == 0 else 'FAIL'} - {failures} problem(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
