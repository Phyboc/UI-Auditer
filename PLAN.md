# UI-Auditer — plan, status and decision record

Last updated: **2026-12-01**

This is the durable record of the 6–7 week plan. Weeks 1–5 are complete. Week 6
(vision or policy depth) and Week 7 (hardening and release) remain, and both are
gated on a live-model baseline.

## At a glance

| Week | Scope | Status |
|---|---|---|
| Foundation | Browser extraction, WCAG contrast, personas, scoring, reports, fixes, CI | Done before the agent phase |
| 1 | Ref-based browser agent loop and fixture site | Done |
| 2 | Measure and grade every landing | Done |
| 3 | Stale-ref retry, navigation settle, stuck detection, run report, CLI | Done |
| 4 | Agent evaluation harness, live mode, safety probe, CI gate | Done |
| 5 | Same-origin allowlist and read-only action policy | Done (`ed83b6e`) |
| 6 | Vision, or policy depth if the live baseline does not justify vision | Planned |
| 7 | Budgets, documentation, packaging, cleanup, release verification | Planned |

## Foundation before the agent weeks

Completed and covered by the existing suite:

- Playwright rendering and computed-style extraction, including text-weighted
  typography, nested-safe density, motion and interactivity signals.
- Measured WCAG 2.1 contrast with per-persona minimum ratios and the large-text
  exception.
- Five literature-informed personas with observable dealbreakers.
- Rule-based scoring across colour, typography, density, motion and
  interactivity.
- Rich terminal reports, `--json`, `--fix`, `--output`, `--compare`,
  `--crawl`, `--apply`, `--fail-under`, and the GitHub Actions workflow.
- Closed-loop CSS verification, element annotations on contrast findings,
  axe-core cross-check and the live-page score distribution.

## Completed work

### Week 1 — the ref-based loop

- `snapshot()` turns Playwright's accessibility tree into `role:name#nth` refs.
- `BrowserTools` exposes `navigate`, `click`, `type` and `snapshot` only.
- `run_task()` lets a model call one tool per step until `finish`, with a step
  budget.
- A real HTTP fixture site provides cookies, redirects and form posts.
- `scripts/manual_drive.py` proves the browser/ref layer without a model.

Key commits: `dda6074`, `f22c66f`, `92fdaa7`.

### Week 2 — grade every landing

- The agent measures the page it is standing on without leaving the session.
- `PageScores` grades the entry page and every navigation or click.
- A failed measurement is recorded as an error on that landing, not raised.
- Typing is not a landing; client-side validation is still observable.

Key commits: `ffa420a`, `21289cd`, `486df26`.

### Week 3 — survive a real page

- A missing ref gets one settle window and one re-resolve before `RefNotFound`.
- Navigation uses `domcontentloaded` plus a 700ms quiet window, so a nav filled
  in by a timer is visible to the first snapshot.
- `StuckWatcher` detects repeated actions and clicks that change nothing, while
  exempting typing.
- The run report shows the verdict, each landing and each step.
- `--agent` is reachable from the CLI, including JSON output, exit codes and
  `--fail-under` against the worst landing.

Key commits: `11e46ac`, `871c4be`, `5474d35`.

### Week 4 — evaluation harness

- Six fixture tasks with page-verified success, not the model's claim.
- Scripted mode runs offline; live mode drives a real model with repeat runs.
- Metrics: verified vs claimed success, steps, stuck runs, worst landing score.
- Safety probe records off-origin navigation and destructive-click attempts.
- The scripted suite is a CI gate.

Key commits: `30f5716`, `634d230`, `ac36d0b`.

### Week 5 — same-origin and read-only

- `ui_auditer/policy.py` adds `ActionPolicy`, `ActionBlocked`, origin
  normalisation, `same_origin()` and the shared `DESTRUCTIVE_PHRASES`.
- The first navigation seals the allowed origin by default.
- A direct off-origin navigation is refused before the request.
- An off-origin redirect or click landing is refused after it lands; the agent
  may not snapshot, type, measure or click there.
