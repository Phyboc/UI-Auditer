"""web.py — a local web UI and JSON API around the audit.

The CLI renders once and exits. This module keeps the same ``extract`` and
``score`` calls reachable from a browser, one page at a time, with no agent
features.

Run it from the checkout root::

    python -m ui_auditer.web          # http://127.0.0.1:8000

FastAPI and uvicorn are an optional extra::

    pip install -e ".[web]"

The server binds to 127.0.0.1 by default. The audit renders the page you give
it, so a public bind would let anyone on the network choose what Chromium
loads.
"""

from __future__ import annotations

import html
from dataclasses import asdict

from . import __version__
from .a11y import summary as a11y_summary
from .extractor import extract
from .scorer import _slugify, find_persona, load_all_personas, score

DEFAULT_TIMEOUT = 15000
MIN_TIMEOUT = 1000
MAX_TIMEOUT = 120000
ALLOWED_SCHEMES = ("http://", "https://", "file://")

LABELS = {
    "dark_mode": "Color Scheme",
    "typography": "Typography",
    "visual_density": "Visual Density",
    "animations": "Motion",
    "interactivity": "Interactivity",
}

_GRADE_COLOURS = {
    "A": "#2e7d32",
    "B": "#558b2f",
    "C": "#f9a825",
    "D": "#ef6c00",
    "F": "#c62828",
}


# ---------------------------------------------------------------------------
# Input rules
# ---------------------------------------------------------------------------

def normalise_url(url: str) -> str:
    """Accept a bare host or an http(s)/file URL, and refuse anything else.

    ``Session.measure`` prefixes ``https://`` to any string without a scheme,
    which would turn ``ftp://host`` into ``https://ftp://host``. Refusing the
    scheme here keeps the error honest instead of letting Chromium fail later.
    """
    text = (url or "").strip()
    if not text:
        raise ValueError("A URL is required.")
    if "://" in text and not text.startswith(ALLOWED_SCHEMES):
        raise ValueError(
            f"Unsupported URL scheme in '{text}'. Use http://, https:// or file://."
        )
    if text.startswith(ALLOWED_SCHEMES):
        return text
    return "https://" + text


def clamp_timeout(value) -> int:
    """Bound a timeout to a range a request can finish in."""
    try:
        timeout = int(value)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT
    return max(MIN_TIMEOUT, min(MAX_TIMEOUT, timeout))


def _measure(url: str, timeout: int):
    """The one browser call the web layer makes; tests replace this."""
    return extract(url, timeout=timeout)


def audit(
    url: str,
    persona: str = "gen_z",
    timeout: int = DEFAULT_TIMEOUT,
    compare: bool = False,
) -> dict:
    """Render one page, score it, and return a JSON-ready record.

    ``compare`` scores every persona from the single render, the same way
    ``--compare`` does on the CLI. The measurement is recorded once, so a
    persona switch costs no second render.
    """
    target = normalise_url(url)
    personas = load_all_personas()
    chosen = personas if compare else [find_persona(personas, persona)]

    props = _measure(target, clamp_timeout(timeout))
    return {
        "url": props.url,
        "title": props.title,
        "properties": asdict(props),
        "results": [score(props, item) for item in chosen],
        "a11y": a11y_summary(
            props.tap_targets,
            props.landmarks,
            outside_landmarks=props.outside_landmarks,
        ),
    }


# ---------------------------------------------------------------------------
# HTML rendering
# ---------------------------------------------------------------------------

_CSS = """
:root { color-scheme: light dark; }
body { font: 15px/1.5 system-ui, -apple-system, Segoe UI, sans-serif;
       margin: 0 auto; padding: 2rem 1.25rem; max-width: 62rem; }
h1 { font-size: 1.35rem; margin: 0 0 .25rem; }
h2 { font-size: 1.05rem; margin: 0 0 .5rem; }
form { display: flex; flex-wrap: wrap; gap: .75rem; align-items: end;
       margin: 1rem 0 1.5rem; }
label { display: flex; flex-direction: column; font-size: .8rem; gap: .2rem; }
label.check { flex-direction: row; align-items: center; }
input, select, button { font: inherit; padding: .35rem .5rem; }
input[name=url] { min-width: 24rem; }
button { cursor: pointer; }
table { border-collapse: collapse; width: 100%; margin: .25rem 0 .75rem; }
th, td { text-align: left; padding: .2rem .45rem; border-bottom: 1px solid #8884;
         font-weight: 400; vertical-align: middle; }
th { width: 11rem; }
td.num { text-align: right; width: 3rem; font-variant-numeric: tabular-nums; }
.card { border: 1px solid #8884; border-radius: 6px; padding: 1rem;
        margin-bottom: 1rem; }
.bar { background: #8883; border-radius: 3px; height: .75rem; overflow: hidden; }
.bar > span { display: block; height: 100%; }
.muted { opacity: .7; font-size: .85rem; }
.error { color: #c62828; }
ul { margin: .25rem 0 .5rem; padding-left: 1.2rem; }
code { font-size: .85em; }
"""


