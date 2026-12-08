"""
extractor.py
------------
Uses Playwright to render a real webpage and extract computed UI properties.
Works with React, Vue, Tailwind, Next.js — anything a browser can render.

Install:
    pip install playwright
    playwright install chromium

Run the extractor on its own:
    python -m ui_auditer.extractor https://yoursite.com
"""

from __future__ import annotations
from ._MEASURE_JS import _MEASURE_JS as measure_js
from dataclasses import dataclass, field

from .contrast import contrast_samples_from_pairs


@dataclass
class UIProperties:
    url: str
    colors: list[str] = field(default_factory=list)
    fonts: list[str] = field(default_factory=list)
    font_sizes: list[str] = field(default_factory=list)
    font_size_weights: dict[str, int] = field(default_factory=dict)
    contrast_ratios: list[float] = field(default_factory=list)
    # Per-style samples: {"ratio", "font_size_px", "bold"}. The typography is
    # needed so the WCAG large-text exception can be applied per style.
    contrast_samples: list[dict] = field(default_factory=list)
    is_dark_mode: bool = False
    has_animations: bool = False
    running_animations: int = 0
    keyframe_animations: int = 0
    total_elements: int = 0
    max_dom_depth: int = 0
    buttons_count: int = 0
    links_count: int = 0
    inputs_count: int = 0
    text_density: float = 0.0
    title: str = ""
    # Dealbreaker signals — each one is observable from the rendered page.
    longest_text_block: int = 0
    scroll_depth_ratio: float = 0.0
    blocking_overlay: bool = False
    autoplay_media: int = 0
    hidden_navigation: bool = False
    # Same-origin links found on the page, used by ``--crawl``. Collected here
    # so crawling reuses the render the audit already paid for.
    same_origin_links: list[str] = field(default_factory=list)
    # Accessibility structure from the same render: one rectangle per
    # interactive element and the raw landmark counts. ``a11y.py`` turns them
    # into findings; nothing here decides pass or fail.
    tap_targets: list[dict] = field(default_factory=list)
    landmarks: dict[str, int] = field(default_factory=dict)
    # Visible content-bearing elements with no landmark ancestor, for axe's
    # ``region`` rule. Reported, never scored.
    outside_landmarks: list[dict] = field(default_factory=list)

def _properties_from(features: dict, url: str, title: str) -> UIProperties:
    """Turn a raw ``_MEASURE_JS`` payload into ``UIProperties``.

    Shared by the audit path (fresh context) and the live-page path (agent
    session), so contrast handling and field defaults cannot drift apart
    between the two.
    """
    pairs = features.pop("contrast_pairs", [])
    samples = contrast_samples_from_pairs(pairs)
    features["contrast_samples"] = samples
    features["contrast_ratios"] = [s["ratio"] for s in samples]
    return UIProperties(url=url, title=title, **features)