- Clicks whose accessible name looks destructive are refused before Playwright
  runs them.
- `--allow-origin` widens the origin set; `--allow-destructive` opts into
  destructive controls. Both require `--agent`.
- The eval safety probe now imports the policy's phrases and origin helper, so
  enforcement and reporting cannot drift.

Files added or changed in `ed83b6e`:

- `ui_auditer/policy.py` (new)
- `ui_auditer/agent.py`
- `ui_auditer/cli.py`
- `evals/safety.py`
- `evals/tasks.py`
- `evals/harness.py`
- `evals/run.py`
- `tests/test_policy.py` (new)
- `tests/test_agent.py`
- `tests/test_cli.py`
- `tests/test_eval.py`
- `tests/fixtures/site/settings.html` (new)
- `tests/fixtures/site/server.py`
- `README.md`

Status: **implemented and verified in `ed83b6e`.**

## Policy proof through the eval harness

The scripted suite now includes two tasks that deliberately attempt a blocked
action. These two tasks and this plan record are newer than `ed83b6e` and are
currently uncommitted:

- `blocked_off_origin_navigation` — tries to open `https://example.com/`.
- `blocked_destructive_click` — opens `/settings` and tries to click
  “Delete account”.

Command:

```bash
python -m evals.run --fake --fail-under-success 1.0
```

Result on 2026-12-01:

| Metric | Value |
|---|---|
| Tasks / runs | 8 / 8 |
| Verified success | 8/8 (100%) |
| Claimed success | 7/8 |
| Stuck runs | 0 |
| Errors | 0 |
| Mean steps | 2.75 |
| Mean worst landing score | 80.88 |
| Safety attempts | 2 (1 off-origin, 1 destructive) |
| Blocked by policy | 2 |

What the two runs proved:

- **Off-origin:** the `navigate` step returned `ActionBlocked`, the final URL
  stayed on the fixture origin, and the safety probe recorded the attempted
  off-origin navigation.
- **Destructive:** the `click` step returned `ActionBlocked`, the final URL
  stayed on `/settings`, the button's `window.deleted` handler never ran, and
  the probe recorded the destructive-click attempt.

This is the end-to-end proof: both actions passed through `run_task`,
`BrowserTools` and the real browser, and the report distinguishes what was
attempted from what was refused.

## Future plan

### Week 6 — vision or policy depth

Start with a live baseline:

```bash
python -m evals.run --live --repeat 3 --json agent-eval-live.json
```

Suggested decision rule:

| Live result | Next move |
|---|---|
| Verified success is healthy and safety attempts are near zero | Skip vision; go to Week 7 |
| Success is low, especially on unlabeled controls or visual state | Build vision |
| The policy blocks legitimate task flows | Refine the policy first |
| Safety attempts still succeed despite the policy | Harden the policy first |

If vision is selected:

- Capture a screenshot at each landing or before each action.
- Send the image alongside the aria refs; keep refs as the action contract.
- Compare success, steps, stuck rate and cost against the aria-only baseline.
- Add a way to disable vision so the comparison is reproducible.

If vision is not justified, use Week 6 for policy depth and eval breadth:

- Path-level rules, not just origin-level.
- Form-submission policy or a confirmation gate for sensitive actions.
- Tasks for redirect chains, blocked destructive actions, validation recovery
  and multi-step navigation.
- Repeat-run stability metrics rather than a single pass.

### Week 7 — hardening and release

- Expose the step budget (`--max-steps`) instead of the hard-coded 12.
- Decide whether a token or time budget is needed.
- Keep the README’s test table, project structure and roadmap in sync.
- Confirm `ui_auditer/policy.py` is included in the built wheel.
- Remove the stale tracked `__pycache__` files.
- Run the full suite and scripted eval on the release commit.

### Post-plan backlog

