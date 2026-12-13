"""Tests for ui_auditer.calibration — fitting weights to human ratings.

The fitter is checked against synthetic ratings generated from known weights and
a known dealbreaker penalty: if it cannot recover a mapping nobody guessed, it
cannot be trusted with a real study's.
"""

import pytest

from ui_auditer.calibration import (
    DIMENSIONS,
    build_sheet,
    evaluate,
    features_from_breakdown,
    leave_one_out,
    mae,
    merge_sheets,
    predict,
    ratings_from_sheet,
    simplex_fit,
    spearman,
)
from ui_auditer.scorer import DEFAULT_WEIGHTS, load_all_personas, resolve_weights, score
from ui_auditer.extractor import UIProperties


def rated_rows(true_weights, penalty=0.0, flags=(0, 0, 0, 0, 0, 0)):
    """Feature rows spanning the space, rated by a known weighting."""
    dims = list(DIMENSIONS)
    rows = []
    for high in range(len(dims)):
        features = [10.0] * len(dims)
        features[high] = 90.0
        rows.append(features)
    rows.append([50.0] * len(dims))
    ratings = [
        sum(w * f for w, f in zip(true_weights, row)) - penalty * flagged
        for row, flagged in zip(rows, flags)
    ]
    return rows, ratings, list(flags)


KNOWN = [0.4, 0.1, 0.2, 0.2, 0.1]


def random_rows(true_weights, penalty=0.0, rows=14, seed=0):
    """Rows whose features and dealbreaker counts vary independently.

    The structured design above cannot separate the penalty from the weights:
    six rows for six parameters leaves the split unidentified.
    """
    import random

    rng = random.Random(seed)
    features = [[rng.uniform(0, 100) for _ in DIMENSIONS] for _ in range(rows)]
    flags = [rng.randint(0, 3) for _ in range(rows)]
    ratings = [
        sum(w * f for w, f in zip(true_weights, row)) - penalty * flagged
        for row, flagged in zip(features, flags)
    ]
    return features, ratings, flags


class TestFeatures:
    def test_order_follows_dimensions(self):
        breakdown = {key: 50 for key in DIMENSIONS}
        assert features_from_breakdown(breakdown) == [0.5] * 5

    def test_scales_to_unit_and_clamps(self):
        breakdown = {"dark_mode": 100, "typography": 0, "visual_density": 250,
                     "animations": -10, "interactivity": "40"}
        assert features_from_breakdown(breakdown) == [1.0, 0.0, 1.0, 0.0, 0.4]

    def test_missing_dimensions_are_zero(self):
        assert features_from_breakdown({}) == [0.0] * len(DIMENSIONS)

    def test_predict_is_a_weighted_mean(self):
        assert predict([0.5, 0.5], [1.0, 0.0]) == pytest.approx(0.5)

    def test_predict_normalises_unnormalised_weights(self):
        assert predict([2.0, 2.0], [1.0, 0.0]) == pytest.approx(0.5)

    def test_predict_subtracts_the_penalty(self):
        assert predict([1.0, 0.0], [1.0, 0.0], penalty=5, dealbreakers=2) == pytest.approx(0.9)


