"""Accessibility structure checks: tap targets, landmarks and region coverage.

WCAG 2.2 SC 2.5.8 asks for a 24x24 CSS-pixel target, except for a link that
sits inside a sentence and for an undersized target whose 24px circle meets no
other target. The browser side (``_MEASURE_JS``) reports only rectangles and
landmark counts; the verdicts live here so they can be unit-tested without a
browser, the same way ``contrast.py`` keeps the maths out of the injected
script.

Nothing here scores a page. It reports findings, so the persona scores and
every number derived from them are unchanged.
"""

from __future__ import annotations

import math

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


def _rect(target: dict) -> tuple[float, float, float, float] | None:
    """``(x, y, width, height)`` in CSS pixels, or ``None`` if unusable."""
    if not isinstance(target, dict):
        return None
    try:
        x = float(target.get("x"))
        y = float(target.get("y"))
        width = float(target.get("width"))
        height = float(target.get("height"))
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(value) for value in (x, y, width, height)):
        return None
    if width <= 0 or height <= 0:
        return None
    return x, y, width, height


def _circle_clears_rect(
    cx: float, cy: float, radius: float, rect: tuple[float, float, float, float]
) -> bool:
    """True when a circle does not intersect an axis-aligned rectangle."""
    x, y, width, height = rect
    dx = max(x - cx, 0.0, cx - (x + width))
    dy = max(y - cy, 0.0, cy - (y + height))
    return dx * dx + dy * dy >= radius * radius


def is_spacing_exempt(
    target: dict, targets: list[dict] | None, minimum: float = MIN_TARGET_PX
) -> bool:
    """True when 2.5.8's spacing exception applies to an undersized target.

    A 24px circle is centred on the target's bounding box; the target passes
    when that circle meets neither another target's rectangle nor the circle
    of another undersized target. A target without usable geometry is not
    exempted, so a missing position can only make the check stricter.
    """
    if not is_undersized(target, minimum):
        return False
    rect = _rect(target)
    if rect is None:
        return False
    x, y, width, height = rect
    cx = x + width / 2.0
    cy = y + height / 2.0
    radius = minimum / 2.0
    for other in targets or []:
        if other is target:
            continue
        other_rect = _rect(other)
        if other_rect is None:
            continue
        if is_undersized(other, minimum):
            ox, oy, other_width, other_height = other_rect
            centres = math.hypot(
                cx - (ox + other_width / 2.0), cy - (oy + other_height / 2.0)
            )
            if centres < radius * 2:
                return False
        elif not _circle_clears_rect(cx, cy, radius, other_rect):
            return False
    return True


def small_targets(
    targets: list[dict] | None, minimum: float = MIN_TARGET_PX
) -> list[dict]:
    """The targets that fail 2.5.8 after both exceptions, smallest first.

    Inline links are exempt outright; an undersized target is exempt when its
    circle has room. Everything else is a finding.
    """
    measured = targets or []
    found = [
        t for t in measured
        if is_undersized(t, minimum) and not is_spacing_exempt(t, measured, minimum)
    ]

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


def region_findings(outside: list[dict] | None) -> list[str]:
    """Content that sits outside every landmark — axe's ``region`` rule.

    A page should be navigable by landmark, not only by reading top to bottom.
    The count is of content-bearing elements (own text, or replaced content),
    with a few tags as a sample; which node is "content" is a judgement the
    browser-side measurement already made, so this only reports it.
    """
    nodes = [node for node in (outside or []) if isinstance(node, dict)]
    if not nodes:
        return []
    tags: list[str] = []
    for node in nodes:
        tag = str(node.get("tag") or "").strip()
        if tag and tag not in tags:
            tags.append(tag)
    sample = ", ".join(f"<{tag}>" for tag in tags[:3])
    suffix = f" (for example {sample})" if sample else ""
    return [
        f"{len(nodes)} content node(s) sit outside any landmark{suffix}."
    ]


def summary(
    targets: list[dict] | None,
    landmarks: dict | None,
    minimum: float = MIN_TARGET_PX,
    outside_landmarks: list[dict] | None = None,
) -> dict:
    """One record for the reporter and the axe cross-check script."""
    measured = targets or []
    small = small_targets(measured, minimum)
    exempt = [t for t in measured if isinstance(t, dict) and t.get("inline")]
    undersized = [t for t in measured if is_undersized(t, minimum)]
    spacing = [t for t in undersized if is_spacing_exempt(t, measured, minimum)]
    outside = [n for n in (outside_landmarks or []) if isinstance(n, dict)]
    return {
        "targets": len(measured),
        "small_targets": small,
        "small_count": len(small),
        "exempt_inline": len(exempt),
        "spacing_exempt": len(spacing),
        "landmarks": dict(landmarks or {}),
        "landmark_findings": landmark_findings(landmarks),
        "outside_landmarks": len(outside),
        "region_findings": region_findings(outside),
    }