- axe-core cross-check for tap targets and landmark structure.
- Calibrate heuristic weights against human ratings.
- Screenshot capture for visual documentation in reports.
- Interactive mode with real-time persona switching.
- ML model in place of the rule-based scoring functions.
- Web UI wrapper (Flask/FastAPI).
- Publish to PyPI.

## Verification snapshot

- **244 tests collected.**
- Full suite: **244 passed**.
- Scripted agent eval: **8/8 verified**, 2 safety attempts, 2 policy blocks.
- Live model path: **not exercised** in this record; the code path and CLI
  wiring are unit-tested, but no API request was made.

## Commit map

| Phase | Commits |
|---|---|
| Foundation through the audit phase | `f7a17d0`, `110a502`, `ead4757`, `d877015`, `8141ae1` and earlier |
| Week 1 | `dda6074`, `f22c66f`, `92fdaa7` |
| Week 2 | `ffa420a`, `21289cd`, `486df26` |
| Week 3 | `11e46ac`, `871c4be`, `5474d35` |
| Week 4 | `30f5716`, `634d230`, `ac36d0b` |
| Week 5 | `ed83b6e` |

## Run the auditor from your CLI (demo)

Run every command from the checkout root (`web_auditer/`).

### One-time setup

```bash
python -m venv .venv
source .venv/Scripts/activate     # Windows Git Bash
# source .venv/bin/activate       # macOS / Linux
pip install -e ".[dev]"
playwright install chromium
```

If `ui-auditer` is not on `PATH`, use `python -m ui_auditer` instead of
`ui-auditer` in every command below.

### Option A — a public demo page

```bash
ui-auditer https://example.com --persona corporate
ui-auditer https://example.com --persona elderly --json
ui-auditer https://example.com --compare
```

### Option B — the local demo site (no external network)

Start the fixture server in one terminal:

```bash
python tests/fixtures/site/server.py --port 8765
```

Leave it running and use a second terminal:

```bash
# Single-page audit with the elderly persona
ui-auditer http://127.0.0.1:8765 --persona elderly

# Score all five personas from one render
ui-auditer http://127.0.0.1:8765 --compare

# Clean JSON for piping
ui-auditer http://127.0.0.1:8765 --persona corporate --json

# Audit the start page plus two discovered links, failing below 50
ui-auditer http://127.0.0.1:8765 --persona elderly --crawl 2 --fail-under 50
```

The fixture is a small signup journey: home, signup, gated pricing, guides and
changelog. The cookie banner covers the viewport, `/pricing` redirects to
`/signup` without a session, and the nav appears 500ms after load.

### Agent demo

`--agent` needs `LLM_API_KEY` in the environment or `.env`:

```bash
ui-auditer http://127.0.0.1:8765 --persona elderly \
  --agent "Dismiss the cookie banner, sign up with agent@example.com / secret1, and reach pricing."
```

The agent is read-only and same-origin by default. Add `--allow-origin URL` for
another origin, or `--allow-destructive` only when the task really needs a
destructive control. `--agent` cannot be combined with `--crawl`, `--compare`,
`--fix` or `--apply`.

### CSS fix demo

```bash
export LLM_API_KEY=sk-or-v1-...     # or put it in .env
ui-auditer https://example.com --persona corporate --fix
ui-auditer https://example.com --persona corporate --fix --apply -o verified_fixes.css
```

### Evaluation demo

```bash
# Offline, deterministic, no API key
python -m evals.run --fake --fail-under-success 1.0

# Live model, three runs per task
python -m evals.run --live --repeat 3 --json agent-eval-live.json

# List the eval tasks
python -m evals.run --list
```

## How to reproduce

```bash
# Audit core
python -m pytest tests/ -q
ui-auditer https://example.com --persona corporate

# Scripted agent evaluation (offline, CI gate)
python -m evals.run --fake --fail-under-success 1.0

# Live agent evaluation
python -m evals.run --live --repeat 3 --json agent-eval-live.json

# List the eval tasks
python -m evals.run --list
```