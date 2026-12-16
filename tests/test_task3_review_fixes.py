"""Task 3 recall and safety regressions. Examples are inputs, not ground truth."""
import csv

import pytest

from matcher import TargetMatcher
from task3_rules import build_candidates, group_context, review_candidates
from task3_outputs import (CANDIDATE_COLUMNS, RECOMMENDATION_COLUMNS, REVIEW_COLUMNS,
                           build_candidate_rows, build_recommendation_rows,
                           expected_recommendation_metrics,
                           validate_alias_status_consistency, validate_task3_outputs,
                           write_csv)


NAMED_EXAMPLES = (
    "smalltownhomeblog.com/buying/first-home-checklist",
    "mortgagehelpdesk.org/guides/fixed-vs-adjustable",
    "budgetmortgageblog.org/loan/preapproval-steps",
)


def _config():
    return {
        "site": {
            "min_relevant_urls": 2,
            "min_relevant_sampled_count": 50,
            "min_relevant_traffic_share": 0.70,
            "max_uncertain_traffic_share": 0.30,
        },
        "section": {
            "min_relevant_urls": 2,
            "min_relevant_sampled_count": 50,
            "min_relevant_traffic_share": 0.70,
            "max_uncertain_traffic_share": 0.30,
        },
    }


def _record(url, score=88, sampled_count=90, uncertain=False,
            review_required=False, band="relevant"):
    return {
        "url": url,
        "score": score,
        "sampled_count": sampled_count,
        "band": band,
        "uncertain": uncertain,
        "review_required": review_required,
        "crawl_status": "fetch_failed" if uncertain else "not_candidate",
        "is_opaque": False,
        "scored_from": "url",
    }


def _matcher(tmp_path, targets=("existing.com",)):
    path = tmp_path / "targets.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["target"])
        writer.writerows((target,) for target in targets)
    return TargetMatcher(str(path))


@pytest.mark.parametrize("url", NAMED_EXAMPLES)
def test_semantic_only_relevant_page_becomes_page_add(tmp_path, url):
    matcher = _matcher(tmp_path)
    records = [_record(url)]
    candidates = build_candidates(records, ["existing.com"], matcher, _config())

    assert len(candidates) == 1
    assert candidates[0]["target"] == url
    assert candidates[0]["level"] == "page"
    assert candidates[0]["supporting_urls"] == [url]


def test_one_page_never_promotes_a_site_or_section(tmp_path):
    matcher = _matcher(tmp_path)
    records = [_record("new.com/buy/plan")]
    candidates = build_candidates(records, ["existing.com"], matcher, _config())

    assert len(candidates) == 1
    assert candidates[0]["level"] == "page"


def test_two_certain_pages_can_support_a_section(tmp_path):
    matcher = _matcher(tmp_path)
    records = [
        _record("new.com/buy/plan"),
        _record("new.com/buy/other"),
        _record("new.com/news/noise", score=0, band="irrelevant"),
    ]
    candidates = build_candidates(records, ["existing.com"], matcher, _config())

    assert len(candidates) == 1
    assert candidates[0]["target"] == "new.com/buy"
    assert candidates[0]["level"] == "section"
    assert len(candidates[0]["supporting_urls"]) == 2


def test_uncertain_relevant_page_stays_in_review(tmp_path):
    matcher = _matcher(tmp_path)
    records = [_record("new.com/buy/plan", uncertain=True)]
    candidates = build_candidates(records, ["existing.com"], matcher, _config())
    queue = review_candidates(records, matcher, _config())

    assert candidates == []
    assert [row["url"] for row in queue] == ["new.com/buy/plan"]


def test_conflicting_relevant_page_stays_in_review(tmp_path):
    matcher = _matcher(tmp_path)
    records = [_record("new.com/buy/plan", review_required=True)]
    candidates = build_candidates(records, ["existing.com"], matcher, _config())
    queue = review_candidates(records, matcher, _config())

    assert candidates == []
    assert "conflicting" in queue[0]["reason_for_review"]


