"""
Final integration tests: the combined `recommendations.csv`.

The final file is what the assignment asks for:

    target,action,level,score,url_count,sampled_count,reason

Task 2 contributes the REMOVE rows, Task 3 contributes the ADD rows. Task 1's
own recommendation file is preserved byte for byte first.

Run just this file:
    python -m pytest tests/test_final_integration.py -v
"""
import copy
import csv
import json
import os
from pathlib import Path

import pytest
import yaml

import main
import final_integration
from final_integration import (FINAL_RECOMMENDATIONS, RECOMMENDATION_COLUMNS,
                               TASK1_RECOMMENDATIONS, build_final_rows,
                               run_final_integration, validate_final_rows)
from matcher import TargetMatcher
from stage_provenance import (TASK1_CRITICAL_OUTPUTS, TASK2_CRITICAL_OUTPUTS,
                              TASK3_CRITICAL_OUTPUTS, write_stage_manifest)
from task2_outputs import AUDIT_COLUMNS as FULL_TASK2_AUDIT_COLUMNS
from task3_outputs import CANDIDATE_COLUMNS as FULL_TASK3_AUDIT_COLUMNS
from url_features import DEFAULT_CONFIG_PATH

REPO = Path(__file__).resolve().parents[1]

TASK2_RECOMMENDATION_HEADER = ["target", "action", "level", "score", "url_count",
                                "sampled_count", "reason"]
TASK2_AUDIT_HEADER = ["target", "decision", "level"]
TASK3_AUDIT_HEADER = ["url", "status", "recommended_target", "recommended_level"]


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


def load_config():
    with open(DEFAULT_CONFIG_PATH) as f:
        return yaml.safe_load(f)