def _e(value) -> str:
    """Escape every piece of page-supplied text before it reaches the HTML."""
    return html.escape(str(value), quote=True)


def _bar(value: int) -> str:
    colour = "#2e7d32" if value >= 70 else "#f9a825" if value >= 45 else "#c62828"
    width = max(0, min(100, value))
    return f'<div class="bar"><span style="width:{width}%;background:{colour}"></span></div>'


def _layout(title: str, body: str) -> str:
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{_e(title)}</title><style>{_CSS}</style></head>"
        f"<body>{body}</body></html>"
    )


def _persona_options(selected: str = "gen_z") -> str:
    parts = []
    for persona in load_all_personas():
        slug = _slugify(persona["name"])
        chosen = " selected" if slug == selected else ""
        parts.append(f'<option value="{_e(slug)}"{chosen}>{_e(persona["name"])}</option>')
    return "".join(parts)


def render_form() -> str:
    """The one-page form: a URL, a persona, and an optional all-persona run."""
    body = (
        "<h1>UI-Auditer</h1>"
        '<p class="muted">Render one page in headless Chromium and score it for '
        "an audience persona.</p>"
        '<form method="post" action="/audit">'
        '<label>URL <input type="text" name="url" value="https://example.com" '
        'required autofocus></label>'
        f'<label>Persona <select name="persona">{_persona_options()}</select></label>'
        f'<label>Timeout (ms) <input type="number" name="timeout" '
        f'value="{DEFAULT_TIMEOUT}" min="{MIN_TIMEOUT}" max="{MAX_TIMEOUT}" '
        'step="1000"></label>'
        '<label class="check"><input type="checkbox" name="compare" value="on">'
        " All personas</label>"
        '<button type="submit">Audit</button>'
        "</form>"
        '<p class="muted">JSON API: '
        '<code>/api/audit?url=https://example.com&amp;persona=gen_z</code></p>'
    )
    return _layout("UI-Auditer", body)


def _result_card(result: dict) -> str:
    grade = result["grade"]
    overall = result["overall_score"]
    colour = _GRADE_COLOURS.get(grade, "#555")
    rows = []
    for key, label in LABELS.items():
        value = int(result["breakdown"].get(key, 0))
        rows.append(
            f"<tr><th>{_e(label)}</th><td class=\"num\">{value}</td>"
            f'<td style="width:35%">{_bar(value)}</td></tr>'
        )
    overall_row = (
        "<tr><th>Overall</th>"
        f'<td class="num"><b>{overall}</b></td>'
        f'<td style="width:35%">{_bar(overall)}'
        f' <b style="color:{colour}">{_e(grade)}</b></td></tr>'
    )

    findings = ""
    flags = result.get("dealbreakers_triggered") or []
    if flags:
        items = "".join(f"<li>{_e(item)}</li>" for item in flags)
        findings += f'<p class="error">Dealbreakers triggered</p><ul>{items}</ul>'
    notes = result.get("recommendations") or []
    if notes:
        items = "".join(f"<li>{_e(item)}</li>" for item in notes)
        findings += f"<p>Recommendations</p><ul>{items}</ul>"
    if not findings:
        findings = '<p class="muted">No findings.</p>'

    return (
        '<div class="card">'
        f'<h2>{_e(result["persona_name"])}</h2>'
        f'<table>{"".join(rows)}{overall_row}</table>'
        f"{findings}</div>"
    )


