"""
Task 3 integration tests: the loader, the validation gates, the output files.

Everything runs on tiny hand-built files: a small target list, a few miss-log
URLs and the Task 1 output files that go with them. No network, no model, no
Task 1 scoring.

Run just this file:
    python -m pytest tests/test_task3_integration.py -v
"""
import csv
import json
import os
from pathlib import Path

import pytest
import yaml

import main
from stage_provenance import TASK1_CRITICAL_OUTPUTS, write_stage_manifest
from task3_match_mining import (build_url_records, get_task3_config, load_task3_inputs,
                                run_task3, validate_task3_config)
from task3_outputs import (CANDIDATE_COLUMNS, RECOMMENDATION_COLUMNS, REVIEW_COLUMNS,
                            build_recommendation_rows, validate_task3_outputs)
from url_features import DEFAULT_CONFIG_PATH

REPO = Path(__file__).resolve().parents[1]

MISS_HEADER = ["url", "score", "scored_from", "reason"]


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def read_csv(path):
    """Read a CSV file: the rows and the header, in that order."""
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    with open(path, newline="", encoding="utf-8") as f:
        header = next(csv.reader(f), [])
    return rows, header


def write_audit(path, records):
    """Write an audit.jsonl file: one metadata line, then one record per URL."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps({"config_version": "1.0", "model_name": "fake",
                            "timestamp": "2026-01-01T00:00:00+00:00",
                            "total_urls": len(records)}) + "\n")
        for record in records:
            f.write(json.dumps(record) + "\n")


def audit_record(url, crawl_status="not_candidate", is_opaque=False):
    return {"url": url, "crawl_status": crawl_status, "is_opaque": is_opaque}


def load_config():
    with open(DEFAULT_CONFIG_PATH) as f:
        return yaml.safe_load(f)


def build_project(tmp_path, miss_rows, scored_rows=None, audit_records=None,
                  targets=("existing.com",), write_audit_file=True):
    """
    Write a tiny Task 1 output set on disk.

    miss_rows:    [(url, sampled_count), ...]
    scored_rows:  [[url, score, scored_from, reason], ...] - defaults to one
                  URL-only score of 0 per miss-log URL
    audit_records: one record per miss-log URL - defaults to not_candidate
    """
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    out = tmp_path / "outputs"
    out.mkdir(exist_ok=True)

    write_csv(data / "target_list.csv", ["target"], [[t] for t in targets])
    write_csv(data / "match_log.csv", ["url", "sampled_count"],
              [("existing.com/page", 10)])
    write_csv(data / "miss_log.csv", ["url", "sampled_count"], list(miss_rows))

    write_csv(out / "scored_matches.csv",
              ["url", "score", "scored_from", "reason", "matched_target"],
              [["existing.com/page", 80, "url", "URL: home buying", "existing.com"]])
    if scored_rows is None:
        scored_rows = [[url, 0, "url", "URL: no target"] for url, _ in miss_rows]
    write_csv(out / "scored_misses.csv", MISS_HEADER, scored_rows)

    if audit_records is None:
        audit_records = [audit_record(url) for url, _ in miss_rows]
    if write_audit_file:
        write_audit(out / "audit.jsonl", audit_records)
        # Complete the Task 1 provenance fixture.
        (out / "data_profile.md").write_text("# fixture\n", encoding="utf-8")
        (out / "input_validation.json").write_text('{"valid": true}\n', encoding="utf-8")
        (out / "crawl_report.json").write_text('{}\n', encoding="utf-8")
        (out / "evaluation_report.json").write_text(
            '{"runtimes_seconds": {}}\n', encoding="utf-8")
        (out / "review_sample.csv").write_text("url,score\n", encoding="utf-8")
        write_csv(out / "task1_recommendations.csv", RECOMMENDATION_COLUMNS, [])
        (out / "task1_recommendation_report.md").write_text(
            "# fixture\n", encoding="utf-8")
        write_stage_manifest(str(out), "task1", load_config(), str(data),
                             TASK1_CRITICAL_OUTPUTS)
    return data, out


def simple_project(tmp_path):
    """
    Two relevant pages on one domain, one review-band page, one irrelevant page.

    new.com/buy/plan    80 relevant, 100 requests
    new.com/buy/other   80 relevant, 100 requests
    mid.com/thing       55 review band, 100 requests
    old.com/thing        5 irrelevant, 100 requests
    """
    miss_rows = [("new.com/buy/plan", 100), ("new.com/buy/other", 100),
                 ("mid.com/thing", 100), ("old.com/thing", 100)]
    scored_rows = [["new.com/buy/plan", 80, "url", "URL: new construction"],
                   ["new.com/buy/other", 80, "url", "URL: home buying"],
                   ["mid.com/thing", 55, "url", "URL: mortgage"],
                   ["old.com/thing", 5, "url", "URL: celebrity news"]]
    return build_project(tmp_path, miss_rows, scored_rows)


# --------------------------------------------------------------------------------------
# The config
# --------------------------------------------------------------------------------------
class TestConfig:
    def test_the_score_bands_come_from_the_scoring_block(self):
        config = load_config()
        task3 = get_task3_config(config)
        assert task3["relevant_score_min"] == config["scoring"]["relevant_min"]
        assert task3["review_score_min"] == config["scoring"]["review_min"]

    def test_the_task3_block_may_override_a_band(self):
        config = load_config()
        config["task3"]["relevant_score_min"] = 90
        assert get_task3_config(config)["relevant_score_min"] == 90

    def test_a_missing_threshold_is_reported(self):
        errors = validate_task3_config({"relevant_score_min": 70, "review_score_min": 40})
        assert any("site" in e for e in errors)
        assert any("section" in e for e in errors)

    def test_the_real_config_is_complete(self):
        assert validate_task3_config(get_task3_config(load_config())) == []


# --------------------------------------------------------------------------------------
# Loading and validating the inputs
# --------------------------------------------------------------------------------------
class TestInputValidation:
    def test_the_real_shape_loads(self, tmp_path):
        data, out = simple_project(tmp_path)
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert inputs["validation"]["valid"], inputs["validation"]["errors"]
        assert inputs["validation"]["stats"]["miss_urls"] == 4
        assert inputs["validation"]["stats"]["audit_records_used"] == 4

    def test_a_missing_file_is_reported(self, tmp_path):
        data, out = simple_project(tmp_path)
        os.remove(out / "scored_misses.csv")
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert not inputs["validation"]["valid"]
        assert any("scored_misses.csv" in e for e in inputs["validation"]["errors"])

    def test_a_miss_url_without_a_scored_row_is_reported(self, tmp_path):
        data, out = simple_project(tmp_path)
        rows = list(csv.reader(open(out / "scored_misses.csv", encoding="utf-8")))
        write_csv(out / "scored_misses.csv", MISS_HEADER, rows[1:-1])
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert not inputs["validation"]["valid"]
        assert any("no scored row" in e for e in inputs["validation"]["errors"])

    def test_a_scored_row_that_is_not_in_the_miss_log_is_reported(self, tmp_path):
        data, out = simple_project(tmp_path)
        rows = list(csv.reader(open(out / "scored_misses.csv", encoding="utf-8")))
        rows.append(["extra.com/x", 50, "url", "URL: extra"])
        write_csv(out / "scored_misses.csv", MISS_HEADER, rows[1:])
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert not inputs["validation"]["valid"]
        assert any("not in the miss log" in e for e in inputs["validation"]["errors"])

    def test_a_duplicate_scored_row_is_reported(self, tmp_path):
        data, out = simple_project(tmp_path)
        rows = list(csv.reader(open(out / "scored_misses.csv", encoding="utf-8")))
        rows.append(rows[1])
        write_csv(out / "scored_misses.csv", MISS_HEADER, rows[1:])
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert not inputs["validation"]["valid"]
        assert any("duplicate url" in e for e in inputs["validation"]["errors"])

    def test_a_score_out_of_range_is_reported(self, tmp_path):
        data, out = simple_project(tmp_path)
        rows = list(csv.reader(open(out / "scored_misses.csv", encoding="utf-8")))
        rows[1][1] = "180"
        write_csv(out / "scored_misses.csv", MISS_HEADER, rows[1:])
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert not inputs["validation"]["valid"]
        assert any("out of range" in e for e in inputs["validation"]["errors"])

    def test_an_invalid_scored_from_is_reported(self, tmp_path):
        data, out = simple_project(tmp_path)
        rows = list(csv.reader(open(out / "scored_misses.csv", encoding="utf-8")))
        rows[1][2] = "magic"
        write_csv(out / "scored_misses.csv", MISS_HEADER, rows[1:])
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert not inputs["validation"]["valid"]
        assert any("invalid scored_from" in e for e in inputs["validation"]["errors"])

    def test_an_empty_reason_is_reported(self, tmp_path):
        data, out = simple_project(tmp_path)
        rows = list(csv.reader(open(out / "scored_misses.csv", encoding="utf-8")))
        rows[1][3] = "  "
        write_csv(out / "scored_misses.csv", MISS_HEADER, rows[1:])
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert not inputs["validation"]["valid"]
        assert any("empty reason" in e for e in inputs["validation"]["errors"])

    def test_a_duplicate_miss_log_url_is_reported(self, tmp_path):
        data, out = build_project(tmp_path, [("a.com/x", 10), ("a.com/x", 20)],
                                  [["a.com/x", 50, "url", "URL: x"]])
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert not inputs["validation"]["valid"]
        assert any("duplicate url" in e for e in inputs["validation"]["errors"])

    def test_a_duplicate_audit_record_is_reported(self, tmp_path):
        data, out = build_project(tmp_path, [("a.com/x", 10)],
                                  [["a.com/x", 50, "url", "URL: x"]],
                                  [audit_record("a.com/x"), audit_record("a.com/x")])
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert not inputs["validation"]["valid"]
        assert any("duplicate audit record" in e for e in inputs["validation"]["errors"])

    def test_a_missing_audit_record_is_reported(self, tmp_path):
        data, out = build_project(tmp_path, [("a.com/x", 10), ("b.com/y", 20)],
                                  [["a.com/x", 50, "url", "URL: x"],
                                   ["b.com/y", 50, "url", "URL: y"]],
                                  [audit_record("a.com/x")])
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert not inputs["validation"]["valid"]
        assert any("no audit record" in e for e in inputs["validation"]["errors"])

    def test_an_unknown_crawl_status_is_reported(self, tmp_path):
        data, out = build_project(tmp_path, [("a.com/x", 10)],
                                  [["a.com/x", 50, "url", "URL: x"]],
                                  [audit_record("a.com/x", crawl_status="made_up")])
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert not inputs["validation"]["valid"]
        assert any("unknown crawl_status" in e for e in inputs["validation"]["errors"])

    def test_audit_records_that_are_not_miss_urls_are_ignored_and_counted(self, tmp_path):
        data, out = build_project(tmp_path, [("a.com/x", 10)],
                                  [["a.com/x", 50, "url", "URL: x"]],
                                  [audit_record("a.com/x"), audit_record("other.com/y")])
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert inputs["validation"]["valid"], inputs["validation"]["errors"]
        assert inputs["validation"]["stats"]["audit_records_ignored"] == 1

    def test_a_missing_audit_file_is_a_warning_not_an_error(self, tmp_path):
        data, out = build_project(tmp_path, [("a.com/x", 10)],
                                  [["a.com/x", 50, "url", "URL: x"]],
                                  write_audit_file=False)
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert inputs["validation"]["valid"], inputs["validation"]["errors"]
        assert any("audit.jsonl not found" in w for w in inputs["validation"]["warnings"])

    def test_a_duplicate_target_is_reported(self, tmp_path):
        data, out = build_project(tmp_path, [("a.com/x", 10)],
                                  [["a.com/x", 50, "url", "URL: x"]],
                                  targets=("existing.com", "existing.com"))
        inputs = load_task3_inputs(str(data), str(out), load_config())
        assert not inputs["validation"]["valid"]
        assert any("duplicate target" in e for e in inputs["validation"]["errors"])


# --------------------------------------------------------------------------------------
# One record per miss-log URL
# --------------------------------------------------------------------------------------
class TestUrlRecords:
    def test_every_miss_url_gets_exactly_one_record(self, tmp_path):
        data, out = simple_project(tmp_path)
        inputs = load_task3_inputs(str(data), str(out), load_config())
        records = build_url_records(inputs, inputs["task3_config"])
        assert len(records) == 4
        assert len({r["url"] for r in records}) == 4

    def test_the_band_follows_the_score(self, tmp_path):
        data, out = simple_project(tmp_path)
        inputs = load_task3_inputs(str(data), str(out), load_config())
        records = {r["url"]: r for r in
                   build_url_records(inputs, inputs["task3_config"])}
        assert records["new.com/buy/plan"]["band"] == "relevant"
        assert records["mid.com/thing"]["band"] == "review"
        assert records["old.com/thing"]["band"] == "irrelevant"

    def test_a_failed_crawl_makes_the_record_uncertain(self, tmp_path):
        data, out = build_project(tmp_path, [("a.com/x", 10)],
                                  [["a.com/x", 50, "url", "URL: x"]],
                                  [audit_record("a.com/x", crawl_status="fetch_failed")])
        inputs = load_task3_inputs(str(data), str(out), load_config())
        records = build_url_records(inputs, inputs["task3_config"])
        assert records[0]["uncertain"] is True


# --------------------------------------------------------------------------------------
# Running the whole task
# --------------------------------------------------------------------------------------
class TestRunTask3:
    def test_the_run_writes_the_four_files_and_validates(self, tmp_path):
        data, out = simple_project(tmp_path)
        result = run_task3(str(data), str(out), load_config())
        assert result["ran"]
        assert result["validation"]["valid"], result["validation"]["errors"]
        for name in ("task3_candidate_audit.csv", "task3_recommendations.csv",
                     "task3_review_queue.csv", "task3_report.md"):
            assert (out / name).exists(), name

    def test_nothing_is_written_when_the_inputs_do_not_validate(self, tmp_path):
        data, out = simple_project(tmp_path)
        os.remove(out / "scored_misses.csv")
        result = run_task3(str(data), str(out), load_config())
        assert not result["ran"]
        assert not (out / "task3_recommendations.csv").exists()
        assert not (out / "task3_report.md").exists()

    def test_a_clean_domain_becomes_a_site_entry(self, tmp_path):
        data, out = simple_project(tmp_path)
        result = run_task3(str(data), str(out), load_config())
        targets = {row["target"]: row for row in result["candidates"]}
        assert "new.com" in targets
        assert targets["new.com"]["level"] == "site"

    def test_the_run_writes_a_freshness_manifest(self, tmp_path):
        data, out = simple_project(tmp_path)
        result = run_task3(str(data), str(out), load_config())
        assert result["validation"]["valid"], result["validation"]["errors"]
        assert (out / "task3_manifest.json").exists()

    def test_the_recommendation_rows_use_the_assignment_schema(self, tmp_path):
        data, out = simple_project(tmp_path)
        run_task3(str(data), str(out), load_config())
        _, header = read_csv(out / "task3_recommendations.csv")
        assert header == RECOMMENDATION_COLUMNS

    def test_the_audit_file_holds_every_miss_url_once(self, tmp_path):
        data, out = simple_project(tmp_path)
        run_task3(str(data), str(out), load_config())
        rows, header = read_csv(out / "task3_candidate_audit.csv")
        assert header == CANDIDATE_COLUMNS
        urls = [row["url"] for row in rows]
        assert sorted(urls) == ["mid.com/thing", "new.com/buy/other",
                                "new.com/buy/plan", "old.com/thing"]
        assert len(urls) == 4
        assert len(set(urls)) == 4

    def test_the_review_queue_holds_exactly_the_review_rows(self, tmp_path):
        data, out = simple_project(tmp_path)
        result = run_task3(str(data), str(out), load_config())
        audit, _ = read_csv(out / "task3_candidate_audit.csv")
        review, header = read_csv(out / "task3_review_queue.csv")
        assert header == REVIEW_COLUMNS
        expected = {row["url"] for row in audit if row["status"] == "REVIEW"}
        assert {row["url"] for row in review} == expected

    def test_every_miss_url_is_accounted_for(self, tmp_path):
        data, out = simple_project(tmp_path)
        result = run_task3(str(data), str(out), load_config())
        counts = result["status_counts"]
        assert sum(counts.values()) == 4
        assert counts["REJECT"] == 1
        assert counts["REVIEW"] == 1

    def test_an_add_row_never_repeats_an_existing_target(self, tmp_path):
        data, out = build_project(tmp_path, [("existing.com/page2", 100)],
                                  [["existing.com/page2", 80, "url", "URL: home buying"]],
                                  targets=("existing.com",))
        result = run_task3(str(data), str(out), load_config())
        assert result["recommendation_count"] == 0

    def test_the_report_states_the_thresholds_and_the_limitations(self, tmp_path):
        data, out = simple_project(tmp_path)
        run_task3(str(data), str(out), load_config())
        report = (out / "task3_report.md").read_text(encoding="utf-8")
        assert "Thresholds used" in report
        assert "Assumptions and limitations" in report
        assert "unvalidated placeholders" in report
        assert "miss-log URLs: 4" in report

    def test_recommendation_metrics_must_match_audit_evidence(self, tmp_path):
        data, out = simple_project(tmp_path)
        run_task3(str(data), str(out), load_config())
        path = out / "task3_recommendations.csv"
        rows, header = read_csv(path)
        rows[0]["sampled_count"] = str(int(rows[0]["sampled_count"]) + 1)
        write_csv(path, header,
                  [[row[column] for column in header] for row in rows])

        inputs = load_task3_inputs(str(data), str(out), load_config())
        from matcher import TargetMatcher
        matcher = TargetMatcher(str(data / "target_list.csv"))
        validation = validate_task3_outputs(
            str(out), inputs["target_list"], inputs["miss_urls"], matcher)

        assert not validation["valid"]
        assert any("metrics do not match" in error
                   for error in validation["errors"])

    def test_the_report_does_not_claim_accuracy(self, tmp_path):
        data, out = simple_project(tmp_path)
        run_task3(str(data), str(out), load_config())
        report = (out / "task3_report.md").read_text(encoding="utf-8").lower()
        assert "accuracy" not in report.replace("no accuracy is claimed", "")


# --------------------------------------------------------------------------------------
# The CLI
# --------------------------------------------------------------------------------------
class TestCli:
    def test_task3_only_runs_on_existing_task1_outputs(self, tmp_path):
        data, out = simple_project(tmp_path)
        code = main.main(["--task3-only", "--data-dir", str(data),
                           "--output-dir", str(out)])
        assert code == 0
        assert (out / "task3_recommendations.csv").exists()

    def test_task3_only_refuses_to_run_without_task1_outputs(self, tmp_path):
        data, out = simple_project(tmp_path)
        os.remove(out / "scored_misses.csv")
        with pytest.raises(SystemExit):
            main.main(["--task3-only", "--data-dir", str(data),
                       "--output-dir", str(out)])