def build_project(tmp_path, targets=("good.com", "bad.com/blog"),
                  task2_rows=None, task2_audit=None, task2_audit_header=None,
                  task3_rows=None, task3_audit=None, write_task1=True):
    """
    Write the Task 2 and Task 3 outputs a finalization needs.

    Defaults: one REMOVE (bad.com/blog) and one ADD (new.com/page).
    """
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    out = tmp_path / "outputs"
    out.mkdir(exist_ok=True)

    write_csv(data / "target_list.csv", ["target"], [[t] for t in targets])
    write_csv(data / "match_log.csv", ["url", "sampled_count"], [("good.com/x", 10)])
    write_csv(data / "miss_log.csv", ["url", "sampled_count"], [("new.com/page", 10)])

    # Minimal Task 1 artifacts used only to certify the provenance chain.
    (out / "data_profile.md").write_text("# fixture\n", encoding="utf-8")
    (out / "input_validation.json").write_text('{"valid": true}\n', encoding="utf-8")
    write_csv(out / "scored_matches.csv",
              ["url", "score", "scored_from", "reason", "matched_target"],
              [["good.com/x", 80, "url", "fixture", "good.com"]])
    write_csv(out / "scored_misses.csv",
              ["url", "score", "scored_from", "reason"],
              [["new.com/page", 80, "url", "fixture"]])
    (out / "audit.jsonl").write_text(
        '{"total_urls": 2}\n'
        '{"url": "good.com/x", "crawl_status": "not_candidate"}\n'
        '{"url": "new.com/page", "crawl_status": "not_candidate"}\n',
        encoding="utf-8")
    (out / "crawl_report.json").write_text('{}\n', encoding="utf-8")
    (out / "evaluation_report.json").write_text(
        '{"runtimes_seconds": {}}\n', encoding="utf-8")
    (out / "review_sample.csv").write_text("url,score\n", encoding="utf-8")
    write_csv(out / "task1_recommendations.csv", RECOMMENDATION_COLUMNS, [])
    (out / "task1_recommendation_report.md").write_text(
        "# fixture\n", encoding="utf-8")

    if task2_rows is None:
        task2_rows = [["bad.com/blog", "remove", "section", 5, 1, 100,
                       "100% of the traffic under this entry scored in the irrelevant band; "
                       "human approval is required before this removal is applied"]]
    if task2_audit is None:
        task2_audit = [["good.com", "KEEP", "site"], ["bad.com/blog", "REMOVE", "section"]]
    if task3_rows is None:
        task3_rows = [["new.com/page", "add", "page", 80, 1, 100,
                       "single relevant page (score 80, 100 sampled request(s))"]]
    if task3_audit is None:
        task3_audit = [["new.com/page", "ADD", "new.com/page", "page"]]

    def full_task2_row(values):
        row = {column: "" for column in FULL_TASK2_AUDIT_COLUMNS}
        source_header = task2_audit_header or TASK2_AUDIT_HEADER
        row.update(zip(source_header, values))
        if row.get("decision") in ("REMOVE", "NARROW"):
            recommendation = next(
                (item for item in task2_rows
                 if item[0] == row.get("target") and item[1] == "remove"), None)
            if recommendation:
                row["url_count_covered"] = str(recommendation[4])
                row["sampled_count_covered"] = str(recommendation[5])
                row["weighted_score_covered"] = str(recommendation[3])
        return row

    def full_task3_row(values):
        row = {column: "" for column in FULL_TASK3_AUDIT_COLUMNS}
        row.update(zip(TASK3_AUDIT_HEADER, values))
        if row.get("status") == "ADD":
            recommendation = next(
                (item for item in task3_rows
                 if item[0] == row.get("recommended_target")
                 and item[2] == row.get("recommended_level")), None)
            if recommendation:
                row["score"] = str(recommendation[3])
                row["sampled_count"] = str(recommendation[5])
        return row

    write_csv(out / "task2_recommendations.csv", TASK2_RECOMMENDATION_HEADER, task2_rows)
    write_csv(out / "task2_target_audit.csv", FULL_TASK2_AUDIT_COLUMNS,
              [[full_task2_row(values).get(column, "")
                for column in FULL_TASK2_AUDIT_COLUMNS]
               for values in task2_audit])
    write_csv(out / "task3_recommendations.csv", TASK2_RECOMMENDATION_HEADER, task3_rows)
    write_csv(out / "task3_candidate_audit.csv", FULL_TASK3_AUDIT_COLUMNS,
              [[full_task3_row(values).get(column, "")
                for column in FULL_TASK3_AUDIT_COLUMNS]
               for values in task3_audit])
    (out / "task2_review_queue.csv").write_text("", encoding="utf-8")
    (out / "task2_report.md").write_text("task 2 fixture\n", encoding="utf-8")
    (out / "task3_review_queue.csv").write_text("", encoding="utf-8")
    (out / "task3_report.md").write_text("task 3 fixture\n", encoding="utf-8")

    config = load_config()
    write_stage_manifest(str(out), "task1", config, str(data),
                         TASK1_CRITICAL_OUTPUTS)

    if write_task1:
        with open(out / FINAL_RECOMMENDATIONS, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["target", "action", "level", "score", "url_count",
                             "sampled_count", "reason"])
            writer.writerow(["good.com", "ADD", "LOW", 84, 1, 88, "task 1 row"])
        # The legacy final is Task 1's diagnostic content in this fixture.
        (out / TASK1_RECOMMENDATIONS).write_bytes(
            (out / FINAL_RECOMMENDATIONS).read_bytes())
        write_stage_manifest(str(out), "task1", config, str(data),
                             TASK1_CRITICAL_OUTPUTS)
    write_stage_manifest(str(out), "task2", config, str(data),
                         TASK2_CRITICAL_OUTPUTS)
    write_stage_manifest(str(out), "task3", config, str(data),
                         TASK3_CRITICAL_OUTPUTS)
    return data, out


