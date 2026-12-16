"""
Task 3 rules tests: grouping, evidence thresholds, candidate building, review queue.

Everything runs on hand-built records. No network, no model, no Task 1 scoring.
Task 3 reuses Task 1's scores, so these tests never create a score.

Run just this file:
    python -m pytest tests/test_task3_rules.py -v
"""
import os

import pytest
import yaml

from matcher import TargetMatcher
from task3_rules import (STATUS_ADD, STATUS_REJECT, STATUS_REVIEW, band_for,
                          build_candidates, check_existing, group_context,
                          group_is_supported, group_metrics, group_records,
                          host_of, review_candidates, section_of,
                          swallowed_targets)
from url_features import DEFAULT_CONFIG_PATH

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_config():
    with open(DEFAULT_CONFIG_PATH) as f:
        config = yaml.safe_load(f)
    return config


def task3_config():
    """The task3 block, with the score bands filled in the way the loader does."""
    config = load_config()
    task3 = dict(config["task3"])
    task3["relevant_score_min"] = config["scoring"]["relevant_min"]
    task3["review_score_min"] = config["scoring"]["review_min"]
    return task3


def write_targets(tmp_path, targets):
    path = tmp_path / "target_list.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        f.write("target\n")
        for target in targets:
            f.write(f"{target}\n")
    return path


def matcher_for(tmp_path, targets):
    return TargetMatcher(write_targets(tmp_path, targets))


def record(url, score, sampled_count, band=None, uncertain=False,
           crawl_status="not_candidate", is_opaque=False):
    """One miss-log URL record, in the shape Task 3 builds."""
    return {
        "url": url,
        "score": score,
        "sampled_count": sampled_count,
        "band": band or band_for(score, task3_config()),
        "uncertain": uncertain,
        "crawl_status": crawl_status,
        "is_opaque": is_opaque,
        "scored_from": "url",
    }


# --------------------------------------------------------------------------------------
# Where a URL sits
# --------------------------------------------------------------------------------------
class TestLocation:
    def test_host_drops_scheme_and_www(self, tmp_path):
        matcher = matcher_for(tmp_path, ["example.com"])
        assert host_of("https://www.example.com/buy/plan", matcher) == "example.com"
        assert host_of("example.com", matcher) == "example.com"

    def test_section_is_the_host_plus_the_first_path_segment(self, tmp_path):
        matcher = matcher_for(tmp_path, ["example.com"])
        assert section_of("example.com/buy/plan", matcher) == "example.com/buy"
        assert section_of("example.com/buy", matcher) == "example.com/buy"

    def test_a_site_has_no_section_below_it(self, tmp_path):
        matcher = matcher_for(tmp_path, ["example.com"])
        assert section_of("example.com", matcher) == "example.com"

    def test_a_url_without_a_path_sits_on_the_host(self, tmp_path):
        matcher = matcher_for(tmp_path, ["example.com"])
        assert section_of("example.com/", matcher) == "example.com"


# --------------------------------------------------------------------------------------
# Grouping
# --------------------------------------------------------------------------------------
class TestGrouping:
    def test_records_are_grouped_by_key(self):
        records = [record("a.com/x", 80, 10), record("a.com/y", 80, 10),
                   record("b.com/x", 80, 10)]
        groups = group_records(records, lambda url: url.split("/")[0])
        assert set(groups) == {"a.com", "b.com"}
        assert len(groups["a.com"]) == 2

    def test_group_metrics_use_the_task2_denominators(self):
        records = [record("a.com/x", 80, 100, band="relevant"),
                   record("a.com/y", 0, 100, band="irrelevant")]
        metrics = group_metrics(records)
        assert metrics["url_count"] == 2
        assert metrics["sampled_count"] == 200
        assert metrics["relevant_traffic_share"] == 0.5
        assert metrics["weighted_score"] == 40

    def test_group_context_gives_every_url_its_site_and_section_numbers(self, tmp_path):
        matcher = matcher_for(tmp_path, ["example.com"])
        records = [record("a.com/buy/plan", 80, 100, band="relevant"),
                   record("a.com/buy/other", 80, 100, band="relevant")]
        context = group_context(records, matcher)
        assert context["a.com/buy/plan"]["site"]["relevant_count"] == 2
        assert context["a.com/buy/plan"]["section"]["relevant_count"] == 2


