"""Tests for ui_auditer.a11y — tap targets, landmarks and region coverage.

Pure functions only: the browser reports rectangles and counts, so these
verdicts are testable without Playwright.
"""

import pytest

from ui_auditer.a11y import (
    MIN_TARGET_PX,
    is_spacing_exempt,
    is_undersized,
    landmark_findings,
    region_findings,
    small_targets,
    summary,
)


def target(width, height, inline=False, selector="button#x", x=None, y=None):
    result = {"selector": selector, "width": width, "height": height, "inline": inline}
    if x is not None:
        result["x"] = x
    if y is not None:
        result["y"] = y
    return result


class TestIsUndersized:
    def test_minimum_is_the_wcag_24px(self):
        assert MIN_TARGET_PX == 24.0

    def test_exactly_at_the_minimum_passes(self):
        assert is_undersized(target(24, 24)) is False

    def test_one_dimension_below_the_minimum_fails(self):
        assert is_undersized(target(23.9, 40)) is True
        assert is_undersized(target(40, 23.9)) is True

    def test_both_dimensions_below_the_minimum_fail(self):
        assert is_undersized(target(16, 16)) is True

    def test_inline_link_is_exempt(self):
        """SC 2.5.8 exempts a link inside a sentence — and so does axe."""
        assert is_undersized(target(18, 14, inline=True)) is False

    def test_missing_geometry_is_not_flagged(self):
        assert is_undersized({"selector": "button#x", "width": None, "height": 10}) is False
        assert is_undersized({"selector": "button#x"}) is False
        assert is_undersized({}) is False

    def test_numeric_strings_are_accepted(self):
        assert is_undersized(target("16", "16")) is True
        assert is_undersized(target("44", "44")) is False

    def test_non_dict_is_not_flagged(self):
        assert is_undersized(None) is False  # type: ignore[arg-type]
        assert is_undersized("button") is False  # type: ignore[arg-type]

    def test_custom_minimum(self):
        assert is_undersized(target(30, 30), minimum=44) is True
        assert is_undersized(target(30, 30)) is False


class TestSmallTargets:
    def test_keeps_only_undersized_targets(self):
        found = small_targets([target(16, 16), target(44, 44), target(12, 60)])
        assert len(found) == 2
        # Smallest area first: 256px² before 720px².
        assert [t["width"] for t in found] == [16, 12]

    def test_smallest_area_first(self):
        found = small_targets([target(20, 20), target(10, 40), target(8, 8)])
        assert [t["width"] * t["height"] for t in found] == [64, 400, 400]

    def test_inline_links_are_left_out(self):
        assert small_targets([target(10, 10, inline=True)]) == []

    def test_empty_and_none_inputs(self):
        assert small_targets([]) == []
        assert small_targets(None) == []


class TestSpacingExemption:
    def test_a_lone_small_target_passes_on_spacing(self):
        lone = target(16, 16, x=100, y=100)
        assert is_spacing_exempt(lone, [lone]) is True
        assert small_targets([lone]) == []

    def test_a_neighbour_inside_the_circle_fails(self):
        # The fixture's geometry: .tiny ends 3.86px before .roomy begins, so
        # its 12px radius reaches into the big button.
        tiny = target(16, 16, x=24, y=126.5)
        roomy = target(44, 44, x=43.86, y=113)
        assert is_spacing_exempt(tiny, [tiny, roomy]) is False
        assert [t["width"] for t in small_targets([tiny, roomy])] == [16]

    def test_circles_of_two_small_targets_may_not_overlap(self):
        first = target(16, 16, x=0, y=0)      # centre (8, 8)
        second = target(16, 16, x=20, y=0)    # centre (28, 8): 20px apart
        assert is_spacing_exempt(first, [first, second]) is False
        assert is_spacing_exempt(second, [first, second]) is False

    def test_circles_that_only_touch_do_not_intersect(self):
        first = target(16, 16, x=0, y=0)
        second = target(16, 16, x=24, y=0)    # centres exactly 24px apart
        assert is_spacing_exempt(first, [first, second]) is True
        assert small_targets([first, second]) == []

    def test_missing_position_is_never_exempt(self):
        unplaced = target(16, 16)
        assert is_spacing_exempt(unplaced, [unplaced]) is False
        assert small_targets([unplaced]) != []

    def test_a_large_target_does_not_need_the_exception(self):
        assert is_spacing_exempt(target(44, 44, x=0, y=0), []) is False

    def test_an_inline_link_does_not_need_the_exception(self):
        assert is_spacing_exempt(target(10, 10, inline=True, x=0, y=0), []) is False

    def test_summary_separates_the_two_exemptions(self):
        lone = target(16, 16, x=100, y=100)
        result = summary([target(44, 44, x=0, y=0), lone], {"main": 1, "nav": 1})
        assert result["small_count"] == 0
        assert result["spacing_exempt"] == 1


