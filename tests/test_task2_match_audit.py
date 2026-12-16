"""
Phase B tests: the Task 2 loader, its validation, the per-URL records and the
additive `all_matching_targets()` method.

Every example is hand-built and tiny, so each expected number can be checked by
hand. No network, no model, no Task 1 scoring.

Run just this file:
    python -m pytest tests/test_task2_match_audit.py -v
"""
import copy
import csv
import json
import os

import pytest

from matcher import TargetMatcher
from task2_match_audit import (build_url_records, get_task2_config, load_task2_inputs,
                               validate_task2_config)
from task2_rules import band_of, uncertain_from_status

# The thresholds used by these tests. They mirror config/campaign.yaml.
TEST_CONFIG = {
    "scoring": {"relevant_min": 70, "review_min": 40},
    "task2": {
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
    },
}


# --------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------
def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def audit_record(url, crawl_status="not_candidate", is_opaque=False):
    return {"url": url, "crawl_status": crawl_status, "is_opaque": is_opaque}


def build_project(tmp_path, targets, match_rows, scored_rows=None, audit_records=None,
                  scored_header=None, audit_present=True):
    """
    Create a tiny Task 1 output set. Returns (data_dir, output_dir).

    match_rows     [(url, sampled_count)]
    scored_rows    [(url, score, scored_from, matched_target)] - reason is filled in
    audit_records  [audit dicts]
    """
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "outputs"
    data_dir.mkdir()
    output_dir.mkdir()

    write_csv(data_dir / "target_list.csv", ["target"], [(t,) for t in targets])
    write_csv(data_dir / "match_log.csv", ["url", "sampled_count"], match_rows)

    if scored_rows is None:
        scored_rows = [(url, 80, "url", targets[0]) for url, _ in match_rows]
    header = scored_header or ["url", "score", "scored_from", "reason", "matched_target"]
    rows = [(url, score, scored_from, "test", target) for url, score, scored_from, target in scored_rows]
    write_csv(output_dir / "scored_matches.csv", header, rows)

    if audit_present:
        records = audit_records
        if records is None:
            records = [audit_record(url) for url, _ in match_rows]
        with open(output_dir / "audit.jsonl", "w", encoding="utf-8") as f:
            f.write(json.dumps({"total_urls": len(records)}) + "\n")
            for record in records:
                f.write(json.dumps(record) + "\n")

    return str(data_dir), str(output_dir)


def load(tmp_path, **kwargs):
    """Build a project and load it. Returns (inputs, records)."""
    data_dir, output_dir = build_project(tmp_path, **kwargs)
    inputs = load_task2_inputs(data_dir, output_dir, TEST_CONFIG)
    records = build_url_records(inputs, inputs["task2_config"]) if inputs["validation"]["valid"] else []
    return inputs, records


def errors_of(inputs):
    return " | ".join(inputs["validation"]["errors"])


# --------------------------------------------------------------------------------------
# matcher.all_matching_targets - additive helper
# --------------------------------------------------------------------------------------
@pytest.fixture
def matcher(tmp_path):
    path = tmp_path / "targets.csv"
    write_csv(path, ["target"], [(t,) for t in [
        "example.com",
        "example.com/buy",
        "example.com/tech",
        "example.com/technology",
        "news.example.com",
    ]])
    return TargetMatcher(str(path))


class TestAllMatchingTargets:
    def test_returns_every_matching_target_shortest_first(self, matcher):
        hits = matcher.all_matching_targets("example.com/buy/home")
        assert hits == ["example.com", "example.com/buy"]

    def test_exact_url_matches_itself(self, matcher):
        assert matcher.all_matching_targets("example.com/buy") == ["example.com", "example.com/buy"]

    def test_slash_boundary_is_respected(self, matcher):
        """example.com/tech must not match example.com/technology."""
        hits = matcher.all_matching_targets("example.com/technology/x")
        assert "example.com/tech" not in hits
        assert "example.com/technology" in hits

    def test_hostname_boundary_is_respected(self, tmp_path):
        """example.com must not match example.community/x."""
        path = tmp_path / "targets.csv"
        write_csv(path, ["target"], [("example.com",)])
        m = TargetMatcher(str(path))
        assert m.all_matching_targets("example.community/x") == []

    def test_subdomain_is_not_matched_by_the_parent(self, matcher):
        assert matcher.all_matching_targets("news.example.com/x") == ["news.example.com"]

    def test_no_match_returns_an_empty_list(self, matcher):
        assert matcher.all_matching_targets("unknownsite.com/page") == []

    def test_existing_match_behaviour_is_unchanged(self, matcher):
        """match() still returns only the single longest match."""
        result = matcher.match("example.com/buy/home")
        assert result.matched is True
        assert result.matched_target == "example.com/buy"


