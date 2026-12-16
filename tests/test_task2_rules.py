"""
Phase C tests: the Task 2 aggregation metrics.

Every example is hand-built and tiny, so each expected number can be checked by
hand. No network, no model, no Task 1 scoring.

Run just this file:
    python -m pytest tests/test_task2_rules.py -v
"""
import csv

import pytest

from matcher import TargetMatcher
from task2_rules import (aggregate_covered, aggregate_records, aggregate_target,
                         analyze_target, band_of, classify_target, collect_candidate_pages,
                         discover_children, infer_level, round_half_up)

# The score bands used by these tests (same as config/campaign.yaml).
TASK2_CONFIG = {"relevant_score_min": 70, "review_score_min": 40}

# The full `task2:` block used by these tests (same as config/campaign.yaml).
TASK2_FULL_CONFIG = {
    "relevant_score_min": 70,
    "review_score_min": 40,
    "min_urls": 1,
    "min_distinct_urls": 2,
    "min_sampled_count": 50,
    "remove_requires_human_approval": True,
    "remove": {
        "min_irrelevant_traffic_share": 0.70,
        "max_relevant_traffic_share": 0.20,
        "max_relevant_url_share": 0.20,
        "max_uncertain_traffic_share": 0.30,
        "max_uncertain_url_share": 0.30,
    },
    "keep": {"min_relevant_traffic_share": 0.70},
    "child_section": {
        "min_urls": 2,
        "min_sampled_count": 50,
        "min_relevant_traffic_share": 0.70,
        "max_uncertain_traffic_share": 0.30,
        "min_parent_relevant_traffic_retained": 0.80,
    },
}


def make_matcher(tmp_path, targets, name="targets.csv"):
    """A matcher with exactly these targets."""
    path = tmp_path / name
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["target"])
        for target in targets:
            writer.writerow([target])
    return TargetMatcher(str(path))


def decide(tmp_path, target, records, targets, config=None):
    """Run the whole chain for one target: level, children, decision."""
    matcher = make_matcher(tmp_path, targets)
    return analyze_target(target, records, targets, config or TASK2_FULL_CONFIG, matcher)


def record(url, sampled_count, score, matched_target, uncertain=False,
           crawl_status="not_candidate", is_opaque=False):
    """One URL record, exactly the shape `build_url_records` produces."""
    return {
        "url": url,
        "sampled_count": sampled_count,
        "score": score,
        "scored_from": "url",
        "matched_target": matched_target,
        "band": band_of(score, TASK2_CONFIG),
        "uncertain": uncertain,
        "crawl_status": crawl_status,
        "is_opaque": is_opaque,
    }


@pytest.fixture
def matcher(tmp_path):
    """A target list with an overlapping site/section pair and near-miss names."""
    path = tmp_path / "targets.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["target"])
        for target in ("example.com", "example.com/buy", "example.com/tech",
                       "example.com/technology"):
            writer.writerow([target])
    return TargetMatcher(str(path))


# --------------------------------------------------------------------------------------
# Rounding
# --------------------------------------------------------------------------------------
class TestRoundHalfUp:
    def test_half_goes_up(self):
        assert round_half_up(37.5) == 38

    def test_below_half_goes_down(self):
        assert round_half_up(37.4) == 37

    def test_exact_integer_stays(self):
        assert round_half_up(38.0) == 38

    def test_zero_point_five_goes_up(self):
        assert round_half_up(0.5) == 1

    def test_uses_floor_of_value_plus_half(self):
        """The plan's formula, exactly: floor(x + 0.5)."""
        assert round_half_up(-0.5) == 0        # floor(0.0)
        assert round_half_up(99.5) == 100      # floor(100.0)