def _measured_card(payload: dict) -> str:
    props = payload["properties"]
    a11y = payload["a11y"]
    sizes = ", ".join(props["font_sizes"][:6]) or "—"
    landmarks = ", ".join(f"{key} {count}" for key, count in a11y["landmarks"].items())
    rows = [
        ("Title", payload["title"] or "—"),
        ("Dark mode", "yes" if props["is_dark_mode"] else "no"),
        ("Animations", "yes" if props["has_animations"] else "no"),
        ("Elements", props["total_elements"]),
        ("Text density", f'{props["text_density"]:.1%}'),
        ("Font sizes", sizes),
        ("Tap targets", f'{a11y["targets"]} measured, {a11y["small_count"]} under 24px'),
        ("Landmarks", landmarks or "none"),
    ]
    table = "".join(
        f"<tr><th>{_e(key)}</th><td>{_e(value)}</td></tr>" for key, value in rows
    )
    findings = a11y["landmark_findings"] + a11y["region_findings"]
    if findings:
        items = "".join(f"<li>{_e(item)}</li>" for item in findings)
        table += f'<tr><th>Structure</th><td><ul>{items}</ul></td></tr>'
    return f'<div class="card"><h2>Measured page</h2><table>{table}</table></div>'


def render_result(payload: dict) -> str:
    """The audit page: every persona scored, then the measurement behind it."""
    heading = payload["title"] or payload["url"]
    cards = "".join(_result_card(result) for result in payload["results"])
    body = (
        f"<h1>{_e(heading)}</h1>"
        f'<p class="muted">{_e(payload["url"])}</p>'
        f"{cards}{_measured_card(payload)}"
        '<p><a href="/">&larr; audit another page</a></p>'
    )
    return _layout(f"UI-Auditer — {heading}", body)


def render_error(message: str) -> str:
    body = (
        '<h1 class="error">Audit failed</h1>'
        f"<p>{_e(message)}</p>"
        '<p><a href="/">&larr; try another URL</a></p>'
    )
    return _layout("UI-Auditer — error", body)


def _failure(exc: Exception) -> str:
    """A message a user can act on, without a traceback in the page."""
    message = str(exc).strip() or exc.__class__.__name__
    return message.splitlines()[0]


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

def create_app():
    """Build the FastAPI app.

    FastAPI is imported here, not at module level, so ``import ui_auditer.web``
    without the optional extra explains the fix instead of raising bare.
    """
    try:
        from fastapi import FastAPI, Form
        from fastapi.responses import HTMLResponse, JSONResponse
    except ImportError as exc:  # pragma: no cover - depends on the install
        raise RuntimeError(
            'The web UI needs its optional extra. Run: pip install -e ".[web]"'
        ) from exc

    app = FastAPI(
        title="UI-Auditer",
        version=__version__,
        description="Score a rendered page against an audience persona.",
    )

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        return HTMLResponse(render_form())

    @app.post("/audit", response_class=HTMLResponse)
    def audit_form(
        url: str = Form(...),
        persona: str = Form("gen_z"),
        timeout: int = Form(DEFAULT_TIMEOUT),
        compare: str = Form(""),
    ) -> HTMLResponse:
        try:
            payload = audit(url, persona, timeout, compare=bool(compare))
        except ValueError as exc:
            return HTMLResponse(render_error(str(exc)), status_code=400)
        except Exception as exc:  # noqa: BLE001 - a browser failure is the answer
            return HTMLResponse(render_error(_failure(exc)), status_code=502)
        return HTMLResponse(render_result(payload))

    @app.get("/api/audit")
    def api_audit(
        url: str,
        persona: str = "gen_z",
        timeout: int = DEFAULT_TIMEOUT,
        compare: bool = False,
    ) -> JSONResponse:
        try:
            payload = audit(url, persona, timeout, compare=compare)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except Exception as exc:  # noqa: BLE001 - a browser failure is the answer
            return JSONResponse({"error": _failure(exc)}, status_code=502)
        return JSONResponse(payload)

    return app


def main(argv: list[str] | None = None) -> None:
    """Serve the web UI on localhost."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="ui-auditer-web",
        description="Local web UI for UI-Auditer.",
    )
    parser.add_argument("--host", default="127.0.0.1",
                        help="Bind address (default 127.0.0.1, local only).")
    parser.add_argument("--port", type=int, default=8000, help="Bind port.")
    args = parser.parse_args(argv)

    try:
        import uvicorn
    except ImportError as exc:  # pragma: no cover - depends on the install
        raise SystemExit(
            'uvicorn is not installed. Run: pip install -e ".[web]"'
        ) from exc

    uvicorn.run(create_app(), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