# --------------------------------------------------------------------------------------
# The join: one record per match-log URL
# --------------------------------------------------------------------------------------
class TestUrlRecords:
    def test_records_are_built_for_every_match_url(self, tmp_path):
        inputs, records = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 100), ("example.com/b", 20)],
        )
        assert inputs["validation"]["valid"], errors_of(inputs)
        assert len(records) == 2
        assert [r["url"] for r in records] == ["example.com/a", "example.com/b"]

    def test_traffic_comes_from_the_match_log(self, tmp_path):
        inputs, records = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 100)],
        )
        assert records[0]["sampled_count"] == 100

    def test_matched_target_is_taken_from_task_1(self, tmp_path):
        """Task 2 never re-matches: it uses the matched_target column."""
        inputs, records = load(
            tmp_path,
            targets=["example.com", "example.com/buy"],
            match_rows=[("example.com/buy/x", 100)],
            scored_rows=[("example.com/buy/x", 80, "url", "example.com/buy")],
        )
        assert records[0]["matched_target"] == "example.com/buy"

    def test_band_boundaries(self, tmp_path):
        inputs, records = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10), ("example.com/b", 10), ("example.com/c", 10)],
            scored_rows=[("example.com/a", 70, "url", "example.com"),
                         ("example.com/b", 40, "url", "example.com"),
                         ("example.com/c", 39, "url", "example.com")],
        )
        assert [r["band"] for r in records] == ["relevant", "review", "irrelevant"]

    def test_opaque_flag_comes_from_the_audit(self, tmp_path):
        inputs, records = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/x8bk2a1", 10)],
            audit_records=[audit_record("example.com/x8bk2a1", "fetch_failed", is_opaque=True)],
        )
        assert records[0]["is_opaque"] is True


# --------------------------------------------------------------------------------------
# Uncertainty mapping - the five crawl statuses
# --------------------------------------------------------------------------------------
class TestUncertaintyMapping:
    def test_success_is_not_uncertain(self):
        assert uncertain_from_status("success") is False

    def test_not_candidate_is_not_uncertain(self):
        assert uncertain_from_status("not_candidate") is False

    def test_skipped_budget_is_uncertain(self):
        assert uncertain_from_status("skipped_budget") is True

    def test_fetch_failed_is_uncertain(self):
        assert uncertain_from_status("fetch_failed") is True

    def test_insufficient_content_is_uncertain(self):
        assert uncertain_from_status("insufficient_content") is True

    def test_unknown_status_raises(self):
        with pytest.raises(ValueError):
            uncertain_from_status("something_else")

    def test_record_uses_the_audit_mapping(self, tmp_path):
        inputs, records = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10), ("example.com/b", 10)],
            audit_records=[audit_record("example.com/a", "skipped_budget"),
                           audit_record("example.com/b", "success")],
        )
        uncertain = {r["url"]: r["uncertain"] for r in records}
        assert uncertain["example.com/a"] is True
        assert uncertain["example.com/b"] is False