# --------------------------------------------------------------------------------------
# The metric math
# --------------------------------------------------------------------------------------
class TestAggregateRecords:
    def test_weighted_score_uses_traffic_weights(self):
        """90 with 100 requests and 20 with 300 requests -> 37.5, not 55."""
        records = [
            record("example.com/a", 100, 90, "example.com"),
            record("example.com/b", 300, 20, "example.com"),
        ]
        metrics = aggregate_records(records)
        assert metrics["weighted_score"] == pytest.approx(37.5)
        assert metrics["weighted_score"] != pytest.approx(55.0)   # the plain mean

    def test_full_precision_is_kept(self):
        """Rounding happens only when a number is written out."""
        records = [
            record("example.com/a", 100, 90, "example.com"),
            record("example.com/b", 300, 20, "example.com"),
        ]
        assert aggregate_records(records)["weighted_score"] == 37.5

    def test_a_url_without_traffic_carries_no_weight(self):
        records = [
            record("example.com/a", 0, 90, "example.com"),
            record("example.com/b", 100, 20, "example.com"),
        ]
        metrics = aggregate_records(records)
        assert metrics["weighted_score"] == pytest.approx(20.0)
        assert metrics["sampled_count"] == 100

    def test_zero_total_traffic_gives_none(self):
        """No traffic to weigh -> None, never 0."""
        records = [
            record("example.com/a", 0, 90, "example.com"),
            record("example.com/b", 0, 20, "example.com"),
        ]
        metrics = aggregate_records(records)
        assert metrics["weighted_score"] is None
        assert metrics["relevant_traffic_share"] is None
        assert metrics["irrelevant_traffic_share"] is None
        assert metrics["uncertain_traffic_share"] is None
        # URL shares do not need traffic, so they are still there
        assert metrics["relevant_url_share"] == pytest.approx(0.5)

    def test_empty_population_gives_none_everywhere(self):
        metrics = aggregate_records([])
        assert metrics["url_count"] == 0
        assert metrics["sampled_count"] == 0
        assert metrics["weighted_score"] is None
        assert metrics["relevant_url_share"] is None
        assert metrics["review_url_share"] is None
        assert metrics["irrelevant_url_share"] is None
        assert metrics["uncertain_url_share"] is None
        assert metrics["relevant_traffic_share"] is None

    def test_band_counts(self):
        records = [
            record("example.com/a", 100, 90, "example.com"),   # relevant
            record("example.com/b", 50, 90, "example.com"),    # relevant
            record("example.com/c", 30, 50, "example.com"),    # review
            record("example.com/d", 10, 10, "example.com"),    # irrelevant
            record("example.com/e", 5, 0, "example.com"),      # irrelevant
        ]
        metrics = aggregate_records(records)
        assert metrics["url_count"] == 5
        assert metrics["sampled_count"] == 195
        assert metrics["relevant_count"] == 2
        assert metrics["review_count"] == 1
        assert metrics["irrelevant_count"] == 2

    def test_traffic_shares_use_traffic_not_url_counts(self):
        """Two relevant URLs carry 150 of 195 requests -> 150/195, not 2/5."""
        records = [
            record("example.com/a", 100, 90, "example.com"),
            record("example.com/b", 50, 90, "example.com"),
            record("example.com/c", 30, 50, "example.com"),
            record("example.com/d", 10, 10, "example.com"),
            record("example.com/e", 5, 0, "example.com"),
        ]
        metrics = aggregate_records(records)
        assert metrics["relevant_traffic_share"] == pytest.approx(150 / 195)
        assert metrics["relevant_url_share"] == pytest.approx(2 / 5)

    def test_review_and_uncertain_urls_stay_in_the_denominator(self):
        """A borderline or unmeasurable URL counts against the target."""
        records = [
            record("example.com/a", 100, 90, "example.com"),
            record("example.com/b", 50, 50, "example.com"),      # review band
            record("example.com/c", 50, 10, "example.com", uncertain=True),
        ]
        metrics = aggregate_records(records)
        assert metrics["relevant_traffic_share"] == pytest.approx(0.5)
        assert metrics["review_traffic_share"] == pytest.approx(0.25)
        assert metrics["irrelevant_traffic_share"] == pytest.approx(0.25)
        assert metrics["uncertain_traffic_share"] == pytest.approx(0.25)
        assert metrics["uncertain_url_count"] == 1
        assert metrics["uncertain_url_share"] == pytest.approx(1 / 3)

    def test_uncertainty_is_counted_by_traffic_and_by_url(self):
        records = [
            record("example.com/a", 10, 90, "example.com", uncertain=True),
            record("example.com/b", 90, 90, "example.com", uncertain=True),
        ]
        metrics = aggregate_records(records)
        assert metrics["uncertain_url_count"] == 2
        assert metrics["uncertain_url_share"] == pytest.approx(1.0)
        assert metrics["uncertain_traffic_share"] == pytest.approx(1.0)
        assert metrics["uncertain_sampled_count"] == 100