class TestSimplexFit:
    def test_recovers_known_weights(self):
        rows, ratings, flags = rated_rows(KNOWN)
        fitted, penalty = simplex_fit(rows, ratings, flags)
        assert penalty == pytest.approx(0.0, abs=0.5)
        for got, want in zip(fitted, KNOWN):
            assert got == pytest.approx(want, abs=0.02)

    def test_recovers_a_known_penalty(self):
        """Dealbreaker rows are fitted, not dropped: exactly the pages that fire."""
        rows, ratings, flags = random_rows(KNOWN, penalty=7.0)
        fitted, penalty = simplex_fit(rows, ratings, flags)
        assert penalty == pytest.approx(7.0, abs=1.0)
        for got, want in zip(fitted, KNOWN):
            assert got == pytest.approx(want, abs=0.05)

    def test_weights_are_a_probability_simplex(self):
        rows, ratings, flags = rated_rows(KNOWN)
        fitted, _ = simplex_fit(rows, ratings, flags)
        assert sum(fitted) == pytest.approx(1.0)
        assert all(weight >= 0 for weight in fitted)

    def test_penalty_is_non_negative(self):
        rows, ratings, flags = random_rows(KNOWN, penalty=-4.0)
        _, penalty = simplex_fit(rows, ratings, flags)
        assert penalty >= 0

    def test_ignores_a_dimension_the_ratings_ignore(self):
        rows, ratings, flags = rated_rows([0.0, 0.5, 0.5, 0.0, 0.0])
        fitted, _ = simplex_fit(rows, ratings, flags)
        assert fitted[1] == pytest.approx(0.5, abs=0.03)
        assert fitted[2] == pytest.approx(0.5, abs=0.03)

    def test_beats_equal_weights_on_non_uniform_data(self):
        rows, ratings, flags = rated_rows(KNOWN)
        fitted, penalty = simplex_fit(rows, ratings, flags)
        assert mae(fitted, rows, ratings, penalty, flags) < mae(
            [0.2] * 5, rows, ratings
        )

    def test_equal_weights_stay_equal_when_data_is_uniform(self):
        rows, ratings, flags = rated_rows([0.2] * 5)
        fitted, _ = simplex_fit(rows, ratings, flags)
        assert fitted == pytest.approx([0.2] * 5, abs=0.02)

    def test_deterministic(self):
        rows, ratings, flags = rated_rows(KNOWN)
        assert simplex_fit(rows, ratings, flags) == simplex_fit(rows, ratings, flags)

    def test_empty_input_is_an_error(self):
        with pytest.raises(ValueError, match="non-empty"):
            simplex_fit([], [])

    def test_length_mismatch_is_an_error(self):
        with pytest.raises(ValueError, match="same length"):
            simplex_fit([[1.0, 0.0]], [50.0, 60.0])

    def test_ragged_rows_are_an_error(self):
        with pytest.raises(ValueError, match="same length"):
            simplex_fit([[1.0, 0.0], [0.5]], [50.0, 60.0])

    def test_dealbreaker_mismatch_is_an_error(self):
        with pytest.raises(ValueError, match="one count per feature row"):
            simplex_fit([[1.0, 0.0]], [50.0], [1, 2])

    def test_negative_dealbreaker_count_is_an_error(self):
        with pytest.raises(ValueError, match="non-negative"):
            simplex_fit([[1.0, 0.0]], [50.0], [-1])

    def test_zero_iterations_returns_the_uniform_start(self):
        rows, ratings, flags = rated_rows(KNOWN)
        fitted, penalty = simplex_fit(rows, ratings, flags, iterations=0)
        assert fitted == pytest.approx([0.2] * 5)
        assert penalty == 0.0


class TestMetrics:
    def test_mae_is_in_rating_points(self):
        rows = [[1.0, 0.0], [0.0, 1.0]]
        assert mae([0.5, 0.5], rows, [100.0, 0.0]) == pytest.approx(50.0)

    def test_mae_applies_the_penalty(self):
        rows = [[1.0, 0.0], [0.0, 1.0]]
        # Predictions 50 and 50, minus 5 each, against ratings 45 and 45.
        assert mae([0.5, 0.5], rows, [45.0, 45.0], penalty=5.0, dealbreakers=[1, 1]) == pytest.approx(0.0)

    def test_evaluate_reports_rows_and_correlation(self):
        rows, ratings, flags = rated_rows(KNOWN)
        metrics = evaluate([0.2] * 5, rows, ratings, 0.0, flags)
        assert metrics["rows"] == len(rows)
        assert metrics["mae"] > 0
        assert metrics["max_error"] >= metrics["mae"]

    def test_spearman_identical_is_one(self):
        assert spearman([1, 2, 3], [10, 20, 30]) == pytest.approx(1.0)

    def test_spearman_reversed_is_minus_one(self):
        assert spearman([1, 2, 3], [30, 20, 10]) == pytest.approx(-1.0)

    def test_spearman_handles_ties(self):
        value = spearman([10, 10, 20], [1, 2, 3])
        assert value is not None and 0 < value < 1

    def test_spearman_needs_variation(self):
        assert spearman([5, 5, 5], [1, 2, 3]) is None
        assert spearman([1], [1]) is None