# --------------------------------------------------------------------------------------
# Strict validation - every problem stops the run
# --------------------------------------------------------------------------------------
class TestValidation:
    def test_a_clean_project_passes(self, tmp_path):
        inputs, _ = load(tmp_path, targets=["example.com"], match_rows=[("example.com/a", 10)])
        assert inputs["validation"]["valid"], errors_of(inputs)
        assert inputs["validation"]["errors"] == []

    def test_missing_scored_url_is_an_error(self, tmp_path):
        inputs, _ = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10), ("example.com/b", 10)],
            scored_rows=[("example.com/a", 80, "url", "example.com")],
        )
        assert not inputs["validation"]["valid"]
        assert "no scored row" in errors_of(inputs)

    def test_duplicate_scored_url_is_an_error(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path, targets=["example.com"], match_rows=[("example.com/a", 10)])
        # write the same URL twice
        write_csv(os.path.join(output_dir, "scored_matches.csv"),
                  ["url", "score", "scored_from", "reason", "matched_target"],
                  [("example.com/a", 80, "url", "test", "example.com"),
                   ("example.com/a", 80, "url", "test", "example.com")])
        inputs = load_task2_inputs(data_dir, output_dir, TEST_CONFIG)
        assert not inputs["validation"]["valid"]
        assert "duplicate url" in errors_of(inputs)

    def test_extra_scored_url_is_an_error(self, tmp_path):
        inputs, _ = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10)],
            scored_rows=[("example.com/a", 80, "url", "example.com"),
                         ("example.com/other", 80, "url", "example.com")],
        )
        assert not inputs["validation"]["valid"]
        assert "not in the match log" in errors_of(inputs)

    def test_unknown_matched_target_is_an_error(self, tmp_path):
        inputs, _ = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10)],
            scored_rows=[("example.com/a", 80, "url", "invented.com/x")],
        )
        assert not inputs["validation"]["valid"]
        assert "not in target_list.csv" in errors_of(inputs)

    def test_empty_matched_target_is_an_error(self, tmp_path):
        inputs, _ = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10)],
            scored_rows=[("example.com/a", 80, "url", "")],
        )
        assert not inputs["validation"]["valid"]
        assert "empty matched_target" in errors_of(inputs)

    def test_score_out_of_range_is_an_error(self, tmp_path):
        inputs, _ = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10)],
            scored_rows=[("example.com/a", 120, "url", "example.com")],
        )
        assert not inputs["validation"]["valid"]
        assert "score out of range" in errors_of(inputs)

    def test_non_integer_score_is_an_error(self, tmp_path):
        inputs, _ = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10)],
            scored_rows=[("example.com/a", "high", "url", "example.com")],
        )
        assert not inputs["validation"]["valid"]
        assert "score is not an integer" in errors_of(inputs)

    def test_negative_sampled_count_is_an_error(self, tmp_path):
        inputs, _ = load(tmp_path, targets=["example.com"], match_rows=[("example.com/a", -5)])
        assert not inputs["validation"]["valid"]
        assert "negative sampled_count" in errors_of(inputs)

    def test_non_integer_sampled_count_is_an_error(self, tmp_path):
        inputs, _ = load(tmp_path, targets=["example.com"], match_rows=[("example.com/a", "many")])
        assert not inputs["validation"]["valid"]
        assert "sampled_count is not an integer" in errors_of(inputs)

    def test_missing_column_is_an_error(self, tmp_path):
        inputs, _ = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10)],
            scored_header=["url", "score", "scored_from", "reason"],   # no matched_target
        )
        assert not inputs["validation"]["valid"]
        assert "missing column 'matched_target'" in errors_of(inputs)

    def test_invalid_scored_from_is_an_error(self, tmp_path):
        inputs, _ = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10)],
            scored_rows=[("example.com/a", 80, "magic", "example.com")],
        )
        assert not inputs["validation"]["valid"]
        assert "invalid scored_from" in errors_of(inputs)

    def test_duplicate_target_is_an_error(self, tmp_path):
        inputs, _ = load(tmp_path, targets=["example.com", "example.com"],
                         match_rows=[("example.com/a", 10)])
        assert not inputs["validation"]["valid"]
        assert "duplicate target" in errors_of(inputs)

    def test_missing_input_file_is_an_error(self, tmp_path):
        data_dir, output_dir = build_project(tmp_path, targets=["example.com"],
                                             match_rows=[("example.com/a", 10)])
        os.remove(os.path.join(data_dir, "match_log.csv"))
        inputs = load_task2_inputs(data_dir, output_dir, TEST_CONFIG)
        assert not inputs["validation"]["valid"]
        assert "file not found" in errors_of(inputs)

    def test_duplicate_url_in_the_match_log_is_an_error(self, tmp_path):
        inputs, _ = load(tmp_path, targets=["example.com"],
                         match_rows=[("example.com/a", 10), ("example.com/a", 20)])
        assert not inputs["validation"]["valid"]
        assert "duplicate url" in errors_of(inputs)