# --------------------------------------------------------------------------------------
# Attributed metrics - exact matched_target only
# --------------------------------------------------------------------------------------
class TestAggregateTarget:
    def test_only_exactly_attributed_urls_count(self):
        records = [
            record("example.com/news/x", 40, 10, "example.com"),
            record("other.com/x", 999, 90, "other.com"),
        ]
        metrics = aggregate_target("example.com", records)
        assert metrics["url_count"] == 1
        assert metrics["sampled_count"] == 40
        assert metrics["target"] == "example.com"

    def test_a_child_owned_url_is_never_moved_to_the_parent(self):
        """example.com/buy's URL belongs to the child, not to example.com."""
        records = [
            record("example.com/buy/home", 100, 80, "example.com/buy"),
            record("example.com/news/x", 40, 10, "example.com"),
        ]
        parent = aggregate_target("example.com", records)
        child = aggregate_target("example.com/buy", records)
        assert parent["url_count"] == 1
        assert parent["sampled_count"] == 40
        assert parent["weighted_score"] == pytest.approx(10.0)
        assert child["url_count"] == 1
        assert child["sampled_count"] == 100
        assert child["weighted_score"] == pytest.approx(80.0)

    def test_a_target_without_urls_is_empty(self):
        metrics = aggregate_target("example.com", [])
        assert metrics["url_count"] == 0
        assert metrics["sampled_count"] == 0
        assert metrics["weighted_score"] is None
        assert metrics["relevant_traffic_share"] is None


# --------------------------------------------------------------------------------------
# Covered metrics - every URL the target matches
# --------------------------------------------------------------------------------------
class TestAggregateCovered:
    def test_covered_includes_urls_owned_by_a_more_specific_entry(self, matcher):
        records = [
            record("example.com/buy/home", 100, 80, "example.com/buy"),
            record("example.com/news/x", 40, 10, "example.com"),
        ]
        covered = aggregate_covered("example.com", records, matcher)
        assert covered["url_count"] == 2
        assert covered["sampled_count"] == 140
        # (80 * 100 + 10 * 40) / 140 = 60
        assert covered["weighted_score"] == pytest.approx(60.0)

    def test_urls_owned_elsewhere_is_reported(self, matcher):
        records = [
            record("example.com/buy/home", 100, 80, "example.com/buy"),
            record("example.com/news/x", 40, 10, "example.com"),
        ]
        covered = aggregate_covered("example.com", records, matcher)
        assert covered["urls_owned_elsewhere"] == 1
        assert covered["urls_owned_elsewhere_sampled_count"] == 100

    def test_covered_reconciles_with_attributed(self, matcher):
        """covered = attributed + owned elsewhere, for both counts."""
        records = [
            record("example.com/buy/home", 100, 80, "example.com/buy"),
            record("example.com/news/x", 40, 10, "example.com"),
            record("other.com/x", 500, 90, "other.com"),
        ]
        attributed = aggregate_target("example.com", records)
        covered = aggregate_covered("example.com", records, matcher)
        assert covered["url_count"] == attributed["url_count"] + covered["urls_owned_elsewhere"]
        assert (covered["sampled_count"]
                == attributed["sampled_count"] + covered["urls_owned_elsewhere_sampled_count"])

    def test_covered_weighted_score_uses_the_covered_urls(self, matcher):
        """The covered score is not the attributed score."""
        records = [
            record("example.com/buy/home", 100, 80, "example.com/buy"),
            record("example.com/news/x", 40, 10, "example.com"),
        ]
        attributed = aggregate_target("example.com", records)
        covered = aggregate_covered("example.com", records, matcher)
        assert attributed["weighted_score"] == pytest.approx(10.0)
        assert covered["weighted_score"] == pytest.approx(60.0)

    def test_a_narrow_target_covers_only_its_own_urls(self, matcher):
        records = [
            record("example.com/buy/home", 100, 80, "example.com/buy"),
            record("example.com/news/x", 40, 10, "example.com"),
        ]
        covered = aggregate_covered("example.com/buy", records, matcher)
        assert covered["url_count"] == 1
        assert covered["sampled_count"] == 100
        assert covered["urls_owned_elsewhere"] == 0

    def test_slash_boundary_is_respected(self, matcher):
        """example.com/tech does not cover example.com/technology/x."""
        records = [record("example.com/technology/x", 100, 80, "example.com/technology")]
        covered = aggregate_covered("example.com/tech", records, matcher)
        assert covered["url_count"] == 0
        assert covered["sampled_count"] == 0
        assert covered["weighted_score"] is None

    def test_hostname_boundary_is_respected(self, matcher):
        """example.com does not cover example.community/x."""
        records = [record("example.community/x", 100, 80, "example.community")]
        covered = aggregate_covered("example.com", records, matcher)
        assert covered["url_count"] == 0
        assert covered["weighted_score"] is None

    def test_an_empty_covered_population_gives_none(self, matcher):
        covered = aggregate_covered("example.com", [], matcher)
        assert covered["url_count"] == 0
        assert covered["weighted_score"] is None
        assert covered["relevant_traffic_share"] is None
        assert covered["urls_owned_elsewhere"] == 0
        assert covered["urls_owned_elsewhere_sampled_count"] == 0