# --------------------------------------------------------------------------------------
# Building the rows
# --------------------------------------------------------------------------------------
class TestBuildRows:
    def test_removes_come_first_then_adds(self):
        rows = build_final_rows(
            [{"target": "a.com", "action": "remove", "level": "site", "score": "5",
              "url_count": "1", "sampled_count": "100", "reason": "r"},
             {"target": "b.com", "action": "remove", "level": "site", "score": "5",
              "url_count": "1", "sampled_count": "50", "reason": "r"}],
            [{"target": "c.com", "action": "add", "level": "page", "score": "80",
              "url_count": "1", "sampled_count": "10", "reason": "a"}])
        assert [row["action"] for row in rows] == ["remove", "remove", "add"]

    def test_removes_are_sorted_by_traffic(self):
        rows = build_final_rows(
            [{"target": "a.com", "action": "remove", "level": "site", "score": "5",
              "url_count": "1", "sampled_count": "10", "reason": "r"},
             {"target": "b.com", "action": "remove", "level": "site", "score": "5",
              "url_count": "1", "sampled_count": "100", "reason": "r"}], [])
        assert [row["target"] for row in rows] == ["b.com", "a.com"]

    def test_adds_are_sorted_by_score_then_traffic(self):
        rows = build_final_rows([], [
            {"target": "a.com", "action": "add", "level": "page", "score": "80",
             "url_count": "1", "sampled_count": "10", "reason": "a"},
            {"target": "b.com", "action": "add", "level": "page", "score": "90",
             "url_count": "1", "sampled_count": "10", "reason": "a"},
            {"target": "c.com", "action": "add", "level": "page", "score": "80",
             "url_count": "1", "sampled_count": "100", "reason": "a"}])
        assert [row["target"] for row in rows] == ["b.com", "c.com", "a.com"]

    def test_task2_add_rows_are_kept_so_a_narrowing_stays_complete(self):
        rows = build_final_rows(
            [{"target": "parent.com", "action": "remove", "level": "site", "score": "5",
              "url_count": "2", "sampled_count": "100", "reason": "r"},
             {"target": "parent.com/keep", "action": "add", "level": "section", "score": "80",
              "url_count": "1", "sampled_count": "60", "reason": "narrow"}], [])
        assert [row["target"] for row in rows] == ["parent.com", "parent.com/keep"]
        assert [row["action"] for row in rows] == ["remove", "add"]


# --------------------------------------------------------------------------------------
# The file itself
# --------------------------------------------------------------------------------------
class TestFinalFile:
    def test_the_header_is_exact(self, tmp_path):
        data, out = build_project(tmp_path)
        result = run_final_integration(str(data), str(out), load_config())
        assert result["validation"]["valid"], result["validation"]["errors"]
        _, header = read_csv(out / FINAL_RECOMMENDATIONS)
        assert header == RECOMMENDATION_COLUMNS

    def test_the_actions_are_lowercase_add_and_remove(self, tmp_path):
        data, out = build_project(tmp_path)
        run_final_integration(str(data), str(out), load_config())
        rows, _ = read_csv(out / FINAL_RECOMMENDATIONS)
        assert {row["action"] for row in rows} == {"add", "remove"}

    def test_the_levels_are_valid(self, tmp_path):
        data, out = build_project(tmp_path)
        run_final_integration(str(data), str(out), load_config())
        rows, _ = read_csv(out / FINAL_RECOMMENDATIONS)
        assert all(row["level"] in ("site", "section", "page") for row in rows)

    def test_the_numbers_are_integers(self, tmp_path):
        data, out = build_project(tmp_path)
        run_final_integration(str(data), str(out), load_config())
        rows, _ = read_csv(out / FINAL_RECOMMENDATIONS)
        for row in rows:
            assert row["score"].isdigit()
            assert row["url_count"].isdigit()
            assert row["sampled_count"].isdigit()

    def test_every_row_has_a_reason(self, tmp_path):
        data, out = build_project(tmp_path)
        run_final_integration(str(data), str(out), load_config())
        rows, _ = read_csv(out / FINAL_RECOMMENDATIONS)
        assert all(row["reason"].strip() for row in rows)

    def test_there_are_no_duplicate_targets(self, tmp_path):
        data, out = build_project(tmp_path)
        run_final_integration(str(data), str(out), load_config())
        rows, _ = read_csv(out / FINAL_RECOMMENDATIONS)
        targets = [row["target"] for row in rows]
        assert len(targets) == len(set(targets))

    def test_the_task2_removes_and_task3_adds_are_both_there(self, tmp_path):
        data, out = build_project(tmp_path)
        run_final_integration(str(data), str(out), load_config())
        rows, _ = read_csv(out / FINAL_RECOMMENDATIONS)
        by_target = {row["target"]: row for row in rows}
        assert by_target["bad.com/blog"]["action"] == "remove"
        assert by_target["new.com/page"]["action"] == "add"

    def test_a_task2_narrowing_passes_final_validation(self, tmp_path):
        data, out = build_project(
            tmp_path,
            targets=("parent.com",),
            task2_rows=[
                ["parent.com", "remove", "site", "5", "2", "100",
                 "remove parent; human approval is required before this removal is applied"],
                ["parent.com/keep", "add", "section", "80", "1", "60", "keep child"],
            ],
            task2_audit=[["parent.com", "NARROW", "site", "parent.com/keep"]],
            task2_audit_header=["target", "decision", "level", "supported_children"],
            task3_rows=[],
            task3_audit=[],
        )
        result = run_final_integration(str(data), str(out), load_config())
        assert result["validation"]["valid"], result["validation"]["errors"]
        rows, _ = read_csv(out / FINAL_RECOMMENDATIONS)
        assert {(row["target"], row["action"]) for row in rows} == {
            ("parent.com", "remove"), ("parent.com/keep", "add")}

    def test_task1s_own_file_is_preserved_byte_for_byte(self, tmp_path):
        data, out = build_project(tmp_path)
        before = (out / FINAL_RECOMMENDATIONS).read_bytes()
        result = run_final_integration(str(data), str(out), load_config())
        preserved = out / TASK1_RECOMMENDATIONS
        assert preserved.exists()
        assert preserved.read_bytes() == before
        assert result["preserved_task1_file"].endswith(TASK1_RECOMMENDATIONS)

    def test_a_second_run_does_not_overwrite_the_preserved_file(self, tmp_path):
        data, out = build_project(tmp_path)
        before = (out / FINAL_RECOMMENDATIONS).read_bytes()
        run_final_integration(str(data), str(out), load_config())
        run_final_integration(str(data), str(out), load_config())
        assert (out / TASK1_RECOMMENDATIONS).read_bytes() == before

    def test_a_keep_target_is_never_in_the_file(self, tmp_path):
        data, out = build_project(tmp_path)
        run_final_integration(str(data), str(out), load_config())
        rows, _ = read_csv(out / FINAL_RECOMMENDATIONS)
        assert "good.com" not in {row["target"] for row in rows}