# --------------------------------------------------------------------------------------
# Audit trail rules
# --------------------------------------------------------------------------------------
class TestAuditValidation:
    def test_duplicate_audit_record_stops_the_run(self, tmp_path):
        inputs, _ = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10)],
            audit_records=[audit_record("example.com/a"), audit_record("example.com/a")],
        )
        assert not inputs["validation"]["valid"]
        assert "duplicate audit record" in errors_of(inputs)

    def test_missing_audit_record_stops_the_run(self, tmp_path):
        inputs, _ = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10), ("example.com/b", 10)],
            audit_records=[audit_record("example.com/a")],
        )
        assert not inputs["validation"]["valid"]
        assert "no audit record" in errors_of(inputs)

    def test_unknown_crawl_status_stops_the_run(self, tmp_path):
        inputs, _ = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10)],
            audit_records=[audit_record("example.com/a", "weird_status")],
        )
        assert not inputs["validation"]["valid"]
        assert "unknown crawl_status" in errors_of(inputs)

    def test_extra_audit_records_are_ignored_and_counted(self, tmp_path):
        """Audit records for URLs outside the match log are ignored, not merged."""
        inputs, _ = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10)],
            audit_records=[audit_record("example.com/a"),
                           audit_record("other.com/miss-url")],
        )
        assert inputs["validation"]["valid"], errors_of(inputs)
        assert inputs["audit_ignored"] == 1
        assert inputs["validation"]["stats"]["audit_records_ignored"] == 1
        assert "not match-log URLs" in " | ".join(inputs["validation"]["warnings"])

    def test_opaque_url_with_not_candidate_is_reported(self, tmp_path):
        inputs, _ = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/x8bk2a1", 10)],
            audit_records=[audit_record("example.com/x8bk2a1", "not_candidate", is_opaque=True)],
        )
        warnings = " | ".join(inputs["validation"]["warnings"])
        assert "opaque URL" in warnings

    def test_audit_absent_falls_back_to_scored_from(self, tmp_path):
        """Without audit.jsonl only a failed crawl can be spotted."""
        inputs, records = load(
            tmp_path,
            targets=["example.com"],
            match_rows=[("example.com/a", 10), ("example.com/b", 10)],
            scored_rows=[("example.com/a", 80, "crawl_failed", "example.com"),
                         ("example.com/b", 80, "url", "example.com")],
            audit_present=False,
        )
        assert inputs["validation"]["valid"], errors_of(inputs)
        uncertain = {r["url"]: r["uncertain"] for r in records}
        assert uncertain["example.com/a"] is True
        assert uncertain["example.com/b"] is False

    def test_audit_absent_says_the_uncertain_share_is_understated(self, tmp_path):
        inputs, _ = load(tmp_path, targets=["example.com"], match_rows=[("example.com/a", 10)],
                         audit_present=False)
        warnings = " | ".join(inputs["validation"]["warnings"])
        assert "understated" in warnings


# --------------------------------------------------------------------------------------
# Config handling
# --------------------------------------------------------------------------------------
class TestTask2Config:
    def test_missing_task2_block_is_an_error(self):
        errors = validate_task2_config(get_task2_config({"scoring": {"relevant_min": 70}}))
        assert any("task2.min_urls" in e for e in errors)
        assert any("task2.remove" in e for e in errors)

    def test_missing_nested_key_is_an_error(self):
        config = {"task2": dict(TEST_CONFIG["task2"])}
        config["task2"]["remove"] = {"min_irrelevant_traffic_share": 0.7}
        errors = validate_task2_config(get_task2_config(config))
        assert any("task2.remove.max_relevant_traffic_share" in e for e in errors)

    def test_invalid_thresholds_are_errors(self):
        config = {"task2": copy.deepcopy(TEST_CONFIG["task2"])}
        config["task2"]["min_distinct_urls"] = 0
        config["task2"]["remove"]["max_relevant_url_share"] = 1.5
        config["task2"]["remove_requires_human_approval"] = False
        errors = validate_task2_config(get_task2_config(config))
        assert any("min_distinct_urls" in e for e in errors)
        assert any("max_relevant_url_share" in e for e in errors)
        assert any("remove_requires_human_approval" in e for e in errors)

    def test_a_one_page_child_threshold_is_rejected(self):
        config = {"task2": copy.deepcopy(TEST_CONFIG["task2"])}
        config["task2"]["child_section"]["min_urls"] = 1
        errors = validate_task2_config(get_task2_config(config))
        assert any("child_section.min_urls" in e for e in errors)

    def test_score_bands_fall_back_to_the_scoring_block(self):
        config = {"scoring": {"relevant_min": 65, "review_min": 35}, "task2": {}}
        task2 = get_task2_config(config)
        assert task2["relevant_score_min"] == 65
        assert task2["review_score_min"] == 35

    def test_task2_bands_win_over_the_scoring_block(self):
        config = {"scoring": {"relevant_min": 65, "review_min": 35},
                  "task2": {"relevant_score_min": 80, "review_score_min": 50}}
        task2 = get_task2_config(config)
        assert task2["relevant_score_min"] == 80
        assert task2["review_score_min"] == 50

    def test_band_of_uses_the_config(self):
        assert band_of(70, TEST_CONFIG["task2"]) == "relevant"
        assert band_of(40, TEST_CONFIG["task2"]) == "review"
        assert band_of(39, TEST_CONFIG["task2"]) == "irrelevant"