class TestLeaveOneOut:
    def test_refits_and_scores_every_row(self):
        rows, ratings, flags = rated_rows(KNOWN)
        folded = leave_one_out(rows, ratings, flags)
        assert folded["rows"] == len(rows)
        assert folded["mae"] >= 0

    def test_too_few_rows(self):
        folded = leave_one_out([[1.0] * 5], [50.0])
        assert folded["rows"] == 1
        assert folded["spearman"] is None

    def test_holds_up_on_data_it_never_saw(self):
        rows, ratings, flags = rated_rows(KNOWN)
        folded = leave_one_out(rows, ratings, flags)
        assert folded["mae"] < mae([0.2] * 5, rows, ratings)


PAGES = [
    {"url": "https://example.com", "persona": "elderly"},
    {"url": "https://example.com", "persona": "corporate"},
    {"url": "https://example.com/pricing", "persona": "gen_z"},
]


def filled(sheet, rating=60.0):
    """The same sheet with a rating in every row."""
    return [dict(row, rating=str(rating)) for row in sheet]


class TestRatingSheet:
    def test_every_page_is_listed_once_and_unrated(self):
        sheet = build_sheet(PAGES, load_all_personas())
        assert len(sheet) == len(PAGES)
        assert all(row["rating"] == "" for row in sheet)
        assert {(row["url"], row["persona"]) for row in sheet} == {
            (page["url"], page["persona"]) for page in PAGES
        }

    def test_rows_are_numbered_and_order_is_seeded(self):
        first = build_sheet(PAGES, load_all_personas(), seed=7)
        assert [row["row"] for row in first] == ["1", "2", "3"]
        assert first == build_sheet(PAGES, load_all_personas(), seed=7)

    def test_order_is_shuffled_not_given(self):
        orders = {
            tuple(row["persona"] for row in build_sheet(PAGES, load_all_personas(), seed=seed))
            for seed in range(12)
        }
        assert len(orders) > 1

    def test_unknown_persona_is_an_error(self):
        with pytest.raises(ValueError, match="No persona matching 'nobody'"):
            build_sheet([{"url": "https://example.com", "persona": "nobody"}],
                        load_all_personas())

    def test_duplicate_page_is_an_error(self):
        with pytest.raises(ValueError, match="listed twice"):
            build_sheet([PAGES[0], dict(PAGES[0])], load_all_personas())

    def test_missing_url_or_an_empty_study_is_an_error(self):
        with pytest.raises(ValueError, match="no pages"):
            build_sheet([], load_all_personas())
        with pytest.raises(ValueError, match="no url"):
            build_sheet([{"url": "  ", "persona": "elderly"}], load_all_personas())

    def test_a_filled_sheet_becomes_a_ratings_file(self):
        rows = ratings_from_sheet(filled(build_sheet(PAGES, load_all_personas())))
        assert len(rows) == len(PAGES)
        assert all(row["rating"] == 60.0 for row in rows)
        assert set(rows[0]) == {"url", "persona", "rating"}

    def test_an_unrated_row_is_an_error_that_names_it(self):
        sheet = filled(build_sheet(PAGES, load_all_personas()))
        sheet[1]["rating"] = ""
        with pytest.raises(ValueError, match=f"Row {sheet[1]['row']} has no rating"):
            ratings_from_sheet(sheet)

    def test_a_bad_rating_is_an_error(self):
        sheet = filled(build_sheet(PAGES, load_all_personas()))
        sheet[0]["rating"] = "good"
        with pytest.raises(ValueError, match="not a number"):
            ratings_from_sheet(sheet)
        sheet[0]["rating"] = "101"
        with pytest.raises(ValueError, match="outside 0-100"):
            ratings_from_sheet(sheet)

    def test_a_repeated_page_is_an_error(self):
        sheet = filled(build_sheet(PAGES, load_all_personas()))
        with pytest.raises(ValueError, match="repeats"):
            ratings_from_sheet([sheet[0], dict(sheet[0])])

    def test_merging_averages_the_raters(self):
        sheet = build_sheet(PAGES, load_all_personas())
        a = filled(sheet, rating=40.0)
        b = filled(sheet, rating=70.0)
        ratings, report = merge_sheets([a, b])
        assert report == {"raters": 2, "rows": len(PAGES),
                          "mean_spread": 30.0, "max_spread": 30.0}
        assert all(row["rating"] == 55.0 for row in ratings)

    def test_one_sheet_merges_to_its_own_ratings(self):
        sheet = filled(build_sheet(PAGES, load_all_personas()), rating=63.0)
        ratings, report = merge_sheets([sheet])
        assert report["raters"] == 1 and report["max_spread"] == 0.0
        assert all(row["rating"] == 63.0 for row in ratings)

    def test_a_sheet_that_misses_a_page_is_an_error(self):
        sheet = filled(build_sheet(PAGES, load_all_personas()))
        with pytest.raises(ValueError, match="does not rate"):
            merge_sheets([sheet, sheet[:-1]])

    def test_a_sheet_with_an_unrated_row_cannot_be_merged(self):
        sheet = build_sheet(PAGES, load_all_personas())
        with pytest.raises(ValueError, match="has no rating"):
            merge_sheets([filled(sheet), sheet])

    def test_no_sheets_is_an_error(self):
        with pytest.raises(ValueError, match="no sheets"):
            merge_sheets([])


