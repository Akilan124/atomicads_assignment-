"""Task 2 safety regressions for review-driven changes."""
import csv

import pytest

from config_loader import load_config
from matcher import TargetMatcher
from task2_rules import Task2Index, aggregate_covered, analyze_target, band_of
from url_features import DEFAULT_CONFIG_PATH


PRODUCTION = load_config(DEFAULT_CONFIG_PATH)
SAMPLE = load_config("config/campaign.sample.yaml")
NAMED_TARGETS = (
    "nar.realtor/research-and-statistics",
    "nahb.org/blog",
    "newhomesource.com/resourcecenter",
)


def _record(url, target, score=0, sampled_count=105, uncertain=False,
            review_required=False):
    return {
        "url": url,
        "sampled_count": sampled_count,
        "score": score,
        "scored_from": "url",
        "matched_target": target,
        "band": band_of(score, PRODUCTION["task2"]),
        "uncertain": uncertain,
        "review_required": review_required,
        "crawl_status": "fetch_failed" if uncertain else "not_candidate",
        "is_opaque": False,
    }


def _matcher(tmp_path, targets):
    path = tmp_path / "targets.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["target"])
        writer.writerows((target,) for target in targets)
    return TargetMatcher(str(path))


@pytest.mark.parametrize("target", NAMED_TARGETS)
def test_named_target_is_not_removed_from_one_low_score(tmp_path, target):
    matcher = _matcher(tmp_path, [target])
    records = [_record(f"{target}/page", target, score=0, sampled_count=105)]
    analysis = analyze_target(target, records, [target], PRODUCTION["task2"], matcher)

    assert analysis["decision"]["decision"] == "REVIEW"
    assert "Not enough evidence" in analysis["decision"]["reason_for_review"]


def test_one_low_url_cannot_remove_even_in_sample_config(tmp_path):
    target = "example.com/blog"
    matcher = _matcher(tmp_path, [target])
    records = [_record(f"{target}/one", target, score=0, sampled_count=100)]
    analysis = analyze_target(target, records, [target], SAMPLE["task2"], matcher)

    assert analysis["decision"]["decision"] == "REVIEW"


def test_repeated_irrelevant_evidence_becomes_human_approved_candidate(tmp_path):
    target = "example.com/blog"
    matcher = _matcher(tmp_path, [target])
    records = [
        _record(f"{target}/one", target, score=0, sampled_count=100),
        _record(f"{target}/two", target, score=5, sampled_count=100),
    ]
    analysis = analyze_target(target, records, [target], SAMPLE["task2"], matcher)

    assert analysis["decision"]["decision"] == "REMOVE"
    assert "human approval required" in analysis["decision"]["decision_reason"]


def test_uncertain_traffic_is_not_removal_evidence(tmp_path):
    target = "example.com/blog"
    matcher = _matcher(tmp_path, [target])
    records = [
        _record(f"{target}/one", target, score=0, sampled_count=100, uncertain=True),
        _record(f"{target}/two", target, score=0, sampled_count=100, uncertain=True),
    ]
    analysis = analyze_target(target, records, [target], SAMPLE["task2"], matcher)

    assert analysis["decision"]["decision"] == "REVIEW"


def test_normalized_duplicate_urls_do_not_count_as_two_pages(tmp_path):
    target = "example.com/blog"
    matcher = _matcher(tmp_path, [target])
    records = [
        _record("example.com/blog/one", target, score=0, sampled_count=100),
        _record("https://www.example.com/blog/one/", target, score=0,
                sampled_count=100),
    ]
    analysis = analyze_target(target, records, [target], SAMPLE["task2"], matcher)

    assert analysis["metrics"]["distinct_url_count"] == 1
    assert analysis["decision"]["decision"] == "REVIEW"


def test_conflicting_task1_evidence_blocks_removal(tmp_path):
    target = "example.com/blog"
    matcher = _matcher(tmp_path, [target])
    records = [
        _record(f"{target}/one", target, score=0, sampled_count=100,
                review_required=True),
        _record(f"{target}/two", target, score=0, sampled_count=100,
                review_required=True),
    ]
    analysis = analyze_target(target, records, [target], SAMPLE["task2"], matcher)

    assert analysis["decision"]["decision"] == "REVIEW"
    assert "Conflicting evidence" in analysis["decision"]["reason_for_review"]
    assert analysis["metrics"]["conflict_url_count"] == 2


def test_relevant_page_prevents_removal(tmp_path):
    target = "example.com/blog"
    matcher = _matcher(tmp_path, [target])
    records = [
        _record(f"{target}/relevant", target, score=80, sampled_count=100),
        _record(f"{target}/noise", target, score=0, sampled_count=100),
    ]
    analysis = analyze_target(target, records, [target], SAMPLE["task2"], matcher)

    assert analysis["decision"]["decision"] == "REVIEW"


def test_task2_index_matches_uncached_covered_metrics(tmp_path):
    targets = ["example.com", "example.com/buy"]
    matcher = _matcher(tmp_path, targets)
    records = [
        _record("example.com/buy/home", "example.com/buy", score=80, sampled_count=100),
        _record("example.com/news", "example.com", score=10, sampled_count=40),
    ]
    index = Task2Index(records, targets, matcher)
    cached = aggregate_covered("example.com", records, matcher, index)
    uncached = aggregate_covered("example.com", records, matcher)
    assert cached == uncached