def test_uncertain_page_does_not_count_toward_section_support(tmp_path):
    matcher = _matcher(tmp_path)
    records = [
        _record("new.com/buy/plan"),
        _record("new.com/buy/other", uncertain=True),
    ]
    candidates = build_candidates(records, ["existing.com"], matcher, _config())

    assert len(candidates) == 1
    assert candidates[0]["level"] == "page"
    assert len(candidates[0]["supporting_urls"]) == 1


def test_normalized_duplicate_candidates_are_not_repeated_or_counted_twice(tmp_path):
    matcher = _matcher(tmp_path)
    records = [
        _record("new.com/buy/plan"),
        _record("https://www.new.com/buy/plan/"),
    ]
    candidates = build_candidates(records, ["existing.com"], matcher, _config())

    assert len(candidates) == 1
    assert candidates[0]["level"] == "page"
    assert candidates[0]["supporting_urls"] == ["new.com/buy/plan"]
    assert candidates[0]["metrics"]["certain_relevant_distinct_count"] == 1


def test_normalized_duplicate_spellings_receive_the_same_add_decision(tmp_path):
    matcher = _matcher(tmp_path)
    records = [
        _record("new.com/buy/plan"),
        _record("https://www.new.com/buy/plan/"),
    ]
    candidates = build_candidates(records, ["existing.com"], matcher, _config())
    review = review_candidates(records, matcher, _config())
    from task3_rules import group_context

    rows = build_candidate_rows(
        records, candidates, review, group_context(records, matcher), {}, matcher)
    assert len(candidates) == 1
    assert candidates[0]["supporting_urls"] == ["new.com/buy/plan"]
    assert {row["url"]: row["status"] for row in rows} == {
        "new.com/buy/plan": "ADD",
        "https://www.new.com/buy/plan/": "ADD",
    }


def test_uncertain_alias_cannot_coexist_with_an_add(tmp_path):
    matcher = _matcher(tmp_path)
    records = [
        _record("new.com/buy/plan"),
        _record("https://www.new.com/buy/plan/", uncertain=True),
    ]
    candidates = build_candidates(records, ["existing.com"], matcher, _config())
    review = review_candidates(records, matcher, _config())
    from task3_rules import group_context

    rows = build_candidate_rows(
        records, candidates, review, group_context(records, matcher), {}, matcher)

    assert candidates == []
    assert {row["url"]: row["status"] for row in rows} == {
        "new.com/buy/plan": "REVIEW",
        "https://www.new.com/buy/plan/": "REVIEW",
    }
    assert {row["url"]: row["uncertain"] for row in rows} == {
        "new.com/buy/plan": True,
        "https://www.new.com/buy/plan/": True,
    }


def test_mixed_alias_statuses_fail_runtime_validation(tmp_path):
    matcher = _matcher(tmp_path)
    errors = validate_alias_status_consistency([
        {"url": "new.com/buy/plan", "status": "ADD",
         "uncertain": "False", "review_required": "False"},
        {"url": "https://www.new.com/buy/plan/", "status": "REVIEW",
         "uncertain": "False", "review_required": "False"},
    ], matcher)

    assert any("different statuses" in error for error in errors)


def test_aliases_cannot_support_different_candidates(tmp_path):
    matcher = _matcher(tmp_path)
    errors = validate_alias_status_consistency([
        {"url": "new.com/buy/plan", "status": "ADD",
         "recommended_target": "new.com/buy", "recommended_level": "section",
         "uncertain": "False", "review_required": "False"},
        {"url": "https://www.new.com/buy/plan/", "status": "ADD",
         "recommended_target": "other.com/buy", "recommended_level": "section",
         "uncertain": "False", "review_required": "False"},
    ], matcher)

    assert any("different candidates" in error for error in errors)


