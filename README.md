<div align="center">

# UI‑Auditer

### *Real‑world UI review for real audiences*

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)]()
[![License](https://img.shields.io/badge/License-MIT-green)]()
[![Playwright](https://img.shields.io/badge/Playwright-Headless-45ba4b?logo=playwright&logoColor=white)]()
[![CLI](https://img.shields.io/badge/CLI-Click-ff69b4)]()
[![Rich](https://img.shields.io/badge/Reports-Rich-f5c542)]()

---

> **Evaluate any webpage's UI against your target audience — and get a scored report with actionable fixes.**\
> No UX researcher required. No static HTML parsing. Just a real browser, heuristic scoring, and optional AI‑generated CSS suggestions.

<br />

</div>

---

## Table of Contents

- [Overview](#overview)
- [Key Features](#key-features)
- [Architecture & Tech Stack](#architecture--tech-stack)
- [Getting Started](#getting-started)
  - [Prerequisites](#prerequisites)
  - [Installation](#installation)
  - [Environment Variables](#environment-variables)
- [Usage](#usage)
  - [Basic Audit](#basic-audit)
  - [Agent-Driven Audit](#agent-driven-audit)
  - [Personas](#personas)
  - [Interactive persona switching](#interactive-persona-switching)
  - [AI‑Powered Fix Suggestions](#ai-powered-fix-suggestions)
  - [Custom Output Path](#custom-output-path)
  - [JSON Output](#json-output)
  - [Web UI](#web-ui)
- [Scoring Dimensions](#scoring-dimensions)
- [Measurement & Limitations](#measurement--limitations)
- [Testing](#testing)
- [Project Structure](#project-structure)
- [Pipeline](#pipeline)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)

---

## Overview

**UI‑Auditer** is a developer‑friendly CLI tool that bridges the gap between shipping code and knowing whether it *feels right* for your users. Point it at any URL — local dev server, staging, or production — tell it who your audience is, and get back a scored, dimension‑by‑dimension report with specific recommendations.

Behind the scenes, it launches a **headless Chromium browser** (via Playwright) to render pages exactly as a real user would see them — including React, Vue, Next.js, Tailwind, or any JavaScript‑driven framework. Computed styles are extracted directly from the browser engine, then compared against **literature-informed audience personas** in a rule‑based heuristic scorer. Optionally, an **LLM** can generate concrete CSS fix suggestions tailored to the selected persona.

---

## Key Features

| Capability | Description |
|---|---|
| **Real Browser Rendering** | Full Playwright‑powered Chromium — not static HTML parsing. Sees what users see. |
| **Audience Personas** | 5 built‑in, literature-informed personas (Gen‑Z, Elderly, Corporate, Minimalist, Neurodivergent) — each with unique preferences & dealbreakers. |
| **Multi-Dimension Scoring** | Colour scheme (including measured contrast), typography, visual density, motion, and interactivity — with an overall letter grade (A–F). |
| **Measured Contrast** | WCAG 2.1 ratios from real text/background pairs, checked against each persona's `min_contrast_ratio`. |
| **Dealbreaker System** | Audience‑specific red flags that instantly penalise the score (e.g., auto‑playing video for neurodivergent users). |
| **Beautiful Terminal Reports** | Rich‑powered tables, color bars, and responsive layouts — looks great in any terminal width. |
| **AI‑Generated CSS Fixes** | Pass `--fix` to get audience‑aware CSS suggestions from an LLM (OpenRouter), saved to a CSS file. |
| **CI‑Friendly JSON Output** | `--json` flag dumps structured data for piping, automation, or dashboards (Rich output suppressed). |
| **Local Web UI** | Optional FastAPI page and JSON API — one URL, one persona, the same scores as the CLI (`pip install -e ".[web]"` or `pip install "ui-auditer[web]"`). |
| **pip‑installable** | `pip install .` from the checkout, or `pip install ui-auditer` once released — the `ui-auditer` command then works everywhere. |
| **Offline‑First** | Base scoring is fully rule‑based — no API keys needed for core functionality. |

---

## Architecture & Tech Stack

```
┌─────────────┐    ┌──────────────┐    ┌────────────┐    ┌──────────────┐
│   Browser   │    │  Extractor   │    │   Scorer   │    │   Reporter   │
│  (Playwright│───▶│  (extractor  │───▶│ (scorer.py)│───▶│  (reporter   │
│  Chromium)  │    │   .py)       │    │            │    │   .py)       │
└─────────────┘    └──────────────┘    └────────────┘    └──────────────┘
                                               │              │
                                               ▼              ▼
                                        ┌────────────┐  ┌──────────────┐
                                        │ Persona    │  │   Advisor    │
                                        │ (persona   │  │ (advisor.py) │
                                        │  .json)    │  │   (LLM)      │
                                        └────────────┘  └──────────────┘
```

| Layer | Technology | Role |
|---|---|---|
| **CLI** | [Click](https://click.palletsprojects.com/) | Argument parsing, command orchestration |
| **Browser** | [Playwright](https://playwright.dev/) | Headless Chromium rendering & computed style extraction |
| **Measurement** | Python (`contrast.py`) | Colour parsing, WCAG luminance and contrast ratios |
| **Scoring** | Python (rule‑based heuristics) | Compares extracted properties against persona JSON |
| **Reporting** | [Rich](https://rich.readthedocs.io/) | Terminal UI — tables, panels, colour bars |
| **AI Advisor** | [Requests](https://requests.readthedocs.io/) | HTTP calls to OpenRouter / Groq LLM API |
| **Config** | [python‑dotenv](https://pypi.org/project/python-dotenv/) + JSON | Environment variables + human‑editable persona definitions |
| **Runtime** | Python **3.11+** | Modern Python with dataclasses, type hints, f‑strings |

---

## Getting Started

### Prerequisites

- **Python 3.11 or newer**
- **pip** (Python package manager)
- *(Optional)* An LLM API key for `--fix` suggestions

### Installation

From PyPI, after the first release is published:

```bash
pip install ui-auditer
pip install "ui-auditer[web]"     # adds the local web UI
playwright install chromium
```

Until then, and for development, install **this folder** and its dependencies.

```bash
# 1. Create and activate an isolated environment (recommended)
python -m venv .venv
source .venv/Scripts/activate     # Windows (Git Bash)
# source .venv/bin/activate       # macOS / Linux

# 2. Install this checkout (the package comes from the working tree, not an index)
pip install -e ".[dev]"

# 3. Download the Chromium build Playwright drives (one-time, ~120 MB)
playwright install chromium

# 4. Verify
ui-auditer https://example.com --persona corporate
```

`pip install -e .` only reads `pyproject.toml` from the folder you are standing in; it
never downloads the `ui-auditer` project itself. Editable mode means source edits take
effect immediately.

### Running without installing the package

The tool also runs straight from the checkout. The runtime dependencies still need to
exist, but the package does not:

```bash
pip install playwright click rich requests python-dotenv
playwright install chromium

# must be run from the folder that contains the ui_auditer package
python -m ui_auditer https://example.com --persona gen_z
python -m ui_auditer https://example.com --persona corporate --json
```

`python -m ui_auditer` puts the current directory on `sys.path`, so it works from this
folder and nowhere else. `pip install -e .` is what makes the `ui-auditer` command
available from anywhere. The extractor can be exercised on its own as well:

```bash
python -m ui_auditer.extractor https://example.com
```

> **If a command fails:** `Chromium is not installed for Playwright` means the browser
> step was skipped; `Playwright is not installed` means the dependency step was skipped.
> Both are one-command fixes.

### Environment Variables

The only required variable is for the **optional** AI features (`--fix` and
`--agent`):

```bash
# .env — place in project root (automatically loaded)
LLM_API_KEY=sk-or-v1-your-openrouter-api-key-here
# LLM_MODEL=nvidia/nemotron-3.5-lightning:free   # optional pin
```

`LLM_MODEL` is optional and defaults to `openrouter/free`, a router that keeps
working when an individual free model is retired. Pin it when runs must be
comparable, for example an evaluation baseline.

A provider refusal names the model and the fix instead of a bare `HTTPError`:

| Response | Meaning | What to do |
|---|---|---|
| **404** | The slug is retired — the body says "no provider serves this model anymore" | Set `LLM_MODEL` to a slug from <https://openrouter.ai/models> that supports tool calling |
| **401** | `LLM_API_KEY` was rejected | Check the key in `.env` |
| **429** | The free tier is rate-limited | Retry, or pin another model |

> **Note:** Without `.env`, the tool runs **fully offline** using rule‑based heuristics. The `--fix` flag simply returns fallback suggestions.

---

## Usage

### Basic Audit

```bash
# Audit a production site for Gen‑Z users
ui-auditer https://example.com --persona gen_z

# Audit a local dev server for elderly users (with extended timeout)
ui-auditer http://localhost:3000 --persona elderly --timeout 30000

# Evaluate against the corporate persona
ui-auditer https://www.example.com --persona corporate

# Score all five personas from a single render
ui-auditer https://example.com --compare

# Audit the page plus two same-origin links it points at
ui-auditer https://www.python.org --crawl 2 --persona elderly
```

![Audit report](docs/screenshots/audit-report.png)

### Closed-loop fix verification

`--fix` proposes rules; `--apply` proves them:

```bash
ui-auditer https://example.com --fix --apply -o verified_fixes.css
```

Each suggested rule is injected into a fresh render of the page, which is then
re-measured and re-scored. A rule is kept only when it does not lower the score,
and the CSS file contains just the survivors:

```
Closed-loop verification
body { background-color }              56 → 48   dropped
body { color }                         56 → 51   dropped
*, *::before, *::after { animation }   56 → 56   kept
```

That is the difference between "an LLM thinks this helps" and "this page got
worse, so the rule is discarded". Findings are annotated with the element they
came from, so a contrast problem reads `worst 2.85:1 at p.intro`.

### CI usage

```bash
# Non-zero exit code when any audited page scores below 55
ui-auditer https://example.com --fail-under 55
```

`.github/workflows/ui-audit.yml` runs the audit on a schedule and on demand,
with `url`, `persona` and `min_score` inputs. `--crawl` counts every audited page
when `--fail-under` is set, so one bad page in a crawl fails the job.

### Agent-Driven Audit

`--agent TASK` lets a model drive a real browser one action at a time, using the
accessibility tree's role/name refs instead of CSS selectors. Every page it
lands on is scored for the selected persona, and the report carries each step,
the landings, and whether the run finished or got stuck:

```bash
ui-auditer https://example.com --persona elderly \
  --agent "Sign up with agent@example.com and reach the pricing page."
```

![Agent run](docs/screenshots/agent-run.png)

The default policy is **read-only and same-origin**: the agent may visit the
origin it starts on and click ordinary controls, but a click whose accessible
name looks destructive (delete, log out, pay now, …) is refused before
Playwright sees it. A direct navigation to another origin is refused before the
request is made; a click or same-origin redirect that lands off-origin is
refused once it lands, and the agent may not read or act on that page. Widen
it deliberately:

```bash
# Allow a second origin (repeatable) and destructive clicks
ui-auditer https://example.com --agent "Delete the draft" \
  --allow-origin https://accounts.example.com --allow-destructive
```

Path-level rules narrow the walk further, even inside an allowed origin:

```bash
ui-auditer https://example.com --agent "Open the pricing page" \
  --deny-path /settings --deny-path /billing
```

A denied path is a prefix at a path boundary, so `/settings` covers
`/settings/account` but not `/settings-backup`. A link whose `href` points at a
denied path is refused before the click, so the page never moves there.

For an audit that must not change anything at all, `--deny-submit` refuses any
click that would submit a form — a real submit control, not a name match, so a
button called "Create account" is caught whether or not its label says so:

```bash
ui-auditer https://example.com --agent "Look at the signup form" --deny-submit
```

A blocked action is returned to the model as a tool error, so it can choose
another path instead of ending the run. `--agent` is exclusive with `--crawl`,
`--compare`, `--fix` and `--apply`; use `--json` for the full transcript and
`--fail-under` to fail on the worst landing.

The step budget is 12 by default; `--max-steps` raises or lowers it:

```bash
ui-auditer https://example.com --agent "Delete the draft" --max-steps 20
```

Every landing the agent reaches can also be saved as a full-page PNG with
`--screenshots DIR`: `step-00.png` is the entry page, then `step-NN.png` is the
landing after step NN. Each path is recorded on the landing, so `--json` and the
run report both point at the files, and a capture that fails is noted as
`screenshot_error` instead of ending the run:

```bash
ui-auditer https://example.com --agent "Sign up and reach pricing" --screenshots shots
```

### Personas

| Slug | Audience | Color Scheme | Font Range | Density | Animations | Min contrast |
|---|---|---|---|---|---|---|
| `gen_z` | Gen‑Z Tech Early Adopter | Dark mode preferred | 12–16px | High | Yes | 4.5:1 |
| `elderly` | Elderly Digital Novice | Light mode preferred | 16–24px | Low | No | 7.0:1 |
| `corporate` | Corporate Power User | Neutral / system | 11–14px | High | No | 4.5:1 |
| `minimalist` | Minimalist Creative | Monochromatic | 13–18px | Very Low | Subtle | 4.5:1 |
| `neurodivergent` | Neurodivergent Focus Optimizer | Pastel / low‑stim | 13–16px | Moderate | No | 5.0:1 |

Each persona includes **dealbreakers** — patterns that tank the score (e.g., auto‑playing videos for neurodivergent users, excessive whitespace for corporate).

![Five-persona comparison](docs/screenshots/compare.png)

### Interactive persona switching

Render the page once and re-score it as you switch audiences — no second
navigation, no second browser context:

```bash
ui-auditer http://127.0.0.1:8765 --interactive
```

```
Scored for gen_z. Type a persona to re-score: gen_z, elderly, corporate, …
persona> elderly
…
persona> q
```

Each switch is a re-score of the one measurement, so the loop costs a report
and nothing else. `q`, `quit`, `exit` or EOF end it. `--interactive` is
exclusive with `--agent`, `--crawl`, `--compare`, `--fix`, `--apply`, `--json`
and `--fail-under`.

### AI‑Powered Fix Suggestions

```bash
# Get audience‑aware CSS fixes from an LLM
ui-auditer https://example.com --persona elderly --fix
```

When `--fix` is passed:
1. The extracted properties, scoring results, and persona are sent as a prompt to an LLM via OpenRouter.
2. The LLM returns structured JSON with CSS selectors/properties/values and non‑CSS suggestions.
3. CSS fixes are written to **`suggested_fixes.css`** — ready to drop into your project.
4. The terminal report includes a dedicated AI Suggestions panel.
5. With `--apply`, every rule is rendered and re-scored before it is written (see above).

### Custom Output Path

Use `--output` or `-o` to control where the CSS fixes file is written:

```bash
# Write CSS fixes to a custom path
ui-auditer https://example.com --fix -o ./public/fixes.css

# Combine with --json (JSON to stdout, CSS to file)
ui-auditer https://example.com --json --fix -o ./fixes.css | jq '.score'
```

### JSON Output

```bash
# Pipe structured data to jq or your own tooling
ui-auditer https://example.com --persona corporate --json
```

> **Note:** When `--json` is used, all Rich terminal output is suppressed — only clean JSON hits stdout, making it safe for piping.

Example output (trimmed — `fixes` is `null` unless `--fix` is passed):

```json
{
  "properties": {
    "url": "https://example.com",
    "title": "Example Domain",
    "colors": ["rgb(0, 0, 0)", "rgb(0, 0, 238)"],
    "fonts": ["system-ui"],
    "font_sizes": ["16px", "14px"],
    "font_size_weights": {"16px": 166, "14px": 740},
    "contrast_ratios": [18.1, 18.1, 8.1],
    "contrast_samples": [
      {"ratio": 18.1, "font_size_px": 16, "bold": false},
      {"ratio": 18.1, "font_size_px": 14, "bold": false},
      {"ratio": 8.1, "font_size_px": 16, "bold": false}
    ],
    "is_dark_mode": false,
    "has_animations": false,
    "running_animations": 0,
    "keyframe_animations": 0,
    "total_elements": 22,
    "max_dom_depth": 4,
    "buttons_count": 0,
    "links_count": 1,
    "inputs_count": 0,
    "text_density": 0.32,
    "longest_text_block": 206,
    "scroll_depth_ratio": 1.08,
    "blocking_overlay": false,
    "autoplay_media": 0,
    "hidden_navigation": false
  },
  "score": {
    "persona_name": "Corporate Power User",
    "overall_score": 71,
    "grade": "B",
    "breakdown": {
      "dark_mode": 82,
      "typography": 82,
      "visual_density": 80,
      "animations": 100,
      "interactivity": 10
    },
    "recommendations": ["Typography mismatch — 18% of visible text is outside 11–14px. …"],
    "dealbreakers_triggered": []
  },
  "fixes": null
}
```

---

### Web UI

The web UI is an optional extra. It needs FastAPI and uvicorn; nothing else in the tool changes.

```bash
pip install -e ".[web]"
ui-auditer-web                 # http://127.0.0.1:8000
ui-auditer-web --port 8500
```

Open the page, type a URL and a persona, and press **Audit**. The result shows each persona's overall score and grade, the five dimension bars, its dealbreakers and recommendations, and the measurement behind them — tap targets, landmarks and region findings. Tick **All personas** to score all five from one render.

The same record is available as JSON:

```bash
curl "http://127.0.0.1:8000/api/audit?url=https://example.com&persona=elderly"
curl "http://127.0.0.1:8000/api/audit?url=https://example.com&compare=true"
```

The server binds to `127.0.0.1` only, because the audit renders whatever URL it is given. A bad URL or unknown persona answers 400 with the cause; a page that cannot be rendered answers 502. The web UI has no agent features — use the CLI for `--agent`, `--fix` and `--crawl`.

---

## Scoring Dimensions

| Dimension | Weight | What's Checked |
|---|---|---|
| **Color Scheme** | Equal | Dark/light mode match **plus measured WCAG 2.1 contrast** against the persona's `min_contrast_ratio` |
| **Typography** | Equal | Font sizes against persona min/max, weighted by visible character count |
| **Visual Density** | Equal | Text-node area / page area vs expected density (very_low → high), capped at 1.0 |
| **Motion** | Equal | Running and keyframe animations vs persona preference; hover transitions are ignored |
| **Interactivity** | Equal | Button + link + form-control count vs expected interface complexity (`interaction_density`) |
| **Dealbreakers** | Penalty | Each triggered dealbreaker docks **5 points**. Only signals the rendered page can expose are used — see below |

The final score is the **average of the five dimension scores** (20% each, 0–100) mapped to a letter grade:

| Grade | Score Range |
|---|---|
| **A** | 85–100 |
| **B** | 70–84 |
| **C** | 55–69 |
| **D** | 40–54 |
| **F** | 0–39 |

### Dealbreakers

Only red flags the DOM and computed styles can actually measure are declared.
`persona.json` and `ui_auditer/scorer.py` are kept in sync by a test that fails if a
persona declares a slug the scorer does not handle.

| Slug | Measured signal | Persona |
|---|---|---|
| `low_contrast_text` | WCAG ratio below the persona's `min_contrast_ratio` | Elderly |
| `large_blocks_of_text` | one text node >= 800 characters | Gen-Z |
| `excessive_whitespace_padding` | text density < 15% | Corporate |
| `cluttered_sidebar_layouts` | more than 300 DOM elements | Minimalist |
| `auto_playing_videos` | `<video autoplay>`, `<audio autoplay>`, or a playing video | Neurodivergent |
| `flashing_banner_animations` | any element running a keyframe animation | Neurodivergent |
| `infinite_scrolling_feeds` | page height >= 6x the viewport | Neurodivergent |
| `pop_up_advertisements` | fixed overlay covering >= 50% of the viewport on load | Minimalist |
| `unskippable_onboarding_modals` | same overlay signal | Corporate |
| `hidden_navigation` | `nav` hidden at desktop width (hamburger-only) | Elderly |

Removed because a rendered page cannot observe them: `slow_loading_animations`,
`accidental_swipe_gestures`, `lack_of_keyboard_shortcuts`, `bright_saturated_accent_colors`.
`light_mode_only_design` was also removed: the colour-scheme dimension already scores a
light page at 20/100 for a dark-mode persona, so a dealbreaker charged the same property twice.

---

## Measurement & Limitations

Every dimension is computed from the rendered page rather than estimated from the HTML:

| Signal | How it is measured |
|---|---|
| **Contrast** | For each visible text style, the text colour is paired with the effective background (walking up through transparent ancestors). WCAG 2.1 relative luminance gives a ratio, checked against the persona's `min_contrast_ratio` — relaxed by the WCAG 2/3 factor to 3:1 for large text (>=24px, or >=18.66px bold). The colour-scheme score is 60% dark/light match and 40% contrast compliance. |
| **Target size** | Every visible interactive control is measured from its bounding box. Anything under 24×24 CSS px (WCAG 2.2 SC 2.5.8) is reported, except links laid out inline and undersized targets whose 24px circle reaches no other target — the standard's inline and spacing exceptions. A finding, not a score input. |
| **Landmarks** | Landmark regions are counted from semantic tags and matching ARIA roles. No `<main>` (or more than one) and no `<nav>` each produce a finding. |
| **Region coverage** | Content-bearing elements — own text, or replaced content such as images and controls — are checked for a landmark ancestor. Anything outside one is reported, matching axe's `region` rule at a coarser granularity. |
| **Typography** | Font sizes are weighted by visible character count, so a small footer cannot outweigh body copy. |
| **Density** | Sum of text-node line boxes divided by page area, clipped to the viewport and capped at 1.0, so nested elements are not counted twice. |
| **Motion** | `document.getAnimations()` plus declared keyframe animations. CSS transitions (hover/focus styling) are ignored. |
| **Dark mode** | Background resolved from `<html>` first, then `<body>`, with `color-scheme` as a fallback. |

### Known limitations

- Contrast is sampled per text style, not per element, so one flagged style can stand for many elements. `scripts/axe_crosscheck.py` verifies the maths against axe-core, but the two deliberately report at different granularity.
- The large-text exception scales the persona floor by 2/3 rather than using WCAG's absolute 3:1, so a strict floor relaxes more in absolute terms (elderly 7.0:1 → 4.67:1, slightly stricter than WCAG AAA's 4.5:1).
- Tap-target reporting applies 2.5.8's inline and spacing exemptions, but the spacing test uses each target's bounding box: a target split across several lines is treated as one rectangle, where axe measures its client rects. `scripts/axe_crosscheck.py --rules structure` checks both verdicts against axe-core on the same page.
- Landmark findings assert only `main` and `nav`. `<header>`, `<footer>`, `<aside>`, `<form>` and `<section>` are counted and reported, not graded.
- Region coverage uses a content-node heuristic: an element counts when it has its own text or is replaced content, so it is deliberately broader than axe's `region` rule (4 content nodes vs axe's 1 on `tests/fixtures/a11y_page.html`). `<header>` and `<footer>` are treated as landmarks even when nested inside sectioning content, where ARIA would not.
- Dealbreaker signals are proxies, not detectors: `large_blocks_of_text` counts the longest single text node (a wall of text split into short paragraphs is missed), `infinite_scrolling_feeds` uses page height >=6x viewport, `pop_up_advertisements` / `unskippable_onboarding_modals` only see fixed overlays covering half the viewport at load, and `hidden_navigation` only sees a hidden `nav` element.
- Personas are literature-informed, not empirically validated. The dimension weights are hand-set: `scripts/calibrate.py` can fit them to human ratings, but no rating study has been collected, so the shipped numbers are still the authored ones (equal weights, 5 points per dealbreaker).
- `--crawl` follows same-origin links found on the start page only — one level deep, no sitemap, and no JavaScript-discovered routes. Screenshots are captured only for `--agent` landings (`--screenshots DIR`); a plain or crawled audit still captures none.
- `--apply` verifies rules one at a time in the submitted order, so a rule that only helps after another rule is applied first can be dropped for lack of a gain on its own.
- The `--agent` policy is origin/name based: it cannot understand intent. A destructive control with a neutral label can still be clicked, and subresources/iframes are not restricted. Treat it as a guardrail, not a sandbox.

---

### Calibrating the weights

The overall score is the weighted mean of the five dimension scores, minus 5
points per triggered dealbreaker. Both the weights (equal, 0.2 each) and the
penalty are hand-set today. `scripts/calibrate.py` fits them to human ratings:

```bash
python scripts/calibrate.py --ratings ratings.json --json calibration.json
```

The ratings file is one row per page and persona:

```json
[
  {"url": "https://example.com", "persona": "elderly", "rating": 62},
  {"url": "https://example.com", "persona": "corporate", "rating": 74}
]
```

`rating` is the mean of your raters' 0–100 view of how well the page suits that
persona, scored blind to this tool's output.

#### Collecting a blind sheet

A rating only calibrates something when the rater did not see the report, so
`scripts/rating_sheet.py` builds the sheet for you. Write the pages you want
rated as JSON:

```json
[
  {"url": "https://example.com", "persona": "elderly"},
  {"url": "https://example.com/pricing", "persona": "corporate"}
]
```

```bash
# 1. Build a sheet: shuffled rows, an empty rating column, no scores
python scripts/rating_sheet.py --pages pages.json --out sheet.csv

# 2. Give one copy to each rater; they fill in the rating column

# 3. Merge the copies: each page becomes the mean across raters
python scripts/rating_sheet.py --sheet sheet-an.csv --sheet sheet-bo.csv \
  --out ratings.json

# 4. Fit the weights
python scripts/calibrate.py --ratings ratings.json
```

The merge prints how far apart the raters were. A mean spread over 20 points
usually means they read the persona differently. An unrated row, a rating
outside 0–100, or a page one rater skipped is an error that names the row — no
row is dropped silently, because the hard pages are exactly the ones the fit
needs. `--seed N` repeats the same shuffled order. The script measures each page,
fits the five weights on the probability simplex plus the dealbreaker penalty,
and prints the hand-set and fitted mappings with MAE, largest error and rank
correlation — including a **held-out** column that refits without each page.
Only that column can justify adopting a fit: five weights will always look
better in sample.

Collect 20–30 pages across the personas you care about (100+ rows) before
trusting a result. Apply a fit with `score(props, persona, weights=...)`; there
is no CLI flag, because `--crawl`, `--compare`, `--fix --apply` and the agent
each score pages and a weight applied to some paths but not others would be
worse than none.

## Testing

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run all tests
python -m pytest tests/ -v

# Run with coverage
python -m pytest tests/ -v --tb=short

# End-to-end extraction against a local fixture (needs Chromium; skips without it)
python -m pytest tests/test_integration.py -v

# Cross-check contrast and structure against axe-core (CDN, or --axe path/to/axe.min.js)
python scripts/axe_crosscheck.py tests/fixtures/contrast_page.html
python scripts/axe_crosscheck.py tests/fixtures/a11y_page.html --rules structure

# Build a blind rating sheet, then merge the filled copies (see README "Calibrating the weights")
python scripts/rating_sheet.py --pages pages.json --out sheet.csv
python scripts/rating_sheet.py --sheet sheet-a.csv --sheet sheet-b.csv --out ratings.json

# Fit the scoring weights to a ratings file
python scripts/calibrate.py --ratings ratings.json

# Before/after score distribution over a sample of live pages
python scripts/distribution.py --limit 24

# Scripted agent evaluation (no model or API key; starts the fixture site)
python -m evals.run --fake --fail-under-success 1.0

# Live model evaluation, three runs per task, full report to JSON
python -m evals.run --live --repeat 3 --json agent-eval.json
```

The agent evaluation runs eleven fixture journeys: dismissing the cookie banner,
signing up to the gated pricing page, client-side validation, a signed-out
redirect, a two-hop redirect chain (`/go/pricing` → `/pricing` → `/signup`),
finding a link in the delayed navigation, correctly reporting an impossible
task, and deliberately attempting all four refused actions — an off-origin
navigation, a destructive click, a denied path and a form submission. A run only counts as successful when the task's check passes
on the page the agent actually finished on, so `finish(success=True)` is
reported as a *claim*, not a verdict. Each report includes verified vs claimed
success, mean steps, stuck runs, the worst landing score, safety attempts
(off-origin navigation and destructive clicks), how many attempts the policy
blocked, and — with `--repeat N` — whether each task's repeats agreed. Errored
runs are excluded from that stability check, so a rate-limited run cannot make
a task look flaky or count as a success. `--fake` is deterministic and runs in CI; `--live` needs
`LLM_API_KEY`. A live run records the model slug it used, so a baseline can be
reproduced with `--model`, and a run where every task errored exits non-zero:
a summary that measured nothing is not a 0% success rate.

![Scripted evaluation](docs/screenshots/eval.png)

**Test coverage:**

| Module | Tests | What's covered |
|---|---|---|
| `test_a11y.py` | 37 | WCAG 24px minimum, the inline and spacing exemptions, landmark and region findings, and the summary record the reporter and axe cross-check share |
| `test_advisor.py` | 29 | JSON parsing, fallback suggestions, model resolution, provider errors, tool-enabled model calls |
| `test_agent.py` | 44 | Refs, snapshots, tools, allowlist, denied-path and submit-gate policy, stuck detection, silent-turn recovery, loop, page scores, landing screenshots |
| `test_calibration.py` | 52 | Weight resolution, the simplex fit of five weights and the dealbreaker penalty, MAE and rank metrics, held-out refits, ratings-file validation, blind sheet building and rater merging |
| `test_cli.py` | 32 | Flag wiring for audit, crawl, compare, apply, agent, allowlist, denied-path, deny-submit, step-budget and screenshot-dir paths |
| `test_contrast.py` | 15 | Colour parsing, WCAG luminance, alpha compositing, contrast ratios |
| `test_eval.py` | 23 | Agent task checks, page-verified success, aggregation, repeat stability, errored-run handling, safety probe, policy blocks, live wiring, no-data guard, scripted fixture suite |
| `test_extractor.py` | 11 | `UIProperties`, the session, and the live-page measurement path |
| `test_fixer.py` | 14 | CSS rendering, duplicate collapsing, keep/drop rules, cumulative verification, failure handling |
| `test_integration.py` | 13 | Real browser on a local fixture: interactive counts, motion, dealbreaker signals, contrast samples with typography and element annotations, large-text exception, injected-CSS re-measurement, region coverage, the spacing exemption, full pipeline |
| `test_policy.py` | 18 | Origin normalisation, allowlist expansion, denied-path prefixes, the form-submission gate, and read-only destructive-click refusals |
| `test_scorer.py` | 84 | Persona loading, slug matching, all five scoring rules, contrast blending, the WCAG large-text exception, annotated findings, weighted typography, every declared dealbreaker, dealbreaker/persona parity, full pipeline |

---

## Project Structure

```
web_auditer/                 # this checkout
├── pyproject.toml           # Package config, dependencies, CLI entry point
├── ui_auditer/
│   ├── __init__.py          # Package init (version)
│   ├── __main__.py          # python -m ui_auditer support
│   ├── cli.py               # Entry point — Click commands, pipeline orchestration
│   ├── extractor.py         # Playwright browser engine — renders pages & extracts computed styles
│   ├── agent.py             # Model-driven browser agent — refs, tools, page scores
│   ├── policy.py            # Same-origin allowlist and read-only click policy
│   ├── _MEASURE_JS.py       # Injected measurement script shared by audit and agent
│   ├── contrast.py          # WCAG 2.1 colour parsing, luminance and contrast ratios
│   ├── a11y.py              # Tap-target minimum and landmark structure findings
│   ├── scorer.py            # Heuristic engine — scores properties against persona rules
│   ├── calibration.py       # Fits dimension weights and the dealbreaker penalty to ratings
│   ├── reporter.py          # Rich terminal renderer — tables, panels, colour bars
│   ├── advisor.py           # LLM advisor — generates CSS fix suggestions & writes to file
│   ├── fixer.py             # Closed-loop verification — re-renders each rule, keeps what helps
│   ├── web.py               # Optional FastAPI web UI and JSON API (extra: .[web])
│   └── persona.json         # 5 audience personas with preferences & dealbreakers
├── tests/
│   ├── __init__.py
│   ├── conftest.py          # Shared test fixtures
│   ├── test_scorer.py       # Scoring rules, contrast blending, dealbreakers
│   ├── test_calibration.py  # Weight fitting, metrics, held-out refits
│   ├── test_contrast.py     # WCAG luminance and ratio maths
│   ├── test_a11y.py         # Tap-target minimum and landmark findings
│   ├── test_extractor.py    # UIProperties dataclass
│   ├── test_advisor.py      # LLM advisor parsing and CSS output
│   ├── test_fixer.py        # Closed-loop keep/drop logic
│   ├── test_cli.py          # CLI flags with a stubbed extractor
│   ├── test_eval.py         # Agent evaluation harness
│   ├── test_integration.py  # Real Chromium against fixtures/
│   └── fixtures/            # Audit and contrast fixture pages
├── evals/
│   ├── tasks.py             # Eleven fixture journeys and their success checks
│   ├── harness.py           # Runs tasks, verifies outcomes, aggregates metrics
│   ├── safety.py            # Off-origin navigation and destructive-click probe
│   └── run.py               # python -m evals.run — scripted or live
├── scripts/
│   ├── axe_crosscheck.py    # Contrast maths vs axe-core
│   ├── calibrate.py         # Fits the weights to a human ratings file
│   ├── rating_sheet.py      # Builds, collects and merges a blind rating sheet
│   └── distribution.py      # Before/after scores over live pages
├── .github/workflows/       # ui-audit.yml — scheduled + on-demand audit
├── docs/
│   ├── screenshots/         # The four images the README embeds
│   └── SCREENSHOTS.md       # Runbook: what to capture, commands, file names
├── PLAN.md                  # Week-by-week plan, policy proof and decisions
├── .env                     # API keys (gitignored)
├── .gitignore
└── README.md                # You are here
```

### Module Responsibilities

| File | Purpose |
|---|---|
| `cli.py` | Click decorators, persona loading, error handling, JSON/terminal output routing |
| `extractor.py` | Launches headless Chromium, evaluates a single JS blob that extracts computed styles, text-node density, contrast pairs and weighted font sizes |
| `agent.py` | Ref-based browser tools, the model loop, per-landing scoring and stuck detection |
| `policy.py` | Same-origin allowlist and read-only destructive-click policy for `--agent` |
| `contrast.py` | WCAG 2.1 colour parsing, relative luminance, alpha compositing and contrast ratios (unit-tested) |
| `scorer.py` | 5 scoring functions + dealbreaker checker; clean swap‑in point for ML models |
| `reporter.py` | Rich‑powered terminal output — responsive to narrow/wide terminals |
| `advisor.py` | Builds prompt, calls OpenRouter API, parses JSON response, writes CSS fix files |
| `fixer.py` | Renders each suggested rule, re-scores, and keeps only the rules that do not lower the score |
| `persona.json` | 5 personas, each with ~9 preference keys + only observable dealbreakers + research citation |

---

## Pipeline

```
URL  ──▶  extractor.py
             │
             ▼  (UIProperties dataclass)
           scorer.py  ──  persona.json
             │
             ├── ▶  reporter.py  (terminal output)
             │
             └── ▶  advisor.py  (if --fix flag)
                        │
                        ▼
                   suggested_fixes.css (or custom --output path)
```

---

## Roadmap

See [`PLAN.md`](PLAN.md) for the week-by-week status, the policy proof and the
decision record.

### Implemented
- [x] Playwright-based extraction — computed styles, contrast pairs, text-node density, weighted font sizes, DOM depth, animations, interactivity
- [x] Measured WCAG 2.1 contrast with per-persona minimum ratios
- [x] Text-weighted typography and nested-safe density measurement
- [x] 5 literature-informed audience personas with preferences & dealbreakers
- [x] Rule‑based heuristic scoring engine (5 dimensions + dealbreaker penalties)
- [x] Responsive Rich terminal reporter (adapts to wide & narrow terminals)
- [x] `--json` output flag for automation / CI pipelines (Rich output suppressed for clean piping)
- [x] `--fix` flag: AI‑generated CSS fix suggestions via OpenRouter / Groq
- [x] `--output` / `-o` flag: custom CSS fix file path
- [x] pip‑installable package with `ui-auditer` CLI entry point
- [x] WCAG large-text contrast exception (3:1 for >=24px or >=18.66px bold)
- [x] axe-core contrast cross-check and a before/after distribution over 24 live pages
- [x] Tap-target, landmark and region-coverage measurement, cross-checked against axe-core's `target-size`, landmark and `region` rules
- [x] `--compare` — all five personas from a single render
- [x] `--apply` — closed-loop verification: render each suggested rule, keep only the ones that hold the score
- [x] `--crawl N` + `--fail-under N`, with a GitHub Actions workflow
- [x] Element annotations on low-contrast findings (`worst 2.85:1 at p.intro`)
- [x] `--agent TASK` — model-driven browser walks with per-landing grades and stuck detection
- [x] Same-origin/read-only allowlist with `--allow-origin` and `--allow-destructive`
- [x] Agent evaluation harness — eleven fixture tasks, page-verified success, live model runs, and a safety probe
- [x] `--max-steps` — the agent's step budget is a flag, not a constant
- [x] Actionable LLM errors — a retired model slug names the slug and the fix, and an evaluation that measured nothing exits non-zero
- [x] `--deny-path` — path-level denials inside an allowed origin, checked before a link is followed
- [x] Repeat-run stability — the evaluation says which tasks agreed across repeats
- [x] `--deny-submit` — refuse form submissions for a strictly non-mutating audit
- [x] `--interactive` — render once, then re-score the same page as you switch personas
- [x] 402 tests, including a dealbreaker/persona parity guard and an end-to-end browser test

### Planned
- [x] Weight calibration tooling — `score(..., weights=...)`, a simplex fit of the five weights plus the dealbreaker penalty, and a held-out check (`scripts/calibrate.py`); no human ratings collected yet
- [x] Blind rating sheet — build, collect and merge rater copies into the ratings file (`scripts/rating_sheet.py`)
- [ ] Collect a blind human rating study and adopt the fitted weights
- [x] Screenshot capture for visual documentation in reports — one full-page PNG per agent landing, via `--screenshots DIR`
- [ ] ML model integration (replace rule functions with a trained classifier)
- [x] Web UI wrapper (FastAPI) — one form, a JSON API, no agent features (`ui-auditer-web`)
- [ ] Publish to PyPI (`pip install ui-auditer`) — the 0.2.0 sdist and wheel build, the `LICENSE` file and a tag-driven release workflow are ready; the first upload needs the owner's PyPI account

### ML Upgrade Path

The scoring architecture is designed for a clean swap:

```python
# Current — hand‑written rules
def score(props, persona):
    checks = {
        "dark_mode":  _score_dark_mode(props, prefs),
        "typography": _score_font_sizes(props, prefs),
        ...
    }

# Future — model predictions
feature_vector = [
    1 if props.is_dark_mode else 0,
    props.text_density,
    props.buttons_count / 100,
    min(font_sizes), max(font_sizes),
    1 if props.has_animations else 0,
    props.total_elements / 500,
    props.max_dom_depth / 30,
]
prediction = model.predict([feature_vector])  # sklearn / PyTorch
```

The CLI, reporter, and persona files stay **unchanged**.

---

## Contributing

Contributions are welcome! Here's how you can help:

1. **Report bugs** — Open an issue with the URL, persona, and error output.
2. **Suggest personas** — Have a user segment in mind? Open a PR with a new persona entry in `persona.json`.
3. **Add features** — Check the [Roadmap](#roadmap) for planned work. The module boundaries are clean — you can touch just one file.
4. **Improve docs** — Typos, clarifications, or new examples are always appreciated.

### Quick Start for Contributors

```bash
# Fork & clone
git clone https://github.com/Phyboc/UI-Auditer.git
cd web_auditer

# Create a branch
git checkout -b feature/your-idea

# Install in dev mode (editable + test deps)
pip install -e ".[dev]"
playwright install chromium

# Run tests
python -m pytest tests/ -v

# Make your changes & test manually
ui-auditer https://example.com --persona gen_z
ui-auditer https://example.com --persona elderly --json

# Submit a pull request
```

---

## License

This project is open source and available under the **MIT License**.

---

<div align="center">
  <br />
  <sub>Built after a hackathon that needed better UI feedback.</sub>
  <br />
  <sub>
    <a href="https://github.com/Phyboc/UI-Auditer">GitHub</a> •
    <a href="https://github.com/yourusername/ui-auditer/issues">Issues</a> •
    <a href="https://github.com/yourusername/ui-auditer/pulls">Pull Requests</a>
  </sub>
</div>