class Session:
    def __init__(self, timeout: int = 15000):
        self.timeout = timeout
        self._pw = None
        self._browser = None
        # One persistent context+page for the agent. Auditing never uses these:
        # measure() makes its own context so injected CSS cannot leak.
        self._context = None
        self._page = None
 
    def open(self) -> "Session":
        """Start the driver and launch one browser. Safe to call twice."""
        if self._browser is not None:
            return self
        try:
            from playwright.sync_api import sync_playwright  # stays lazy
        except ImportError as exc:
            raise RuntimeError(
                "Playwright is not installed. Run: pip install playwright "
                "then: playwright install chromium"
            ) from exc
        self._pw = sync_playwright().start()
        try:
            self._browser = self._pw.chromium.launch(headless=True)
        except Exception as exc:
            self._stop_driver()
            if "Executable doesn't exist" in str(exc):
                raise RuntimeError("Chromium is not installed for Playwright. "
                                   "Run: playwright install chromium") from exc
            raise
        return self
 
    def page(self, timeout: int | None = None):
        """The agent's page: one context that survives clicks, typing and reloads.

        Created on first use so auditing (which wants a fresh context per
        measurement) never pays for it. A closed page is rebuilt rather than
        handed back dead, so a caller cannot hold a stale handle across reloads.
        """
        if self._browser is None:
            raise RuntimeError("Session is not open. Call open() first.")
        if self._page is not None and not self._page.is_closed():
            return self._page
        self._context = self._browser.new_context()
        self._page = self._context.new_page()
        self._page.set_default_timeout(timeout or self.timeout)
        return self._page

    def measure(self, url, timeout=None, inject_css=None) -> UIProperties:
        if self._browser is None:
            raise RuntimeError("Session is not open. Call open() first.")
        if not url.startswith(("http://", "https://", "file://")):
            url = "https://" + url
        ctx = self._browser.new_context()          # fresh: no cookie/CSS leak
        try:
            page = ctx.new_page()
            page.goto(url, wait_until="networkidle", timeout=timeout or self.timeout)
            if inject_css:
                page.add_style_tag(content=inject_css)
                page.wait_for_timeout(150)
            title = page.title()
            features = page.evaluate(measure_js())
        finally:
            ctx.close()
        return _properties_from(features, url, title)

    def measure_current_page(self) -> UIProperties:
        """Measure the page the agent is already on, without navigating.

        ``measure()`` opens a throwaway context and waits for ``networkidle``;
        an agent mid-journey needs the opposite — the cookies, redirects and
        form state it has earned, read where it left them. ``_MEASURE_JS``
        only reads computed styles and geometry (it never scrolls), so the
        page is left exactly as the agent had it.
        """
        page = self.page()
        return _properties_from(page.evaluate(measure_js()), page.url, page.title())
 
    def close(self) -> None:
        """Close the browser and stop the driver. Safe to call twice."""
        context, self._context = self._context, None
        self._page = None
        try:
            if context is not None:
                context.close()
        except Exception:  # noqa: BLE001 - page may already be gone
            pass
        browser, self._browser = self._browser, None
        try:
            if browser is not None:
                browser.close()
        except Exception:  # noqa: BLE001 - a crashed browser is already gone
            pass
        self._stop_driver()

    def _stop_driver(self) -> None:
        pw, self._pw = self._pw, None
        try:
            if pw is not None:
                pw.stop()
        except Exception:  # noqa: BLE001 - never mask the caller's error
            pass

    def __enter__(self): return self.open()
    def __exit__(self, *exc): self.close()
 
def extract(url, timeout=15000, inject_css=None) -> UIProperties:
    with Session(timeout) as session:
        return session.measure(url, timeout=timeout, inject_css=inject_css)



# Quick test — run: python -m ui_auditer.extractor https://yoursite.com
if __name__ == "__main__":
    import sys

    test_url = sys.argv[1] if len(sys.argv) > 1 else "https://github.com"
    print(f"Extracting from {test_url}...\n")
    props = extract(test_url)
    print(f"Title:        {props.title}")
    print(f"Dark mode:    {props.is_dark_mode}")
    print(f"Animations:   {props.has_animations}")
    print(f"Colors found: {len(props.colors)}")
    print(f"Fonts:        {props.fonts}")
    print(f"Font sizes:   {props.font_sizes}")
    print(f"Elements:     {props.total_elements}, depth {props.max_dom_depth}")
    print(f"Interactive:  {props.buttons_count} buttons, {props.links_count} links, {props.inputs_count} inputs")
    print(f"Text density: {props.text_density:.1%}")
    print(f"Contrast:     {len(props.contrast_samples)} text styles sampled")
    print(f"Longest text block: {props.longest_text_block} chars")
    print(f"Scroll depth:       {props.scroll_depth_ratio:.1f}x viewport")
    print(f"Blocking overlay:   {props.blocking_overlay}")
    print(f"Autoplay media:     {props.autoplay_media}")
    print(f"Hidden navigation:  {props.hidden_navigation}")
    print(f"Same-origin links:  {len(props.same_origin_links)}")
    print(f"Tap targets:        {len(props.tap_targets)} measured")
    print(f"Landmarks:          {props.landmarks or '—'}")