# --------------------------------------------------------------------------------------
# The gates
# --------------------------------------------------------------------------------------
class TestGates:
    def test_a_missing_task2_file_stops_the_run(self, tmp_path):
        data, out = build_project(tmp_path)
        os.remove(out / "task2_recommendations.csv")
        result = run_final_integration(str(data), str(out), load_config())
        assert not result["ran"]
        assert not (out / FINAL_RECOMMENDATIONS).exists()

    def test_a_missing_task3_file_stops_the_run(self, tmp_path):
        data, out = build_project(tmp_path)
        os.remove(out / "task3_recommendations.csv")
        result = run_final_integration(str(data), str(out), load_config())
        assert not result["ran"]

    def test_a_narrowing_without_its_child_add_is_rejected(self, tmp_path):
        data, out = build_project(
            tmp_path,
            targets=("parent.com",),
            task2_rows=[
                ["parent.com", "remove", "site", "5", "2", "100",
                 "remove parent; human approval is required before this removal is applied"],
            ],
            task2_audit=[["parent.com", "NARROW", "site", "parent.com/keep"]],
            task2_audit_header=["target", "decision", "level", "supported_children"],
            task3_rows=[],
            task3_audit=[],
        )
        result = run_final_integration(str(data), str(out), load_config())
        assert not result["validation"]["valid"]
        assert any("supported child" in error for error in result["validation"]["errors"])
        assert not (out / FINAL_RECOMMENDATIONS).exists()

    def test_a_remove_row_without_a_task2_decision_is_rejected(self, tmp_path):
        data, out = build_project(tmp_path,
                                  task2_audit=[["good.com", "KEEP", "site"]])
        result = run_final_integration(str(data), str(out), load_config())
        assert not result["validation"]["valid"]
        assert any("not in the Task 2 audit" in e for e in result["validation"]["errors"])

    def test_an_add_row_without_a_task3_status_is_rejected(self, tmp_path):
        data, out = build_project(tmp_path,
                                  task3_audit=[["new.com/page", "REVIEW", "", ""]])
        result = run_final_integration(str(data), str(out), load_config())
        assert not result["validation"]["valid"]
        assert any("not in the Task 3 audit" in e for e in result["validation"]["errors"])

    def test_an_add_row_for_an_existing_target_is_rejected(self, tmp_path):
        data, out = build_project(tmp_path,
                                  task3_rows=[["good.com", "add", "site", 80, 1, 10, "r"]],
                                  task3_audit=[["good.com", "ADD", "good.com", "site"]])
        result = run_final_integration(str(data), str(out), load_config())
        assert not result["validation"]["valid"]
        assert any("already exists" in e for e in result["validation"]["errors"])

    def test_an_add_row_already_covered_by_an_existing_target_is_rejected(self, tmp_path):
        data, out = build_project(tmp_path,
                                  task3_rows=[["good.com/deep", "add", "page", 80, 1, 10, "r"]],
                                  task3_audit=[["good.com/deep", "ADD", "good.com/deep", "page"]])
        result = run_final_integration(str(data), str(out), load_config())
        assert not result["validation"]["valid"]
        assert any("already covered" in e for e in result["validation"]["errors"])

    def test_a_duplicate_target_is_rejected(self, tmp_path):
        data, out = build_project(tmp_path,
                                  task3_rows=[["new.com/page", "add", "page", 80, 1, 10, "r"],
                                              ["new.com/page", "add", "page", 80, 1, 10, "r"]],
                                  task3_audit=[["new.com/page", "ADD", "new.com/page", "page"]])
        result = run_final_integration(str(data), str(out), load_config())
        assert not result["validation"]["valid"]
        assert any("duplicate target" in e for e in result["validation"]["errors"])

    def test_a_normalized_duplicate_target_is_rejected(self, tmp_path):
        data, out = build_project(
            tmp_path,
            task3_rows=[["new.com/page", "add", "page", 80, 1, 100, "r"],
                        ["https://www.new.com/page/", "add", "page", 80, 1, 100, "r"]],
            task3_audit=[["new.com/page", "ADD", "new.com/page", "page"]])
        result = run_final_integration(str(data), str(out), load_config())
        assert not result["validation"]["valid"]
        assert any("duplicate target" in e for e in result["validation"]["errors"])

    def test_an_invalid_action_is_rejected(self, tmp_path):
        data, out = build_project(tmp_path,
                                  task3_rows=[["new.com/page", "ADD", "page", 80, 1, 10, "r"]],
                                  task3_audit=[["new.com/page", "ADD", "new.com/page", "page"]])
        result = run_final_integration(str(data), str(out), load_config())
        assert not result["validation"]["valid"]
        assert any("invalid action" in e for e in result["validation"]["errors"])

    def test_a_broken_run_removes_the_stale_final_file(self, tmp_path):
        data, out = build_project(tmp_path,
                                  task3_rows=[["new.com/page", "ADD", "page", 80, 1, 10, "r"]],
                                  task3_audit=[["new.com/page", "ADD", "new.com/page", "page"]])
        before = (out / FINAL_RECOMMENDATIONS).read_bytes()
        result = run_final_integration(str(data), str(out), load_config())
        assert not result["validation"]["valid"]
        assert not (out / FINAL_RECOMMENDATIONS).exists()
        # The legacy Task 1 shape is preserved separately for diagnostics.
        assert (out / TASK1_RECOMMENDATIONS).read_bytes() == before

    def test_atomic_write_failure_leaves_no_partial_final(self, tmp_path, monkeypatch):
        data, out = build_project(tmp_path)

        def fail_replace(_source, _target):
            raise OSError("replace failed on purpose")

        monkeypatch.setattr(final_integration.os, "replace", fail_replace)
        with pytest.raises(OSError):
            run_final_integration(str(data), str(out), load_config())

        assert not (out / FINAL_RECOMMENDATIONS).exists()
        assert not (out / (FINAL_RECOMMENDATIONS + ".tmp")).exists()

    def test_changed_task1_evidence_invalidates_task2_manifest(self, tmp_path):
        data, out = build_project(tmp_path)
        write_csv(out / "scored_matches.csv",
                  ["url", "score", "scored_from", "reason", "matched_target"],
                  [["good.com/x", 90, "url", "new evidence", "good.com"]])

        result = run_final_integration(str(data), str(out), load_config())

        assert not result["ran"]
        assert any("task1_manifest.json: output scored_matches.csv changed" in error
                   for error in result["validation"]["errors"])
        assert any("input outputs/scored_matches.csv changed" in error
                   for error in result["validation"]["errors"])
        assert not (out / FINAL_RECOMMENDATIONS).exists()

    def test_line_ending_only_change_keeps_stage_manifest_fresh(self, tmp_path):
        data, out = build_project(tmp_path)
        # Git and editors may check text artifacts out with different EOLs.
        # A line-ending-only change must not stale a content manifest.
        (out / "task2_report.md").write_bytes(b"task 2 fixture\n")

        result = run_final_integration(str(data), str(out), load_config())

        assert result["ran"]
        assert result["validation"]["valid"]
        assert (out / FINAL_RECOMMENDATIONS).exists()

    def test_changed_config_invalidates_stage_manifests(self, tmp_path):
        data, out = build_project(tmp_path)
        config = copy.deepcopy(load_config())
        config["task2"]["min_sampled_count"] += 1

        result = run_final_integration(str(data), str(out), config)

        assert not result["ran"]
        assert any("configuration hash" in error
                   for error in result["validation"]["errors"])

    def test_mixed_alias_statuses_in_task3_audit_are_rejected(self, tmp_path):
        data, out = build_project(
            tmp_path,
            task3_audit=[
                ["new.com/page", "ADD", "new.com/page", "page"],
                ["https://www.new.com/page/", "REVIEW", "", ""],
            ],
        )

        result = run_final_integration(str(data), str(out), load_config())

        assert not result["validation"]["valid"]
        assert any("different statuses" in error
                   for error in result["validation"]["errors"])
        assert not (out / FINAL_RECOMMENDATIONS).exists()

    def test_modified_task2_review_queue_invalidates_stage_manifest(self, tmp_path):
        data, out = build_project(tmp_path)
        (out / "task2_review_queue.csv").write_text("changed\n", encoding="utf-8")

        result = run_final_integration(str(data), str(out), load_config())

        assert not result["ran"]
        assert any("output task2_review_queue.csv changed" in error
                   for error in result["validation"]["errors"])

    def test_modified_task3_output_invalidates_stage_manifest(self, tmp_path):
        data, out = build_project(tmp_path)
        rows, _ = read_csv(out / "task3_recommendations.csv")
        rows[0]["sampled_count"] = "999"
        write_csv(out / "task3_recommendations.csv", RECOMMENDATION_COLUMNS,
                  [[row[column] for column in RECOMMENDATION_COLUMNS] for row in rows])

        result = run_final_integration(str(data), str(out), load_config())

        assert not result["ran"]
        assert any("output task3_recommendations.csv changed" in error
                   for error in result["validation"]["errors"])