def test_every_missed_url_has_exactly_one_audit_row(tmp_path):
    matcher = _matcher(tmp_path)
    records = [
        _record("new.com/buy/plan"),
        _record("new.com/news/noise", score=5, band="irrelevant"),
        _record("new.com/other/review", score=55, band="review"),
    ]
    candidates = build_candidates(records, ["existing.com"], matcher, _config())
    review = review_candidates(records, matcher, _config())
    from task3_rules import group_context

    rows = build_candidate_rows(
        records, candidates, review, group_context(records, matcher), {}, matcher)
    assert len(rows) == len(records)
    assert len({row["url"] for row in rows}) == len(records)
    assert {row["status"] for row in rows} <= {"ADD", "REVIEW", "REJECT", "COVERED"}


def test_normalized_alias_traffic_is_summed_once_and_score_is_weighted(tmp_path):
    matcher = _matcher(tmp_path)
    records = [
        _record("new.com/buy/plan", score=90, sampled_count=60),
        _record("https://www.new.com/buy/plan/", score=70, sampled_count=40),
    ]

    def run(input_records):
        candidates = build_candidates(
            input_records, ["existing.com"], matcher, _config())
        review = review_candidates(input_records, matcher, _config())
        rows = build_candidate_rows(
            input_records, candidates, review,
            group_context(input_records, matcher), {}, matcher)
        recommendations = build_recommendation_rows(candidates)
        return candidates, review, rows, recommendations

    forward = run(records)
    reversed_result = run(list(reversed(records)))

    # Logical decisions and metrics do not depend on which alias arrived first.
    assert forward[0] == reversed_result[0]
    assert forward[1] == reversed_result[1]
    assert ({row["url"]: row for row in forward[2]} ==
            {row["url"]: row for row in reversed_result[2]})
    assert forward[3] == reversed_result[3]

    candidate = forward[0][0]
    assert candidate["target"] == "new.com/buy/plan"
    assert candidate["score"] == 82
    assert candidate["metrics"]["sampled_count"] == 100
    assert candidate["metrics"]["weighted_score"] == 82
    assert candidate["metrics"]["certain_relevant_distinct_count"] == 1
    assert candidate["supporting_urls"] == ["new.com/buy/plan"]
    assert set(candidate["supporting_variants"]) == {
        "new.com/buy/plan", "https://www.new.com/buy/plan/",
    }

    recommendation = forward[3][0]
    assert recommendation["score"] == "82"
    assert recommendation["url_count"] == 1
    assert recommendation["sampled_count"] == 100

    audit_rows = forward[2]
    assert len(audit_rows) == 2
    assert {row["url"]: row["sampled_count"] for row in audit_rows} == {
        "new.com/buy/plan": 60,
        "https://www.new.com/buy/plan/": 40,
    }
    assert {row["status"] for row in audit_rows} == {"ADD"}
    assert {row["recommended_target"] for row in audit_rows} == {
        "new.com/buy/plan",
    }
    assert {row["site_certain_relevant_sampled_count"] for row in audit_rows} == {100}
    assert {row["section_certain_relevant_sampled_count"] for row in audit_rows} == {100}

    assert expected_recommendation_metrics(
        recommendation, audit_rows, matcher) == {
            "score": 82,
            "url_count": 1,
            "sampled_count": 100,
        }

    write_csv(str(tmp_path / "task3_candidate_audit.csv"),
              CANDIDATE_COLUMNS, audit_rows)
    write_csv(str(tmp_path / "task3_recommendations.csv"),
              RECOMMENDATION_COLUMNS, [recommendation])
    write_csv(str(tmp_path / "task3_review_queue.csv"), REVIEW_COLUMNS, [])
    validation = validate_task3_outputs(
        str(tmp_path), ["existing.com"],
        {"new.com/buy/plan": 60, "https://www.new.com/buy/plan/": 40},
        matcher, check_report=False)

    assert validation["valid"], validation["errors"]