# --------------------------------------------------------------------------------------
# The evidence thresholds
# --------------------------------------------------------------------------------------
class TestSupport:
    def test_a_group_with_enough_relevant_traffic_is_supported(self):
        metrics = group_metrics([record("a.com/x", 80, 100, band="relevant"),
                                 record("a.com/y", 80, 100, band="relevant")])
        ok, reason = group_is_supported(metrics, task3_config()["site"])
        assert ok, reason

    def test_one_relevant_page_is_never_enough_for_a_site(self):
        metrics = group_metrics([record("a.com/x", 80, 100, band="relevant"),
                                 record("a.com/y", 0, 100, band="irrelevant")])
        ok, reason = group_is_supported(metrics, task3_config()["site"])
        assert not ok
        assert "relevant page" in reason

    def test_too_little_relevant_traffic_fails(self):
        metrics = group_metrics([record("a.com/x", 80, 10, band="relevant"),
                                 record("a.com/y", 80, 10, band="relevant")])
        ok, reason = group_is_supported(metrics, task3_config()["site"])
        assert not ok
        assert "sampled request" in reason

    def test_a_low_relevant_traffic_share_fails(self):
        metrics = group_metrics([record("a.com/x", 80, 100, band="relevant"),
                                 record("a.com/y", 0, 100, band="irrelevant"),
                                 record("a.com/z", 0, 100, band="irrelevant")])
        ok, reason = group_is_supported(metrics, task3_config()["site"])
        assert not ok
        assert "traffic share" in reason

    def test_too_much_uncertain_traffic_fails(self):
        metrics = group_metrics([record("a.com/x", 80, 100, band="relevant"),
                                 record("a.com/y", 80, 100, band="relevant"),
                                 record("a.com/z", 0, 100, band="irrelevant",
                                        uncertain=True)])
        ok, reason = group_is_supported(metrics, task3_config()["site"])
        assert not ok
        assert "uncertain traffic share" in reason

    def test_configured_thresholds_apply_but_two_pages_are_the_absolute_floor(self):
        block = dict(task3_config()["site"])
        block["min_relevant_urls"] = 1
        one_page = group_metrics([record("a.com/x", 80, 100, band="relevant")])
        assert not group_is_supported(one_page, block)[0]

        two_pages = group_metrics([
            record("a.com/x", 80, 100, band="relevant"),
            record("a.com/y", 80, 100, band="relevant"),
        ])
        assert group_is_supported(two_pages, block)[0]


# --------------------------------------------------------------------------------------
# Existing targets
# --------------------------------------------------------------------------------------
class TestExistingTargets:
    def test_a_target_already_on_the_list_is_not_new(self, tmp_path):
        matcher = matcher_for(tmp_path, ["example.com"])
        ok, why = check_existing("example.com", "example.com/buy", ["example.com"], matcher)
        assert not ok
        assert "already on the target list" in why

    def test_a_url_an_existing_target_matches_is_not_new(self, tmp_path):
        matcher = matcher_for(tmp_path, ["example.com"])
        ok, why = check_existing("example.com/buy", "example.com/buy/plan",
                                 ["example.com"], matcher)
        assert not ok
        assert "already matches" in why

    def test_a_new_site_is_new(self, tmp_path):
        matcher = matcher_for(tmp_path, ["example.com"])
        ok, why = check_existing("other.com", "other.com/buy", ["example.com"], matcher)
        assert ok, why

    def test_swallowed_targets_are_the_entries_below_the_candidate(self, tmp_path):
        matcher = matcher_for(tmp_path, ["example.com", "example.com/buy"])
        assert swallowed_targets("example.com", ["example.com", "example.com/buy"],
                                 matcher) == ["example.com/buy"]
        assert swallowed_targets("example.com/buy", ["example.com", "example.com/buy"],
                                 matcher) == []