class TestScorerWeights:
    def props(self):
        return UIProperties(
            url="https://example.com",
            is_dark_mode=True,
            has_animations=True,  # unwanted motion: the dimension scores 40
            font_sizes=["16px"],
            font_size_weights={"16px": 100},
            text_density=0.3,
            buttons_count=10,
            links_count=5,
            inputs_count=2,
        )

    def persona(self):
        return {
            "name": "Test Persona",
            "preferences": {
                "color_scheme": "dark",
                "min_font_size": "14px",
                "max_font_size": "24px",
                "visual_density": "moderate",
                "prefers_animations": False,
                "min_contrast_ratio": 4.5,
            },
            "dealbreakers": [],
        }

    def test_default_call_is_unchanged(self):
        props, persona = self.props(), self.persona()
        assert score(props, persona, weights=None) == score(props, persona)

    def test_equal_weights_are_the_default_mapping(self):
        props, persona = self.props(), self.persona()
        assert score(props, persona, weights=DEFAULT_WEIGHTS) == score(props, persona)

    def test_a_weight_of_zero_drops_a_dimension(self):
        props, persona = self.props(), self.persona()
        result = score(props, persona, weights={"animations": 0})
        # The motion dimension scores 40 here, below the rest of the page, so
        # dropping it has to raise the total.
        assert result["overall_score"] > score(props, persona)["overall_score"]

    def test_weights_are_normalised(self):
        # One dimension at 3 and the other four at their default 1: 1/7 and 3/7.
        assert resolve_weights({"typography": 3}) == pytest.approx({
            "dark_mode": 1 / 7,
            "typography": 3 / 7,
            "visual_density": 1 / 7,
            "animations": 1 / 7,
            "interactivity": 1 / 7,
        })

    def test_unknown_dimension_is_an_error(self):
        with pytest.raises(ValueError, match="Unknown scoring dimension"):
            resolve_weights({"color": 1})

    def test_negative_or_non_numeric_weight_is_an_error(self):
        with pytest.raises(ValueError, match="non-negative"):
            resolve_weights({"typography": -1})
        with pytest.raises(ValueError, match="must be a number"):
            resolve_weights({"typography": "heavy"})

    def test_all_zero_weights_are_an_error(self):
        with pytest.raises(ValueError, match="positive weight"):
            resolve_weights({key: 0 for key in DIMENSIONS})
