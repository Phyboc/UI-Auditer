 # Screenshots

The README links four images. This file is the runbook for producing them:
what to run, what the frame must contain, and where the file goes.

Two ways to get the same images:

| Method | Command | Notes |
|---|---|---|
| **Regenerate** | `python scripts/docs_screenshots.py` | Automated: starts the fixture site, renders the terminal in-process, writes all four files. Needs Chromium, no API key. |
| **Capture by hand** | the commands below | Take it yourself in a terminal; use this when the automated render drifts or you want a real session. |

The automated script is the source of truth for layout (120 columns, dark
theme, `animations="disabled"`), so a hand capture that matches those
settings is interchangeable with it.

---

## 1. Setup

```bash
python -m venv .venv
source .venv/Scripts/activate        # Windows (Git Bash)
pip install -e ".[dev]"
playwright install chromium

# the fixture site the shots use (leave running in its own terminal)
python tests/fixtures/site/server.py --port 8765
```

Terminal for the captures:

- **120 columns** — narrower wraps the tables, wider leaves dead space.
- **Dark theme** — the report's colour bars are tuned for it.
- **No shell prompt, no path, no `.env` contents** in frame.
- Font size large enough that the image is readable at 1400–1600 px wide.

Every shot is of `http://127.0.0.1:8765`, the bundled fixture site, so no
third-party page or private URL appears in the docs.

---

## 2. The four shots

Save each one with the **exact** filename below. All four live in
`docs/screenshots/`.

### `docs/screenshots/audit-report.png`

```bash
ui-auditer http://127.0.0.1:8765 --persona elderly
```

The frame must show:

- the page title and the overall score + letter grade panel;
- the five-row dimension table with score bars;
- the finding rows **Tap targets** (`6 measured, 2 under 24px (4 inline-exempt)`)
  and **Landmarks**, so the a11y section is documented visually;
- at least one recommendation line.

### `docs/screenshots/compare.png`

```bash
ui-auditer http://127.0.0.1:8765 --compare
```

The frame must show all five personas in one table (Gen-Z, Elderly, Corporate,
Minimalist, Neurodivergent) with their scores and grades.

### `docs/screenshots/agent-run.png`

```bash
ui-auditer http://127.0.0.1:8765 --persona elderly \
  --agent "Dismiss the cookie banner, sign up with agent@example.com / secret1, and reach pricing."
```

The frame must show:

- the per-step action list;
- the pages the agent landed on, with their scores;
- the final verdict line (finished, not stuck).

This shot needs `LLM_API_KEY`. If the free tier answers `429`, the automated
script's `ScriptedLLM` version of the same run is the offline substitute, and
is what the committed image currently shows. The frame itself carries no
"scripted" label, so replace it with a live capture once one completes.

### `docs/screenshots/eval.png`

```bash
python -m evals.run --fake --fail-under-success 1.0
```

The frame must show the summary counts: tasks verified, mean steps, safety
attempts, and policy blocks. No API key needed.

---

## 3. Capture rules

- Crop the window chrome: terminal tab bar, title bar and scrollbar out.
- Width 1400–1600 px; keep each file **under 300 KB** (PNG).
- Redact anything local: home directory in a traceback, `.env` values, tokens.
- Keep the deterministic settings above, so a re-shot is a diff of the page,
  not of the theme.

Verify the result:

```bash
ls -la docs/screenshots/*.png
```

Four files, each a few hundred KB.

---

## 4. Wiring them into the README

The images are referenced only after they exist:

```markdown
![Audit report](docs/screenshots/audit-report.png)
![Five-persona comparison](docs/screenshots/compare.png)
![Agent run](docs/screenshots/agent-run.png)
![Scripted evaluation](docs/screenshots/eval.png)
```

Placement: `audit-report.png` under **Basic Audit**, `compare.png` under
**Personas**, `agent-run.png` under **Agent-Driven Audit**, `eval.png` under
**Testing**.

To re-render everything after a reporter change:

```bash
python scripts/docs_screenshots.py --out docs/screenshots
```

Options: `--width` (default 120), `--scale` (default 2), `--timeout` (ms).