# --------------------------------------------------------------------------------------
# The CLI
# --------------------------------------------------------------------------------------
class TestCli:
    def test_finalize_only_writes_the_file(self, tmp_path):
        data, out = build_project(tmp_path)
        code = main.main(["--finalize-only", "--data-dir", str(data),
                           "--output-dir", str(out)])
        assert code == 0
        assert (out / FINAL_RECOMMENDATIONS).exists()

    def test_invalid_utf8_final_is_removed_before_config_failure(self, tmp_path):
        data, out = build_project(tmp_path)
        stale = out / FINAL_RECOMMENDATIONS
        stale.write_bytes(b"\xff\xfe\x00invalid")

        with pytest.raises(Exception):
            main.main(["--finalize-only", "--data-dir", str(data),
                       "--output-dir", str(out),
                       "--config", str(tmp_path / "missing.yaml")])

        assert not stale.exists()

    def test_invalid_config_removes_stale_final_before_failing(self, tmp_path):
        data, out = build_project(tmp_path)
        stale = out / FINAL_RECOMMENDATIONS
        assert stale.exists()

        with pytest.raises(Exception):
            main.main(["--finalize-only", "--data-dir", str(data),
                       "--output-dir", str(out),
                       "--config", str(tmp_path / "missing.yaml")])

        assert not stale.exists()
