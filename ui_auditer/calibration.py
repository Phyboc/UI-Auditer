"""Fit the heuristic weights to human ratings.

The overall score is a weighted mean of the five dimension scores, minus a fixed
5 points per triggered dealbreaker. Today every dimension has weight 1. This
module fits those weights — and the dealbreaker penalty alongside them — to
ratings people gave the same pages, then reports whether the fit gets closer to
human judgement than the hand-set numbers do.

The fit is a least-squares problem with two blocks: the dimension weights live
on the probability simplex (non-negative, summing to 1) and the dealbreaker
penalty is a single non-negative number. It runs a fixed number of
projected-gradient steps in plain Python, so the same ratings file always
produces the same result. Nothing here invents ratings: the numbers are only as
good as the study behind them.

The penalty is fitted rather than the offending rows being dropped, because
dealbreakers fire on exactly the pages a rating study should include — the ones
people found hard to use. Dropping them biases the fit towards clean pages.
"""

from __future__ import annotations

from .scorer import DIMENSIONS

DEFAULT_ITERATIONS = 4000


def _unit(value) -> float:
    """A 0–100 score or rating as a 0–1 unit value, clamped."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, number / 100.0))


def _unit_or_fraction(value) -> float:
    """Feature values may already be 0–1 fractions or 0–100 scores."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number <= 1.0:
        return max(0.0, min(1.0, number))
    return _unit(number)


def features_from_breakdown(breakdown: dict) -> list[float]:
    """The dimension scores as 0–1 features, in ``DIMENSIONS`` order."""
    return [_unit((breakdown or {}).get(key, 0)) for key in DIMENSIONS]


def predict(
    weights: list[float],
    features: list[float],
    penalty: float = 0.0,
    dealbreakers: int = 0,
) -> float:
    """The predicted score as a 0–1 value: weighted mean minus the penalty.

    Weights are normalised here, so an unnormalised mapping (all ones, say)
    cannot silently scale every prediction by its sum.
    """
    total = sum(weights)
    base = (
        sum(weight * value for weight, value in zip(weights, features)) / total
        if total else 0.0
    )
    return base - (penalty / 100.0) * dealbreakers


def _project_simplex(values: list[float]) -> list[float]:
    """Nearest point on the simplex (non-negative, sums to 1).

    Sort-based projection: rho is the largest index whose shifted value stays
    positive, and theta is the shift that makes the sum exactly 1.
    """
    ordered = sorted(values, reverse=True)
    cumulative = 0.0
    rho = 0
    theta = 0.0
    for index, value in enumerate(ordered, start=1):
        cumulative += value
        candidate = (cumulative - 1.0) / index
        if value - candidate > 0:
            rho, theta = index, candidate
    if rho == 0:  # every value negative; fall back to uniform
        return [1.0 / len(values)] * len(values)
    return [max(0.0, value - theta) for value in values]


def _prepare(features, ratings, dealbreakers):
    rows = [[_unit_or_fraction(value) for value in row] for row in features]
    targets = [_unit(rating) for rating in ratings]
    penalties = [float(count) for count in (dealbreakers or [0] * len(rows))]

    if not rows or len(rows) != len(targets):
        raise ValueError(
            "features and ratings must be non-empty and the same length "
            f"(got {len(rows)} and {len(targets)})"
        )
    if len(penalties) != len(rows):
        raise ValueError("dealbreakers must have one count per feature row")
    if any(len(row) != len(rows[0]) for row in rows):
        raise ValueError("every feature row must have the same length")
    if not rows[0]:
        raise ValueError("feature rows must not be empty")
    if any(count < 0 for count in penalties):
        raise ValueError("dealbreaker counts must be non-negative")
    return rows, targets, penalties


def simplex_fit(
    features: list[list[float]],
    ratings: list[float],
    dealbreakers: list[int] | None = None,
    iterations: int = DEFAULT_ITERATIONS,
) -> tuple[list[float], float]:
    """Fit dimension weights on the simplex and a non-negative penalty.

    ``features`` are per-row dimension scores (0–1 or 0–100, both accepted),
    ``ratings`` the matching human scores out of 100, and ``dealbreakers`` how
    many dealbreakers each page triggered. The objective is the mean squared
    error of the predicted score; the step size is the reciprocal of a Lipschitz
    bound over both blocks, so there is nothing to tune.

    Returns ``(weights, penalty)`` where ``penalty`` is in rating points per
    triggered dealbreaker.
    """
    rows, targets, penalties = _prepare(features, ratings, dealbreakers)
    count = len(rows)
    width = len(rows[0])

    weights = [1.0 / width] * width
    # The penalty is fitted as a fraction of 100, on the same scale as the
    # features. Fitting it in rating points directly made its gradient 100x
    # smaller than the weights' and it barely moved in a few thousand steps.
    penalty = 0.0
    energy = sum(value * value for row in rows for value in row) or 1.0
    energy += sum(value * value for value in penalties)
    step = count / (2.0 * energy)

    for _ in range(max(0, iterations)):
        residual = [
            sum(weight * value for weight, value in zip(weights, row))
            - penalty * flagged
            - target
            for row, flagged, target in zip(rows, penalties, targets)
        ]
        gradient_w = [
            2.0 / count * sum(residual[i] * rows[i][k] for i in range(count))
            for k in range(width)
        ]
        gradient_p = 2.0 / count * sum(
            -residual[i] * penalties[i] for i in range(count)
        )
        weights = _project_simplex([w - step * g for w, g in zip(weights, gradient_w)])
        penalty = max(0.0, penalty - step * gradient_p)

    return weights, penalty * 100.0