# --------------------------------------------------------------------------------------
# Building the candidates
# --------------------------------------------------------------------------------------
class TestCandidates:
    def test_a_single_relevant_page_becomes_a_page_entry(self, tmp_path):
        matcher = matcher_for(tmp_path, ["existing.com"])
        records = [record("new.com/buy/plan", 80, 100, band="relevant")]
        candidates = build_candidates(records, ["existing.com"], matcher, task3_config())
        assert len(candidates) == 1
        assert candidates[0]["target"] == "new.com/buy/plan"
        assert candidates[0]["level"] == "page"

    def test_a_zero_traffic_relevant_page_still_becomes_a_page_entry(self, tmp_path):
        matcher = matcher_for(tmp_path, ["existing.com"])
        records = [record("new.com/buy/plan", 80, 0)]
        candidates = build_candidates(records, ["existing.com"], matcher, task3_config())
        assert len(candidates) == 1
        assert candidates[0]["level"] == "page"
        assert candidates[0]["score"] == 80
        assert "score 80" in candidates[0]["reason"]

    def test_a_domain_with_two_relevant_pages_becomes_a_site_entry(self, tmp_path):
        matcher = matcher_for(tmp_path, ["existing.com"])
        records = [record("new.com/buy/plan", 80, 100, band="relevant"),
                   record("new.com/finance/loan", 80, 100, band="relevant")]
        candidates = build_candidates(records, ["existing.com"], matcher, task3_config())
        targets = {c["target"]: c for c in candidates}
        assert "new.com" in targets
        assert targets["new.com"]["level"] == "site"

    def test_a_section_is_used_when_the_site_is_not_clean_enough(self, tmp_path):
        matcher = matcher_for(tmp_path, ["existing.com"])
        records = [record("new.com/buy/plan", 80, 100, band="relevant"),
                   record("new.com/buy/other", 80, 100, band="relevant"),
                   record("new.com/news/celebrity", 0, 500, band="irrelevant")]
        candidates = build_candidates(records, ["existing.com"], matcher, task3_config())
        targets = {c["target"]: c for c in candidates}
        assert "new.com" not in targets
        assert "new.com/buy" in targets
        assert targets["new.com/buy"]["level"] == "section"

    def test_irrelevant_pages_never_produce_a_candidate(self, tmp_path):
        matcher = matcher_for(tmp_path, ["existing.com"])
        records = [record("new.com/news/celebrity", 5, 100, band="irrelevant")]
        assert build_candidates(records, ["existing.com"], matcher, task3_config()) == []

    def test_a_candidate_that_already_exists_is_dropped(self, tmp_path):
        matcher = matcher_for(tmp_path, ["new.com/buy/plan"])
        records = [record("new.com/buy/plan", 80, 100, band="relevant")]
        assert build_candidates(records, ["new.com/buy/plan"], matcher, task3_config()) == []

    def test_the_same_candidate_is_not_proposed_twice(self, tmp_path):
        matcher = matcher_for(tmp_path, ["existing.com"])
        records = [record("new.com/buy/plan", 80, 100, band="relevant"),
                   record("new.com/buy/other", 80, 100, band="relevant")]
        candidates = build_candidates(records, ["existing.com"], matcher, task3_config())
        targets = [c["target"] for c in candidates]
        assert len(targets) == len(set(targets))

    def test_the_candidates_are_ranked_by_relevance_then_traffic(self, tmp_path):
        matcher = matcher_for(tmp_path, ["existing.com"])
        records = [record("a.com/x", 90, 10, band="relevant"),
                   record("b.com/x", 80, 1000, band="relevant"),
                   record("c.com/x", 80, 100, band="relevant")]
        candidates = build_candidates(records, ["existing.com"], matcher, task3_config())
        # 90 first; then the two 80s, the busier one first
        assert [c["target"] for c in candidates] == ["a.com/x", "b.com/x", "c.com/x"]

    def test_the_reason_names_the_numbers(self, tmp_path):
        matcher = matcher_for(tmp_path, ["existing.com"])
        records = [record("new.com/buy/plan", 80, 100, band="relevant")]
        candidate = build_candidates(records, ["existing.com"], matcher,
                                     task3_config())[0]
        assert "100 sampled request" in candidate["reason"]
        assert "one page is not enough" in candidate["reason"]

    def test_a_broader_candidate_says_which_entry_it_would_cover(self, tmp_path):
        matcher = matcher_for(tmp_path, ["new.com/buy"])
        records = [record("new.com/buy/plan", 80, 100, band="relevant"),
                   record("new.com/buy/other", 80, 100, band="relevant"),
                   record("new.com/news/celebrity", 0, 500, band="irrelevant")]
        candidates = build_candidates(records, ["new.com/buy"], matcher, task3_config())
        assert candidates == []      # the site is not clean enough, and the section exists

    def test_a_site_candidate_names_the_entries_it_would_swallow(self, tmp_path):
        matcher = matcher_for(tmp_path, ["new.com/buy"])
        records = [record("new.com/buy/plan", 80, 100, band="relevant"),
                   record("new.com/finance/loan", 80, 100, band="relevant")]
        candidates = build_candidates(records, ["new.com/buy"], matcher, task3_config())
        assert len(candidates) == 1
        assert candidates[0]["swallows"] == ["new.com/buy"]
        assert "new.com/buy" in candidates[0]["reason"]