# --------------------------------------------------------------------------------------
# The child denominator - the 2-of-5 case
# --------------------------------------------------------------------------------------
class TestChildDenominator:
    def test_two_relevant_of_five_is_not_a_supported_section(self):
        """
        A child with 5 URLs, of which 2 are relevant, does not reach 70%
        relevant traffic - the other 3 URLs stay in the denominator.
        """
        records = [
            record("example.com/tech/a", 10, 80, "example.com/tech"),
            record("example.com/tech/b", 10, 80, "example.com/tech"),
            record("example.com/tech/c", 30, 0, "example.com/tech"),
            record("example.com/tech/d", 30, 0, "example.com/tech"),
            record("example.com/tech/e", 30, 0, "example.com/tech"),
        ]
        metrics = aggregate_records(records)
        assert metrics["url_count"] == 5
        assert metrics["sampled_count"] == 110
        assert metrics["relevant_count"] == 2
        assert metrics["relevant_url_share"] == pytest.approx(2 / 5)
        # 20 of 110 requests are relevant, not 2 of 5
        assert metrics["relevant_traffic_share"] == pytest.approx(20 / 110)
        assert metrics["relevant_traffic_share"] < 0.70
        assert metrics["irrelevant_traffic_share"] == pytest.approx(90 / 110)
        # (80 * 10 + 80 * 10) / 110
        assert metrics["weighted_score"] == pytest.approx(1600 / 110)

    def test_the_uncertain_urls_also_stay_in_the_denominator(self):
        records = [
            record("example.com/tech/a", 10, 80, "example.com/tech"),
            record("example.com/tech/b", 10, 80, "example.com/tech"),
            record("example.com/tech/c", 30, 0, "example.com/tech", uncertain=True),
        ]
        metrics = aggregate_records(records)
        assert metrics["uncertain_traffic_share"] == pytest.approx(30 / 50)
        assert metrics["relevant_traffic_share"] == pytest.approx(20 / 50)


# --------------------------------------------------------------------------------------
# Target level
# --------------------------------------------------------------------------------------
class TestInferLevel:
    def test_site_when_the_target_has_no_path(self, tmp_path):
        matcher = make_matcher(tmp_path, ["example.com"])
        records = [record("example.com/a", 10, 80, "example.com")]
        assert infer_level("example.com", records, matcher) == "site"

    def test_section_when_a_url_lies_below_the_target(self, tmp_path):
        matcher = make_matcher(tmp_path, ["example.com/buy"])
        records = [record("example.com/buy/home", 10, 80, "example.com/buy")]
        assert infer_level("example.com/buy", records, matcher) == "section"

    def test_page_when_no_url_lies_below_the_target(self, tmp_path):
        matcher = make_matcher(tmp_path, ["example.com/buy"])
        records = [record("example.com/buy", 10, 80, "example.com/buy")]
        assert infer_level("example.com/buy", records, matcher) == "page"

    def test_a_similar_path_is_not_below_the_target(self, tmp_path):
        """example.com/buying is not below example.com/buy."""
        matcher = make_matcher(tmp_path, ["example.com/buy"])
        records = [record("example.com/buying/x", 10, 80, "example.com/buy")]
        assert infer_level("example.com/buy", records, matcher) == "page"