class TestLandmarkFindings:
    def test_a_main_and_nav_are_clean(self):
        assert landmark_findings({"main": 1, "nav": 1}) == []

    def test_missing_main_is_a_finding(self):
        findings = landmark_findings({"main": 0, "nav": 1})
        assert len(findings) == 1
        assert "No <main> landmark" in findings[0]

    def test_duplicate_main_is_a_finding(self):
        findings = landmark_findings({"main": 2, "nav": 1})
        assert len(findings) == 1
        assert "2 <main> landmarks" in findings[0]

    def test_missing_nav_is_a_finding(self):
        findings = landmark_findings({"main": 1, "nav": 0})
        assert len(findings) == 1
        assert "No <nav> landmark" in findings[0]

    def test_both_problems_are_reported_in_order(self):
        findings = landmark_findings({"main": 0, "nav": 0})
        assert len(findings) == 2
        assert findings[0].startswith("No <main>")
        assert findings[1].startswith("No <nav>")

    def test_empty_and_none_count_as_missing(self):
        assert len(landmark_findings({})) == 2
        assert len(landmark_findings(None)) == 2

    def test_unparseable_counts_do_not_raise(self):
        assert landmark_findings({"main": "many"}) == []


class TestRegionFindings:
    def test_no_outside_content_is_clean(self):
        assert region_findings([]) == []
        assert region_findings(None) == []

    def test_one_finding_names_the_count_and_a_sample(self):
        nodes = [{"tag": "p"}, {"tag": "p"}, {"tag": "button"}]
        findings = region_findings(nodes)
        assert len(findings) == 1
        assert findings[0].startswith("3 content node(s)")
        assert "<p>" in findings[0]
        assert "<button>" in findings[0]

    def test_nodes_without_a_tag_still_count(self):
        assert region_findings([{}])[0].startswith("1 content node(s)")

    def test_non_dict_entries_are_ignored(self):
        assert region_findings([None, "p"]) == []  # type: ignore[list-item]


class TestSummary:
    def test_shape_matches_what_the_reporter_and_script_read(self):
        result = summary(
            [target(16, 16), target(44, 44), target(18, 14, inline=True)],
            {"main": 0, "nav": 1},
        )
        assert result["targets"] == 3
        assert result["small_count"] == 1
        assert result["exempt_inline"] == 1
        assert result["landmarks"] == {"main": 0, "nav": 1}
        assert len(result["landmark_findings"]) == 1
        assert result["small_targets"][0]["width"] == 16
        assert result["spacing_exempt"] == 0
        assert result["outside_landmarks"] == 0
        assert result["region_findings"] == []

    def test_outside_content_is_forwarded(self):
        result = summary(
            [], {"main": 1, "nav": 1}, outside_landmarks=[{"tag": "p"}]
        )
        assert result["outside_landmarks"] == 1
        assert result["region_findings"][0].startswith("1 content node(s)")

    def test_empty_inputs(self):
        result = summary([], {})
        assert result["targets"] == 0
        assert result["small_count"] == 0
        assert result["exempt_inline"] == 0
        assert len(result["landmark_findings"]) == 2

    @pytest.mark.parametrize("minimum", [24, 44])
    def test_minimum_is_forwarded(self, minimum):
        result = summary([target(30, 30)], {"main": 1, "nav": 1}, minimum=minimum)
        assert result["small_count"] == (1 if minimum == 44 else 0)