# --------------------------------------------------------------------------------------
# The review queue
# --------------------------------------------------------------------------------------
class TestReviewQueue:
    def test_a_review_band_url_goes_to_the_queue(self, tmp_path):
        matcher = matcher_for(tmp_path, ["existing.com"])
        records = [record("x.com/thing", 55, 100, band="review")]
        queue = review_candidates(records, matcher, task3_config())
        assert len(queue) == 1
        assert queue[0]["url"] == "x.com/thing"
        assert queue[0]["reason_for_review"]
        assert queue[0]["missing_evidence"]
        assert queue[0]["what_to_check"]

    def test_an_irrelevant_url_with_good_evidence_is_not_reviewed(self, tmp_path):
        matcher = matcher_for(tmp_path, ["existing.com"])
        records = [record("x.com/thing", 5, 100, band="irrelevant")]
        assert review_candidates(records, matcher, task3_config()) == []

    def test_an_irrelevant_url_without_evidence_is_reviewed(self, tmp_path):
        matcher = matcher_for(tmp_path, ["existing.com"])
        records = [record("x.com/thing", 5, 100, band="irrelevant", uncertain=True,
                          crawl_status="fetch_failed")]
        queue = review_candidates(records, matcher, task3_config())
        assert len(queue) == 1
        assert "no usable evidence" in queue[0]["reason_for_review"]

    def test_an_opaque_url_says_so(self, tmp_path):
        matcher = matcher_for(tmp_path, ["existing.com"])
        records = [record("x.com/a3f9b2", 5, 100, band="irrelevant", uncertain=True,
                          crawl_status="skipped_budget", is_opaque=True)]
        queue = review_candidates(records, matcher, task3_config())
        assert "says nothing about the page" in queue[0]["missing_evidence"]

    def test_the_queue_names_the_site_and_the_section(self, tmp_path):
        matcher = matcher_for(tmp_path, ["existing.com"])
        records = [record("x.com/buy/plan", 55, 100, band="review")]
        queue = review_candidates(records, matcher, task3_config())
        assert queue[0]["host"] == "x.com"
        assert queue[0]["section"] == "x.com/buy"