# --------------------------------------------------------------------------------------
# Child discovery
# --------------------------------------------------------------------------------------
class TestDiscoverChildren:
    def test_child_is_the_first_segment_below_the_target(self, tmp_path):
        matcher = make_matcher(tmp_path, ["example.com"])
        records = [
            record("example.com/buy/guide", 100, 90, "example.com"),
            record("example.com/buy/tips", 50, 90, "example.com"),
        ]
        children = discover_children("example.com", records, ["example.com"],
                                     TASK2_FULL_CONFIG, matcher)
        assert [child["target"] for child in children] == ["example.com/buy"]
        assert children[0]["metrics"]["url_count"] == 2
        assert children[0]["metrics"]["sampled_count"] == 150
        assert children[0]["supported"] is True
        assert children[0]["unsupported_reason"] == ""

    def test_only_one_level_is_used(self, tmp_path):
        """The child is the first segment only - deeper narrowing waits for the next run."""
        matcher = make_matcher(tmp_path, ["example.com"])
        records = [record("example.com/buy/deep/page", 100, 90, "example.com")]
        children = discover_children("example.com", records, ["example.com"],
                                     TASK2_FULL_CONFIG, matcher)
        assert [child["target"] for child in children] == ["example.com/buy"]
        # one URL under it, so it cannot be a supported section
        assert children[0]["supported"] is False

    def test_a_url_equal_to_the_target_has_no_child(self, tmp_path):
        matcher = make_matcher(tmp_path, ["example.com"])
        records = [record("example.com", 100, 90, "example.com")]
        children = discover_children("example.com", records, ["example.com"],
                                     TASK2_FULL_CONFIG, matcher)
        assert children == []

    def test_a_child_that_is_already_a_target_is_skipped(self, tmp_path):
        matcher = make_matcher(tmp_path, ["example.com", "example.com/buy"])
        records = [
            record("example.com/buy/a", 100, 90, "example.com"),
            record("example.com/buy/b", 100, 90, "example.com"),
        ]
        children = discover_children("example.com", records,
                                     ["example.com", "example.com/buy"], TASK2_FULL_CONFIG, matcher)
        assert children == []

    def test_child_metrics_use_every_observed_url_under_it(self, tmp_path):
        """Even a URL owned by a more specific entry stays in the child's denominator."""
        matcher = make_matcher(tmp_path, ["example.com", "example.com/buy/c"])
        records = [
            record("example.com/buy/a", 100, 90, "example.com"),
            record("example.com/buy/b", 10, 0, "example.com"),
            record("example.com/buy/c", 10, 0, "example.com/buy/c"),
        ]
        children = discover_children("example.com", records,
                                     ["example.com", "example.com/buy/c"], TASK2_FULL_CONFIG, matcher)
        child = children[0]
        assert child["target"] == "example.com/buy"
        assert child["metrics"]["url_count"] == 3
        assert child["metrics"]["sampled_count"] == 120
        assert child["metrics"]["relevant_traffic_share"] == pytest.approx(100 / 120)

    def test_a_child_with_too_little_relevant_traffic_is_not_supported(self, tmp_path):
        """The 2-of-5 case: two relevant pages out of five URLs is not a section."""
        matcher = make_matcher(tmp_path, ["example.com"])
        records = [
            record("example.com/tech/a", 10, 80, "example.com"),
            record("example.com/tech/b", 10, 80, "example.com"),
            record("example.com/tech/c", 30, 0, "example.com"),
            record("example.com/tech/d", 30, 0, "example.com"),
            record("example.com/tech/e", 30, 0, "example.com"),
        ]
        children = discover_children("example.com", records, ["example.com"],
                                     TASK2_FULL_CONFIG, matcher)
        child = children[0]
        assert child["supported"] is False
        assert "relevant traffic share" in child["unsupported_reason"]

    def test_a_child_with_too_much_uncertainty_is_not_supported(self, tmp_path):
        matcher = make_matcher(tmp_path, ["example.com"])
        records = [
            record("example.com/tech/a", 100, 90, "example.com"),
            record("example.com/tech/b", 100, 90, "example.com", uncertain=True),
        ]
        children = discover_children("example.com", records, ["example.com"],
                                     TASK2_FULL_CONFIG, matcher)
        assert children[0]["supported"] is False
        assert "uncertain traffic share" in children[0]["unsupported_reason"]

    def test_sibling_children_do_not_overlap(self, tmp_path):
        matcher = make_matcher(tmp_path, ["example.com"])
        records = [
            record("example.com/buy/a", 100, 90, "example.com"),
            record("example.com/news/b", 100, 90, "example.com"),
        ]
        children = discover_children("example.com", records, ["example.com"],
                                     TASK2_FULL_CONFIG, matcher)
        assert [child["target"] for child in children] == ["example.com/buy", "example.com/news"]
        assert children[0]["metrics"]["url_count"] == 1
        assert children[1]["metrics"]["url_count"] == 1


