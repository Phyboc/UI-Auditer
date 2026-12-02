#!/usr/bin/env python3
"""Fit the heuristic weights to human ratings of the same pages.

The overall score is the weighted mean of five dimension scores, minus 5 points
per triggered dealbreaker. This script measures each rated page, fits one weight
per dimension and the dealbreaker penalty, and reports whether the fit beats the
hand-set numbers — in sample and, more importantly, held out one page at a time.

Ratings file (JSON, one row per page and persona)::

    [
      {"url": "https://example.com", "persona": "elderly", "rating": 62},
      {"url": "https://example.com", "persona": "corporate", "rating": 74}
    ]

``rating`` is the mean of your raters' 0–100 score for how well that page suits
that persona. Raters should score blind to the tool's own output: a rating
produced by reading this report cannot calibrate anything.

Collect 20–30 pages across the personas you care about (100+ rows) before
trusting a fit. Five weights fitted to a dozen rows will always look better in
sample than equal weights, which is why the held-out column exists. Pages that
trigger dealbreakers are kept: the penalty is fitted alongside the weights,
because those pages are exactly the ones a study should include.

Nothing here invents ratings. Without a file the script exits with a usage
error.

Usage::

    python scripts/calibrate.py --ratings ratings.json
    python scripts/calibrate.py --ratings ratings.json --json calibration.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui_auditer.calibration import (  # noqa: E402
    evaluate,
    features_from_breakdown,
    leave_one_out,
    simplex_fit,
)
from ui_auditer.extractor import Session  # noqa: E402
from ui_auditer.scorer import (  # noqa: E402
    DEFAULT_WEIGHTS,
    DIMENSIONS,
    find_persona,
    load_all_personas,
    resolve_weights,
    score,
)

HAND_SET_PENALTY = 5.0  # scorer.score() docks this per triggered dealbreaker


def load_ratings(path: Path) -> list[dict]:
    """Read and validate the ratings file."""
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"No ratings file at {path}") from None
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{path} is not valid JSON: {exc}") from None

    if isinstance(rows, dict):
        rows = rows.get("ratings", [])
    if not isinstance(rows, list) or not rows:
        raise SystemExit(f"{path} must hold a non-empty list of ratings.")

    clean = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise SystemExit(f"Row {index} is not an object.")
        for field in ("url", "persona", "rating"):
            if field not in row:
                raise SystemExit(f"Row {index} is missing '{field}'.")
        try:
            rating = float(row["rating"])
        except (TypeError, ValueError):
            raise SystemExit(f"Row {index} has a non-numeric rating.") from None
        if not 0 <= rating <= 100:
            raise SystemExit(f"Row {index} rating {rating:g} is outside 0–100.")
        clean.append({"url": str(row["url"]), "persona": str(row["persona"]), "rating": rating})
    return clean


def collect(rows: list[dict], timeout: int) -> tuple[list[list[float]], list[float], list[int]]:
    """Measure every rated page once and turn its breakdown into features."""
    personas = load_all_personas()
    features: list[list[float]] = []
    ratings: list[float] = []
    dealbreakers: list[int] = []

    with Session(timeout) as session:
        measured: dict[str, object] = {}
        for index, row in enumerate(rows, start=1):
            print(f"  [{index}/{len(rows)}] {row['url']}", end="\r", flush=True)
            props = measured.get(row["url"])
            if props is None:
                props = session.measure(row["url"], timeout=timeout)
                measured[row["url"]] = props
            try:
                persona = find_persona(personas, row["persona"])
            except ValueError as exc:
                raise SystemExit(str(exc)) from None
            result = score(props, persona)
            features.append(features_from_breakdown(result["breakdown"]))
            ratings.append(row["rating"])
            dealbreakers.append(len(result["dealbreakers_triggered"]))

    print()
    return features, ratings, dealbreakers


def report(
    features: list[list[float]], ratings: list[float], dealbreakers: list[int]
) -> dict:
    """Print and return the hand-set-vs-fitted comparison."""
    equal = list(resolve_weights(DEFAULT_WEIGHTS).values())
    fitted, penalty = simplex_fit(features, ratings, dealbreakers)

    equal_scores = evaluate(equal, features, ratings, HAND_SET_PENALTY, dealbreakers)
    fitted_scores = evaluate(fitted, features, ratings, penalty, dealbreakers)
    held_out = leave_one_out(features, ratings, dealbreakers)

    print(f"\nRatings used: {len(ratings)}")
    flagged = sum(1 for count in dealbreakers if count)
    print(f"Pages with a triggered dealbreaker: {flagged} (kept: the penalty is fitted)")
    if len(ratings) < 5 * len(DIMENSIONS):
        print("warning: fewer than five ratings per weight — treat this fit as "
              "indicative only.")

    print(f"\n{'dimension':<16}{'hand-set':>10}{'fitted':>9}")
    for key, weight in zip(DIMENSIONS, fitted):
        print(f"{key:<16}{1.0 / len(DIMENSIONS):>10.2f}{weight:>9.2f}")
    print(f"{'dealbreaker':<16}{HAND_SET_PENALTY:>10.1f}{penalty:>9.1f}   points per trigger")

    print(f"\n{'':<18}{'MAE':>8}{'max':>8}{'rho':>8}")
    for label, metrics in (("hand-set", equal_scores), ("fitted", fitted_scores)):
        rho = "—" if metrics["spearman"] is None else f"{metrics['spearman']:.2f}"
        print(f"{label:<18}{metrics['mae']:>8.1f}{metrics['max_error']:>8.1f}{rho:>8}")
    rho = "—" if held_out["spearman"] is None else f"{held_out['spearman']:.2f}"
    print(f"{'fitted (held out)':<18}{held_out['mae']:>8.1f}{held_out['max_error']:>8.1f}{rho:>8}")

    beats = held_out["mae"] < equal_scores["mae"]
    print(
        "\nThe fit beats the hand-set weights on pages it never saw."
        if beats
        else "\nThe fit does not beat the hand-set weights out of sample: do not adopt it."
    )

    return {
        "ratings": len(ratings),
        "weights": {key: round(weight, 4) for key, weight in zip(DIMENSIONS, fitted)},
        "penalty": round(penalty, 3),
        "hand_set": {
            "weights": {key: round(weight, 4) for key, weight in zip(DIMENSIONS, equal)},
            "penalty": HAND_SET_PENALTY,
            "metrics": equal_scores,
        },
        "fitted": {"metrics": fitted_scores},
        "held_out": held_out,
        "beats_hand_set_out_of_sample": beats,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ratings", required=True, metavar="PATH",
                        help="JSON file of {url, persona, rating} rows.")
    parser.add_argument("--timeout", type=int, default=25000, help="Page load timeout in ms.")
    parser.add_argument("--json", dest="json_out", default=None, metavar="PATH",
                        help="Write the fitted weights and metrics here.")
    args = parser.parse_args()

    rows = load_ratings(Path(args.ratings))
    features, ratings, dealbreakers = collect(rows, args.timeout)
    if len(ratings) < len(DIMENSIONS):
        raise SystemExit(
            f"Only {len(ratings)} usable rating(s) for {len(DIMENSIONS)} weights. "
            "Collect at least one rating per dimension."
        )

    result = report(features, ratings, dealbreakers)
    resolve_weights(result["weights"])  # the mapping must be applicable as-is

    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8"
        )
        print(f"\nWrote {args.json_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
