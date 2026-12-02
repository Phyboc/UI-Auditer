"""Accessibility structure checks: minimum tap-target size and landmarks.

WCAG 2.2 SC 2.5.8 asks for a 24x24 CSS-pixel target, with an exception for a
link that sits inside a sentence. The browser side (``_MEASURE_JS``) reports
only rectangles and landmark counts; the verdicts live here so they can be
unit-tested without a browser, the same way ``contrast.py`` keeps the maths out
of the injected script.

Nothing here scores a page. It reports findings, so the persona scores and
every number derived from them are unchanged.
"""

from __future__ import annotations

MIN_TARGET_PX = 24.0
"""WCAG 2.2 SC 2.5.8 minimum target size in CSS pixels."""


def is_undersized(target: dict, minimum: float = MIN_TARGET_PX) -> bool:
    """True when a measured target is below the minimum in either dimension.

    Inline links are exempt — the same exception axe's ``target-size`` rule
    applies. Exempt targets are still measured, so a report can show them.
    A target without usable geometry is not flagged rather than guessed at.
    """
    if not isinstance(target, dict) or target.get("inline"):
        return False
    try:
        width = float(target.get("width"))
        height = float(target.get("height"))
    except (TypeError, ValueError):
        return False
    return width < minimum or height < minimum


def small_targets(
    targets: list[dict] | None, minimum: float = MIN_TARGET_PX
) -> list[dict]:
    """The undersized, non-inline targets, smallest area first."""
    found = [t for t in targets or [] if is_undersized(t, minimum)]

    def area(target: dict) -> float:
        try:
            return float(target["width"]) * float(target["height"])
        except (KeyError, TypeError, ValueError):
            return 0.0

    return sorted(found, key=area)


def landmark_findings(landmarks: dict | None) -> list[str]:
    """Structural problems worth reporting, in a fixed order.

    Only the two landmarks this tool can assert without judgement are checked:
    a page needs exactly one ``main`` to skip to, and a ``nav`` to skip over.
    Every other landmark is counted and reported, not graded.
    """
    counts = landmarks or {}
    try:
        main = int(counts.get("main") or 0)
        nav = int(counts.get("nav") or 0)
    except (TypeError, ValueError):
        return []
    findings: list[str] = []
    if main == 0:
        findings.append(
            "No <main> landmark, so there is no skip target for the page content."
        )
    elif main > 1:
        findings.append(f"{main} <main> landmarks; a page must have exactly one.")
    if nav == 0:
        findings.append("No <nav> landmark, so the navigation cannot be skipped.")
    return findings


def summary(
    targets: list[dict] | None,
    landmarks: dict | None,
    minimum: float = MIN_TARGET_PX,
) -> dict:
    """One record for the reporter and the axe cross-check script."""
    measured = targets or []
    small = small_targets(measured, minimum)
    exempt = [t for t in measured if isinstance(t, dict) and t.get("inline")]
    return {
        "targets": len(measured),
        "small_targets": small,
        "small_count": len(small),
        "exempt_inline": len(exempt),
        "landmarks": dict(landmarks or {}),
        "landmark_findings": landmark_findings(landmarks),
    }