# --------------------------------------------------------------------------------------
# The decision engine
# --------------------------------------------------------------------------------------
class TestClassifyTarget:
    def test_too_few_urls_goes_to_review(self, tmp_path):
        analysis = decide(tmp_path, "example.com", [], ["example.com"])
        assert analysis["decision"]["decision"] == "REVIEW"
        assert "Not enough evidence" in analysis["decision"]["reason_for_review"]

    def test_too_little_traffic_goes_to_review(self, tmp_path):
        records = [record("example.com/a", 10, 80, "example.com")]
        analysis = decide(tmp_path, "example.com", records, ["example.com"])
        assert analysis["decision"]["decision"] == "REVIEW"
        assert "Not enough evidence" in analysis["decision"]["reason_for_review"]

    def test_mostly_relevant_goes_to_keep(self, tmp_path):
        records = [
            record("example.com/a", 100, 90, "example.com"),
            record("example.com/b", 100, 90, "example.com"),
            record("example.com/c", 50, 0, "example.com"),
        ]
        analysis = decide(tmp_path, "example.com", records, ["example.com"])
        assert analysis["decision"]["decision"] == "KEEP"
        assert analysis["decision"]["decision_reason"].startswith("KEEP")

    def test_keep_is_checked_before_narrowing(self, tmp_path):
        """A mostly relevant entry is kept whole, even with a supported subsection."""
        records = [
            record("example.com/buy/a", 100, 90, "example.com"),
            record("example.com/buy/b", 100, 90, "example.com"),
            record("example.com/buy/c", 10, 0, "example.com"),
        ]
        analysis = decide(tmp_path, "example.com", records, ["example.com"])
        # the child example.com/buy is supported, but KEEP comes first
        assert analysis["children"][0]["supported"] is True
        assert analysis["decision"]["decision"] == "KEEP"

    def test_mostly_irrelevant_with_enough_evidence_goes_to_remove(self, tmp_path):
        records = [
            record("example.com/blog/celebrity", 100, 0, "example.com/blog"),
            record("example.com/blog/gossip", 100, 5, "example.com/blog"),
            record("example.com/blog/recipe", 100, 10, "example.com/blog"),
        ]
        analysis = decide(tmp_path, "example.com/blog", records, ["example.com/blog"])
        assert analysis["decision"]["decision"] == "REMOVE"
        assert analysis["decision"]["decision_reason"].startswith("REMOVE")

    def test_high_traffic_alone_does_not_cause_remove(self, tmp_path):
        """One URL with huge traffic in the review band is not a removal."""
        records = [record("example.com/mixed", 100000, 50, "example.com")]
        analysis = decide(tmp_path, "example.com", records, ["example.com"])
        assert analysis["decision"]["decision"] == "REVIEW"

    def test_many_crawl_failures_alone_do_not_cause_remove(self, tmp_path):
        """Unmeasurable traffic is uncertainty, never proof of irrelevance."""
        records = [
            record("example.com/blog/a", 100, 0, "example.com/blog", uncertain=True),
            record("example.com/blog/b", 100, 0, "example.com/blog", uncertain=True),
            record("example.com/blog/c", 100, 0, "example.com/blog", uncertain=True),
        ]
        analysis = decide(tmp_path, "example.com/blog", records, ["example.com/blog"])
        assert analysis["decision"]["decision"] == "REVIEW"
        assert "could not be measured" in analysis["decision"]["reason_for_review"]

    def test_mixed_evidence_goes_to_review(self, tmp_path):
        records = [
            record("example.com/a", 100, 90, "example.com"),
            record("example.com/b", 100, 0, "example.com"),
        ]
        analysis = decide(tmp_path, "example.com", records, ["example.com"])
        assert analysis["decision"]["decision"] == "REVIEW"
        assert "Mixed evidence" in analysis["decision"]["reason_for_review"]

    def test_removal_is_skipped_when_there_is_not_enough_evidence(self, tmp_path):
        """Rule 1 comes before the removal rule."""
        records = [record("example.com/blog/celebrity", 10, 0, "example.com/blog")]
        analysis = decide(tmp_path, "example.com/blog", records, ["example.com/blog"])
        assert analysis["decision"]["decision"] == "REVIEW"

    def test_narrow_wins_over_remove_when_a_supported_child_exists(self, tmp_path):
        """
        The parent would satisfy the removal rule, but a supported child exists,
        so the decision is NARROW.
        """
        records = [
            record("example.com/buy/a", 40, 90, "example.com"),
            record("example.com/buy/b", 30, 90, "example.com"),
            record("example.com/buy/c", 30, 0, "example.com"),
            record("example.com/noise/x", 900, 0, "example.com"),
        ]
        analysis = decide(tmp_path, "example.com", records, ["example.com"])
        metrics = analysis["metrics"]
        # the removal rule would have fired
        assert metrics["irrelevant_traffic_share"] == pytest.approx(0.93)
        assert metrics["relevant_traffic_share"] == pytest.approx(0.07)
        # but the supported child comes first
        assert analysis["decision"]["decision"] == "NARROW"
        assert analysis["decision"]["supported_children"] == ["example.com/buy"]

    def test_child_retaining_only_ten_percent_goes_to_review_not_narrow_and_not_remove(self, tmp_path):
        """
        The parent holds 760 relevant requests and its only supported child holds
        76 of them: retained = 10%, so the decision is REVIEW. The removal rule
        would have fired, so this also proves the children rule comes first.
        """
        records = [
            record("example.com/buy/a", 38, 90, "example.com"),
            record("example.com/buy/b", 38, 90, "example.com"),
            record("example.com/p/a", 342, 90, "example.com"),
            record("example.com/q/b", 342, 90, "example.com"),
            record("example.com/noise/x", 3240, 0, "example.com"),
        ]
        analysis = decide(tmp_path, "example.com", records, ["example.com"])
        metrics = analysis["metrics"]
        # the removal rule would have fired
        assert metrics["relevant_traffic_share"] == pytest.approx(0.19)
        assert metrics["irrelevant_traffic_share"] == pytest.approx(0.81)
        # but the children rule gives a final REVIEW
        assert analysis["decision"]["decision"] == "REVIEW"
        assert analysis["decision"]["retained"] == pytest.approx(0.10)
        assert "supported relevant subsection" in analysis["decision"]["reason_for_review"]

    def test_children_retaining_the_threshold_goes_to_narrow(self, tmp_path):
        """Retained = 800 of 1000 relevant requests = 0.80, exactly the threshold."""
        records = [
            record("example.com/buy/a", 400, 90, "example.com"),
            record("example.com/buy/b", 400, 90, "example.com"),
            record("example.com/p/a", 100, 90, "example.com"),
            record("example.com/q/b", 100, 90, "example.com"),
            record("example.com/noise/x", 1000, 0, "example.com"),
        ]
        analysis = decide(tmp_path, "example.com", records, ["example.com"])
        assert analysis["decision"]["decision"] == "NARROW"
        assert analysis["decision"]["retained"] == pytest.approx(0.80)

    def test_unresolved_parent_traffic_outside_children_blocks_narrowing(self, tmp_path):
        """Relevant child pages cannot justify dropping unresolved parent pages."""
        records = [
            record("example.com/buy/a", 100, 90, "example.com"),
            record("example.com/buy/b", 100, 90, "example.com"),
            record("example.com/unknown/a", 100, 50, "example.com", uncertain=True),
            record("example.com/unknown/b", 100, 50, "example.com", uncertain=True),
            record("example.com/unknown/c", 100, 50, "example.com", uncertain=True),
        ]
        analysis = decide(tmp_path, "example.com", records, ["example.com"])

        assert analysis["children"][0]["supported"] is True
        assert analysis["decision"]["decision"] == "REVIEW"
        assert analysis["decision"]["retained"] == pytest.approx(1.0)
        assert analysis["decision"]["retained_non_irrelevant_traffic_share"] == \
            pytest.approx(0.4)
        assert analysis["decision"]["unresolved_outside_children_traffic_share"] == \
            pytest.approx(0.6)

    def test_one_child_page_cannot_support_a_narrowing_even_with_a_loose_config(self, tmp_path):
        config = dict(TASK2_FULL_CONFIG)
        config["child_section"] = dict(TASK2_FULL_CONFIG["child_section"])
        config["child_section"]["min_urls"] = 1
        records = [record("example.com/buy/a", 100, 90, "example.com")]
        analysis = decide(tmp_path, "example.com", records, ["example.com"], config)

        assert analysis["children"][0]["supported"] is False
        assert "distinct URL" in analysis["children"][0]["unsupported_reason"]

    def test_the_narrow_reason_states_the_kept_and_dropped_shares(self, tmp_path):
        records = [
            record("example.com/buy/a", 100, 90, "example.com"),
            record("example.com/buy/b", 100, 90, "example.com"),
            record("example.com/buy/c", 40, 0, "example.com"),
            record("example.com/news/x", 60, 0, "example.com"),
        ]
        analysis = decide(tmp_path, "example.com", records, ["example.com"])
        reason = analysis["decision"]["decision_reason"]
        assert analysis["decision"]["decision"] == "NARROW"
        assert "keep 100% of the relevant traffic" in reason
        assert "drop 60% of the irrelevant traffic" in reason

    def test_review_lists_the_candidate_pages(self, tmp_path):
        """One relevant page never becomes a section - it is listed for a human."""
        records = [
            record("example.com/guide", 100, 90, "example.com"),
            record("example.com/noise", 100, 0, "example.com"),
        ]
        analysis = decide(tmp_path, "example.com", records, ["example.com"])
        pages = analysis["decision"]["candidate_pages"]
        assert analysis["decision"]["decision"] == "REVIEW"
        assert [page["url"] for page in pages] == ["example.com/guide"]


# --------------------------------------------------------------------------------------
# Retention numbers
# --------------------------------------------------------------------------------------
class TestRetention:
    def test_retained_is_none_without_parent_relevant_traffic(self, tmp_path):
        records = [record("example.com/noise", 100, 0, "example.com")]
        analysis = decide(tmp_path, "example.com", records, ["example.com"])
        assert analysis["decision"]["retained"] is None

    def test_dropped_share_is_none_when_there_is_no_irrelevant_traffic(self, tmp_path):
        """No irrelevant traffic means 'N/A', never '0%'."""
        records = [
            record("example.com/buy/a", 100, 90, "example.com"),
            record("example.com/buy/b", 100, 90, "example.com"),
            record("example.com/mid/x", 150, 50, "example.com"),
        ]
        analysis = decide(tmp_path, "example.com", records, ["example.com"])
        # A measured review-band page outside the child cannot be discarded by
        # a narrowing, so the safe outcome is REVIEW.
        assert analysis["decision"]["decision"] == "REVIEW"
        assert analysis["decision"]["dropped_irrelevant_traffic_share"] is None
        assert "potentially useful traffic" in analysis["decision"]["decision_reason"]