def mae(
    weights: list[float],
    features: list[list[float]],
    ratings: list[float],
    penalty: float = 0.0,
    dealbreakers: list[int] | None = None,
) -> float:
    """Mean absolute error, in rating points (0–100)."""
    if not features:
        return 0.0
    counts = list(dealbreakers or [0] * len(features))
    errors = [
        abs(
            predict(weights, [_unit_or_fraction(v) for v in row], penalty, flagged) * 100
            - float(rating)
        )
        for row, flagged, rating in zip(features, counts, ratings)
    ]
    return sum(errors) / len(errors)


def max_error(
    weights: list[float],
    features: list[list[float]],
    ratings: list[float],
    penalty: float = 0.0,
    dealbreakers: list[int] | None = None,
) -> float:
    """Largest absolute error, in rating points (0–100)."""
    if not features:
        return 0.0
    counts = list(dealbreakers or [0] * len(features))
    return max(
        abs(
            predict(weights, [_unit_or_fraction(v) for v in row], penalty, flagged) * 100
            - float(rating)
        )
        for row, flagged, rating in zip(features, counts, ratings)
    )


def _ranks(values: list[float]) -> list[float]:
    """Competition ranking with ties averaged (needed for Spearman)."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    index = 0
    while index < len(order):
        end = index
        while end + 1 < len(order) and values[order[end + 1]] == values[order[index]]:
            end += 1
        shared = (index + end) / 2.0 + 1
        for position in range(index, end + 1):
            ranks[order[position]] = shared
        index = end + 1
    return ranks


def spearman(predicted: list[float], actual: list[float]) -> float | None:
    """Rank correlation, or ``None`` when either side is constant or too short."""
    if len(predicted) != len(actual) or len(predicted) < 2:
        return None
    left, right = _ranks(predicted), _ranks(actual)
    count = len(left)
    mean_left, mean_right = sum(left) / count, sum(right) / count
    numerator = sum((x - mean_left) * (y - mean_right) for x, y in zip(left, right))
    left_spread = sum((x - mean_left) ** 2 for x in left)
    right_spread = sum((y - mean_right) ** 2 for y in right)
    denominator = (left_spread * right_spread) ** 0.5
    if denominator == 0:
        return None
    return numerator / denominator


def evaluate(
    weights: list[float],
    features: list[list[float]],
    ratings: list[float],
    penalty: float = 0.0,
    dealbreakers: list[int] | None = None,
) -> dict:
    """MAE, largest error and rank correlation for one weight/penalty pair."""
    counts = list(dealbreakers or [0] * len(features))
    predicted = [
        predict(weights, [_unit_or_fraction(v) for v in row], penalty, flagged) * 100
        for row, flagged in zip(features, counts)
    ]
    return {
        "rows": len(features),
        "mae": mae(weights, features, ratings, penalty, counts),
        "max_error": max_error(weights, features, ratings, penalty, counts),
        "spearman": spearman(predicted, [float(r) for r in ratings]),
    }


def leave_one_out(
    features: list[list[float]],
    ratings: list[float],
    dealbreakers: list[int] | None = None,
    iterations: int = 1000,
) -> dict:
    """Refit without each row and score it: the honest version of a fit.

    A fitted weight vector always beats the hand-set one in sample; this says
    whether it still does on pages it was not fitted to.
    """
    count = len(features)
    if count < 3:
        return {"rows": count, "mae": 0.0, "max_error": 0.0, "spearman": None}
    counts = list(dealbreakers or [0] * count)
    errors: list[float] = []
    predicted: list[float] = []
    for held_out in range(count):
        keep = [i for i in range(count) if i != held_out]
        weights, penalty = simplex_fit(
            [features[i] for i in keep],
            [ratings[i] for i in keep],
            [counts[i] for i in keep],
            iterations=iterations,
        )
        value = predict(
            weights, [_unit_or_fraction(v) for v in features[held_out]],
            penalty, counts[held_out],
        ) * 100
        predicted.append(value)
        errors.append(abs(value - float(ratings[held_out])))
    return {
        "rows": count,
        "mae": sum(errors) / count,
        "max_error": max(errors),
        "spearman": spearman(predicted, [float(r) for r in ratings]),
    }
