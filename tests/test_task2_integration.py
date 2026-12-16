"""
Phase E tests: the Task 2 output files and the pipeline integration.

Everything runs on tiny hand-built files: a three-entry target list, a few
match-log URLs and the Task 1 output files that go with them. No network, no
model, no Task 1 scoring.

Run just this file:
    python -m pytest tests/test_task2_integration.py -v
"""
import csv
import json
import os
from pathlib import Path

import pytest
import yaml

import main
import scorer
import crawler
from stage_provenance import TASK1_CRITICAL_OUTPUTS, write_stage_manifest
from task2_match_audit import run_task2
from task2_outputs import (AUDIT_COLUMNS, RECOMMENDATION_COLUMNS, REVIEW_COLUMNS,
                           build_rows, validate_task2_outputs)
from url_features import DEFAULT_CONFIG_PATH

REPO = Path(__file__).resolve().parents[1]

# The Task 1 files the fixture writes: (url, score, scored_from, reason, matched_target)
MATCH_HEADER = ["url", "score", "scored_from", "reason", "matched_target"]
MISS_HEADER = ["url", "score", "scored_from", "reason"]


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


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
    """Sample/test thresholds; production defaults stay conservative."""
    with open(DEFAULT_CONFIG_PATH) as f:
        config = yaml.safe_load(f)
    config["task2"].update({
        "min_urls": 1,
        "min_distinct_urls": 1,
        "min_sampled_count": 50,
    })
    return config


def build_project(tmp_path, targets, match_rows, scored_rows, audit_records,
                  miss_rows=(("other.com/x", 10),)):
    """
    Write a tiny Task 1 output set on disk.

    Returns (data_dir, output_dir).
    """
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    out = tmp_path / "outputs"
    out.mkdir(exist_ok=True)

    write_csv(data / "target_list.csv", ["target"], [[t] for t in targets])
    write_csv(data / "match_log.csv", ["url", "sampled_count"], list(match_rows))
    write_csv(data / "miss_log.csv", ["url", "sampled_count"], list(miss_rows))
    write_csv(out / "scored_matches.csv", MATCH_HEADER, scored_rows)
    write_csv(out / "scored_misses.csv", MISS_HEADER,
              [[url, 0, "url", "URL: no target"] for url, _ in miss_rows])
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
    One KEEP, one REMOVE, one REVIEW - all with hand-checkable numbers.

    good.com   100 requests over two relevant URLs -> KEEP
    bad.com/blog 100 requests over two irrelevant URLs -> REMOVE
    mixed.com  50 relevant + 50 irrelevant + 50 unmeasurable -> REVIEW
    """
    targets = ["good.com", "bad.com/blog", "mixed.com"]
    match_rows = [
        ("good.com/home-buying-guide", 50),
        ("good.com/first-time-buyer", 50),
        ("bad.com/blog/celebrity-news", 100),
        ("bad.com/blog/gossip", 100),
        ("mixed.com/mortgage-rates", 50),
        ("mixed.com/recipe-chicken", 50),
    ]
    scored_rows = [
        ["good.com/home-buying-guide", 90, "url", "URL: home buyer", "good.com"],
        ["good.com/first-time-buyer", 90, "url", "URL: first time buyer", "good.com"],
        ["bad.com/blog/celebrity-news", 5, "url", "URL: celebrity", "bad.com/blog"],
        ["bad.com/blog/gossip", 0, "url", "URL: celebrity", "bad.com/blog"],
        ["mixed.com/mortgage-rates", 85, "url", "URL: mortgage rate", "mixed.com"],
        ["mixed.com/recipe-chicken", 0, "url", "URL: recipe", "mixed.com"],
    ]
    audit_records = [
        audit_record("good.com/home-buying-guide"),
        audit_record("good.com/first-time-buyer"),
        audit_record("bad.com/blog/celebrity-news"),
        audit_record("bad.com/blog/gossip"),
        audit_record("mixed.com/mortgage-rates"),
        audit_record("mixed.com/recipe-chicken", crawl_status="skipped_budget"),
        # one extra record: it is not a match-log URL, so it is ignored and counted
        audit_record("other.com/x"),
    ]
    return build_project(tmp_path, targets, match_rows, scored_rows, audit_records)


def overlapping_project(tmp_path):
    """
    A site and a section below it, so covered and attributed differ.

    shop.com/buy/plan  100 requests, relevant  -> owned by shop.com/buy
    shop.com/news      100 requests, irrelevant -> owned by shop.com
    shop.com/gossip    100 requests, irrelevant -> owned by shop.com
    """
    targets = ["shop.com", "shop.com/buy"]
    match_rows = [
        ("shop.com/buy/plan", 100),
        ("shop.com/news", 100),
        ("shop.com/gossip", 100),
    ]
    scored_rows = [
        ["shop.com/buy/plan", 90, "url", "URL: floor plan", "shop.com/buy"],
        ["shop.com/news", 0, "url", "URL: celebrity", "shop.com"],
        ["shop.com/gossip", 0, "url", "URL: celebrity", "shop.com"],
    ]
    audit_records = [
        audit_record("shop.com/buy/plan"),
        audit_record("shop.com/news"),
        audit_record("shop.com/gossip"),
    ]
    return build_project(tmp_path, targets, match_rows, scored_rows, audit_records)


def narrowing_project(tmp_path):
    """
    A parent with one supported child: the parent narrows down to the child.

    narrow.com/buy/a  60 requests, relevant
    narrow.com/buy/b  60 requests, relevant
    narrow.com/noise/x 80 requests, irrelevant
    """
    targets = ["narrow.com"]
    match_rows = [
        ("narrow.com/buy/a", 60),
        ("narrow.com/buy/b", 60),
        ("narrow.com/noise/x", 80),
    ]
    scored_rows = [
        ["narrow.com/buy/a", 90, "url", "URL: floor plan", "narrow.com"],
        ["narrow.com/buy/b", 90, "url", "URL: floor plan", "narrow.com"],
        ["narrow.com/noise/x", 0, "url", "URL: recipe", "narrow.com"],
    ]
    audit_records = [
        audit_record("narrow.com/buy/a"),
        audit_record("narrow.com/buy/b"),
        audit_record("narrow.com/noise/x"),
    ]
    return build_project(tmp_path, targets, match_rows, scored_rows, audit_records)


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def read_header(path):
    with open(path, newline="", encoding="utf-8") as f:
        return next(csv.reader(f), [])


def hashes(directory, names):
    """The SHA-256 of every named file, so a change is visible."""
    import hashlib
    return {name: hashlib.sha256((Path(directory) / name).read_bytes()).hexdigest()
            for name in names}


TASK1_FILES = ["scored_matches.csv", "scored_misses.csv", "audit.jsonl"]


# --------------------------------------------------------------------------------------
# The recommendation rows
# --------------------------------------------------------------------------------------
class TestBuildRows:
    def test_a_keep_writes_no_row(self, tmp_path):
        data, out = simple_project(tmp_path)
        analyses = _analyses(data, out)
        rows = build_rows(analyses)
        assert [row["target"] for row in rows] == ["bad.com/blog"]

    def test_a_review_writes_no_row(self, tmp_path):
        data, out = simple_project(tmp_path)
        analyses = _analyses(data, out)
        rows = build_rows(analyses)
        assert "mixed.com" not in [row["target"] for row in rows]

    def test_a_remove_writes_one_row(self, tmp_path):
        data, out = simple_project(tmp_path)
        rows = build_rows(_analyses(data, out))
        remove_rows = [row for row in rows if row["action"] == "remove"]
        assert len(remove_rows) == 1
        row = remove_rows[0]
        assert row["target"] == "bad.com/blog"
        assert row["level"] == "section"
        assert row["score"] == "3"          # weighted score of the two covered URLs
        assert row["url_count"] == 2
        assert row["sampled_count"] == 200
        assert "irrelevant" in row["reason"]

    def test_a_narrow_writes_one_remove_and_one_add(self, tmp_path):
        data, out = narrowing_project(tmp_path)
        rows = build_rows(_analyses(data, out))
        assert [(row["target"], row["action"]) for row in rows] == [
            ("narrow.com", "remove"), ("narrow.com/buy", "add")]

    def test_the_add_row_reports_the_child_evidence(self, tmp_path):
        data, out = narrowing_project(tmp_path)
        rows = build_rows(_analyses(data, out))
        add_row = [row for row in rows if row["action"] == "add"][0]
        assert add_row["level"] == "section"
        assert add_row["score"] == "90"
        assert add_row["url_count"] == 2
        assert add_row["sampled_count"] == 120
        assert "evidence from match log" in add_row["reason"]


def _analyses(data, out):
    """The per-target analyses, straight from the rules."""
    from task2_match_audit import build_url_records, load_task2_inputs
    from task2_rules import analyze_target
    from matcher import TargetMatcher

    config = load_config()
    inputs = load_task2_inputs(str(data), str(out), config)
    assert inputs["validation"]["valid"], inputs["validation"]["errors"]
    records = build_url_records(inputs, inputs["task2_config"])
    matcher = TargetMatcher(str(Path(data) / "target_list.csv"))
    return [analyze_target(target, records, inputs["target_list"],
                           inputs["task2_config"], matcher)
            for target in inputs["target_list"]]


# --------------------------------------------------------------------------------------
# Attributed versus covered
# --------------------------------------------------------------------------------------
class TestAttributedVersusCovered:
    def test_the_decision_uses_the_attributed_metrics(self, tmp_path):
        """shop.com is judged on its own URL: 100% irrelevant -> REMOVE."""
        data, out = overlapping_project(tmp_path)
        analyses = {a["target"]: a for a in _analyses(data, out)}
        shop = analyses["shop.com"]
        assert shop["metrics"]["url_count"] == 2
        assert shop["metrics"]["weighted_score"] == pytest.approx(0.0)
        assert shop["decision"]["decision"] == "REMOVE"

    def test_the_removal_row_uses_the_covered_metrics(self, tmp_path):
        """The same target covers 3 URLs: 90*100 over 300 -> 30."""
        data, out = overlapping_project(tmp_path)
        rows = build_rows(_analyses(data, out))
        row = [row for row in rows if row["target"] == "shop.com"][0]
        assert row["url_count"] == 3
        assert row["sampled_count"] == 300
        assert row["score"] == "30"

    def test_the_removal_reason_states_what_keeps_matching(self, tmp_path):
        data, out = overlapping_project(tmp_path)
        rows = build_rows(_analyses(data, out))
        row = [row for row in rows if row["target"] == "shop.com"][0]
        assert "1 of those URLs keep matching" in row["reason"]
        assert "only 2 URL(s) lose this match" in row["reason"]


# --------------------------------------------------------------------------------------
# The output files
# --------------------------------------------------------------------------------------
class TestOutputFiles:
    def test_the_four_files_are_written(self, tmp_path):
        data, out = simple_project(tmp_path)
        result = run_task2(str(data), str(out), load_config())
        assert result["validation"]["valid"], result["validation"]["errors"]
        for name in ("task2_target_audit.csv", "task2_recommendations.csv",
                     "task2_review_queue.csv", "task2_report.md"):
            assert (Path(out) / name).exists(), name

    def test_the_run_writes_a_freshness_manifest(self, tmp_path):
        data, out = simple_project(tmp_path)
        result = run_task2(str(data), str(out), load_config())
        assert result["validation"]["valid"], result["validation"]["errors"]
        assert (Path(out) / "task2_manifest.json").exists()

    def test_the_recommendation_file_has_the_exact_header(self, tmp_path):
        data, out = simple_project(tmp_path)
        run_task2(str(data), str(out), load_config())
        assert read_header(Path(out) / "task2_recommendations.csv") == RECOMMENDATION_COLUMNS
        assert RECOMMENDATION_COLUMNS == ["target", "action", "level", "score",
                                          "url_count", "sampled_count", "reason"]

    def test_the_recommendation_rows_only_add_or_remove(self, tmp_path):
        data, out = simple_project(tmp_path)
        run_task2(str(data), str(out), load_config())
        rows = read_csv(Path(out) / "task2_recommendations.csv")
        assert rows
        assert {row["action"] for row in rows} <= {"add", "remove"}

    def test_the_recommendation_levels_are_valid(self, tmp_path):
        data, out = narrowing_project(tmp_path)
        run_task2(str(data), str(out), load_config())
        rows = read_csv(Path(out) / "task2_recommendations.csv")
        assert {row["level"] for row in rows} <= {"site", "section", "page"}

    def test_the_recommendation_numbers_are_integers(self, tmp_path):
        data, out = simple_project(tmp_path)
        run_task2(str(data), str(out), load_config())
        for row in read_csv(Path(out) / "task2_recommendations.csv"):
            int(row["score"])
            int(row["url_count"])
            int(row["sampled_count"])

    def test_the_audit_file_has_one_row_per_target(self, tmp_path):
        data, out = simple_project(tmp_path)
        run_task2(str(data), str(out), load_config())
        path = Path(out) / "task2_target_audit.csv"
        assert read_header(path) == AUDIT_COLUMNS
        rows = read_csv(path)
        assert [row["target"] for row in rows] == ["good.com", "bad.com/blog", "mixed.com"]
        assert {row["decision"] for row in rows} == {"KEEP", "REMOVE", "REVIEW"}

    def test_the_review_queue_holds_only_review_targets(self, tmp_path):
        data, out = simple_project(tmp_path)
        run_task2(str(data), str(out), load_config())
        path = Path(out) / "task2_review_queue.csv"
        assert read_header(path) == REVIEW_COLUMNS
        rows = read_csv(path)
        assert [row["target"] for row in rows] == ["mixed.com"]
        assert rows[0]["reason_for_review"]
        assert rows[0]["missing_evidence"]
        assert rows[0]["what_to_check"]

    def test_the_review_queue_lists_at_most_three_candidate_pages(self, tmp_path):
        """Four relevant pages and two irrelevant ones: REVIEW with 3 listed pages."""
        targets = ["many.com"]
        match_rows = [(f"many.com/page{i}", 60) for i in range(4)]
        match_rows += [("many.com/noise0", 100), ("many.com/noise1", 100)]
        scored_rows = [[url, 90, "url", "URL: floor plan", "many.com"]
                       for url, _ in match_rows[:4]]
        scored_rows += [[url, 0, "url", "URL: recipe", "many.com"] for url, _ in match_rows[4:]]
        audit_records = [audit_record(url) for url, _ in match_rows]
        data, out = build_project(tmp_path, targets, match_rows, scored_rows, audit_records)
        run_task2(str(data), str(out), load_config())
        rows = read_csv(Path(out) / "task2_review_queue.csv")
        assert [row["target"] for row in rows] == ["many.com"]
        pages = [p for p in rows[0]["candidate_pages"].split("; ") if p]
        assert len(pages) == 3
        # the biggest pages come first
        assert pages[0].startswith("many.com/page")

    def test_a_narrowing_without_its_child_add_is_invalid(self, tmp_path):
        data, out = narrowing_project(tmp_path)
        run_task2(str(data), str(out), load_config())
        path = Path(out) / "task2_recommendations.csv"
        rows = read_csv(path)
        rows = [row for row in rows if row["action"] != "add"]
        write_csv(path, RECOMMENDATION_COLUMNS,
                  [[row[column] for column in RECOMMENDATION_COLUMNS] for row in rows])

        validation = validate_task2_outputs(str(out), ["narrow.com"])
        assert validation["valid"] is False
        assert any("supported child" in error for error in validation["errors"])

    def test_a_failed_run_removes_stale_task2_artifacts(self, tmp_path):
        data, out = simple_project(tmp_path)
        run_task2(str(data), str(out), load_config())
        assert (Path(out) / "task2_recommendations.csv").exists()

        write_csv(Path(out) / "scored_matches.csv", MATCH_HEADER, [])
        result = run_task2(str(data), str(out), load_config())
        assert result["ran"] is False
        assert not (Path(out) / "task2_recommendations.csv").exists()
        assert not (Path(out) / "task2_target_audit.csv").exists()

    def test_a_broken_recommendation_file_is_not_left_behind(self, tmp_path, monkeypatch):
        """When the output check fails, no recommendations file survives."""
        data, out = simple_project(tmp_path)
        monkeypatch.setattr("task2_outputs.validate_task2_outputs",
                            lambda output_dir, targets, **kwargs: {"valid": False,
                                                                  "errors": ["broken on purpose"],
                                                                  "warnings": []})
        result = run_task2(str(data), str(out), load_config())
        assert result["validation"]["valid"] is False
        assert not (Path(out) / "task2_recommendations.csv").exists()


# --------------------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------------------
class TestReport:
    @pytest.fixture
    def report(self, tmp_path):
        data, out = simple_project(tmp_path)
        run_task2(str(data), str(out), load_config())
        return (Path(out) / "task2_report.md").read_text(encoding="utf-8")

    def test_it_counts_the_ignored_audit_records(self, report):
        assert "audit records ignored (not match-log URLs): 1" in report

    def test_it_states_the_decision_counts(self, report):
        assert "| KEEP | 1 |" in report
        assert "| NARROW | 0 |" in report
        assert "| REMOVE | 1 |" in report
        assert "| REVIEW | 1 |" in report

    def test_it_states_the_thresholds_and_that_they_are_placeholders(self, report):
        assert "remove.min_irrelevant_traffic_share" in report
        assert "child_section.min_parent_relevant_traffic_retained" in report
        assert "unvalidated placeholders" in report

    def test_it_states_the_crawl_limitations(self, report):
        assert "## Crawl limitations" in report
        assert "never proof of irrelevance" in report

    def test_it_states_the_single_url_evidence_limit(self, report):
        assert "### Single-URL evidence" in report
        assert ("No removal recommendation rests on one observed URL." in report
                and "at least two distinct measured URLs" in report)

    def test_it_states_the_attributed_versus_covered_rule(self, report):
        assert "attributed" in report
        assert "covered" in report


# --------------------------------------------------------------------------------------
# No scoring, no crawling
# --------------------------------------------------------------------------------------
class TestNoScoringNoCrawling:
    def test_task2_modules_do_not_import_the_scorer_or_the_crawler(self):
        for name in ("task2_rules.py", "task2_match_audit.py", "task2_outputs.py"):
            source = (REPO / name).read_text(encoding="utf-8")
            assert "import scorer" not in source, name
            assert "import crawler" not in source, name

    def test_task2_never_calls_the_scorer_or_the_crawler(self, tmp_path, monkeypatch):
        def boom(*args, **kwargs):
            raise AssertionError("Task 2 must not score or crawl")

        monkeypatch.setattr(scorer.RelevanceScorer, "score_url", boom)
        monkeypatch.setattr(scorer.EmbeddingScorer, "precompute", boom)
        monkeypatch.setattr(crawler.Crawler, "crawl_and_score", boom)

        data, out = simple_project(tmp_path)
        result = run_task2(str(data), str(out), load_config())
        assert result["validation"]["valid"], result["validation"]["errors"]


# --------------------------------------------------------------------------------------
# Task 1 is left alone
# --------------------------------------------------------------------------------------
class TestTask1Untouched:
    def test_task2_does_not_change_the_task1_files(self, tmp_path):
        data, out = simple_project(tmp_path)
        before = hashes(out, TASK1_FILES)
        run_task2(str(data), str(out), load_config())
        after = hashes(out, TASK1_FILES)
        assert before == after

    def test_task2_does_not_write_into_the_data_dir(self, tmp_path):
        data, out = simple_project(tmp_path)
        before = hashes(data, ["target_list.csv", "match_log.csv", "miss_log.csv"])
        run_task2(str(data), str(out), load_config())
        assert before == hashes(data, ["target_list.csv", "match_log.csv", "miss_log.csv"])


# --------------------------------------------------------------------------------------
# The CLI
# --------------------------------------------------------------------------------------
class TestTask2Only:
    def test_it_runs_task2_on_the_existing_outputs(self, tmp_path):
        data, out = simple_project(tmp_path)
        config_path = tmp_path / "campaign.yaml"
        config_path.write_text(yaml.safe_dump(load_config()), encoding="utf-8")

        result = main.run_task2_only(str(data), str(out), str(config_path))

        assert result["validation"]["valid"], result["validation"]["errors"]
        assert (Path(out) / "task2_recommendations.csv").exists()
        assert result["decision_counts"] == {"KEEP": 1, "REMOVE": 1, "REVIEW": 1}

    def test_it_does_not_score_or_crawl(self, tmp_path, monkeypatch):
        def boom(*args, **kwargs):
            raise AssertionError("--task2-only must not score or crawl")

        monkeypatch.setattr(scorer.RelevanceScorer, "score_url", boom)
        monkeypatch.setattr(scorer.EmbeddingScorer, "precompute", boom)
        monkeypatch.setattr(crawler.Crawler, "crawl_and_score", boom)

        data, out = simple_project(tmp_path)
        config_path = tmp_path / "campaign.yaml"
        config_path.write_text(yaml.safe_dump(load_config()), encoding="utf-8")
        main.run_task2_only(str(data), str(out), str(config_path))

    def test_it_refuses_to_run_without_the_task1_outputs(self, tmp_path):
        data, out = simple_project(tmp_path)
        (Path(out) / "task2_recommendations.csv").write_text("stale\n", encoding="utf-8")
        (Path(out) / "recommendations.csv").write_text("stale\n", encoding="utf-8")
        os.remove(Path(out) / "scored_matches.csv")
        config_path = tmp_path / "campaign.yaml"
        config_path.write_text(yaml.safe_dump(load_config()), encoding="utf-8")

        with pytest.raises(SystemExit) as excinfo:
            main.run_task2_only(str(data), str(out), str(config_path))
        assert excinfo.value.code == 1
        assert not (Path(out) / "task2_recommendations.csv").exists()
        assert not (Path(out) / "recommendations.csv").exists()

    def test_it_refuses_to_run_without_task1_provenance(self, tmp_path):
        data, out = simple_project(tmp_path)
        os.remove(Path(out) / "task1_manifest.json")
        config_path = tmp_path / "campaign.yaml"
        config_path.write_text(yaml.safe_dump(load_config()), encoding="utf-8")

        with pytest.raises(SystemExit) as excinfo:
            main.run_task2_only(str(data), str(out), str(config_path))

        assert excinfo.value.code == 1
        assert not (Path(out) / "task2_recommendations.csv").exists()

    def test_it_refuses_to_run_on_invalid_task1_outputs(self, tmp_path):
        data, out = simple_project(tmp_path)
        # break the scored file: the match-log URL is missing from it
        write_csv(Path(out) / "scored_matches.csv", MATCH_HEADER,
                  [["good.com/home-buying-guide", 90, "url", "URL: home buyer", "good.com"]])
        config_path = tmp_path / "campaign.yaml"
        config_path.write_text(yaml.safe_dump(load_config()), encoding="utf-8")

        with pytest.raises(SystemExit) as excinfo:
            main.run_task2_only(str(data), str(out), str(config_path))
        assert excinfo.value.code == 1
        assert not (Path(out) / "task2_recommendations.csv").exists()

    def test_the_pipeline_runs_task2_after_task1(self, tmp_path, monkeypatch):
        """The full pipeline keeps working and now also produces the Task 2 files."""
        from crawler import CrawlResult
        from scorer import EmbeddingScorer

        monkeypatch.setattr(EmbeddingScorer, "precompute",
                            lambda self, texts, batch_size=64: None)
        monkeypatch.setattr(EmbeddingScorer, "score",
                            lambda self, text: (0, {"best_pos_sim": 0.0, "best_neg_sim": 0.0,
                                                    "margin": 0.0, "closest_pos_prototype": "",
                                                    "closest_neg_prototype": ""}))
        monkeypatch.setattr(main, "TIMINGS", {})

        data = tmp_path / "data"
        data.mkdir()
        write_csv(data / "target_list.csv", ["target"], [["good.com"], ["bad.com/blog"]])
        write_csv(data / "match_log.csv", ["url", "sampled_count"],
                  [["good.com/home-buying-guide", 100], ["bad.com/blog/celebrity-news", 100]])
        write_csv(data / "miss_log.csv", ["url", "sampled_count"], [["other.com/x", 10]])

        config = load_config()
        config["crawl"]["budget_total"] = 0
        cfg_path = tmp_path / "campaign.yaml"
        cfg_path.write_text(yaml.safe_dump(config), encoding="utf-8")

        out = tmp_path / "out"
        results = main.run_pipeline(str(data), str(out), str(cfg_path), str(tmp_path / "cache"))

        assert results["validation"]["valid"], results["validation"]["errors"]
        assert results["task2"]["ran"] is True
        assert results["task2"]["validation"]["valid"], results["task2"]["validation"]["errors"]
        for name in ("task2_target_audit.csv", "task2_recommendations.csv",
                     "task2_review_queue.csv", "task2_report.md"):
            assert (out / name).exists(), name

    def test_the_pipeline_does_not_start_task2_when_task1_validation_fails(self, tmp_path,
                                                                          monkeypatch):
        """Task 1's own validation gate comes first."""
        called = []

        def fake_step9(*args, **kwargs):
            called.append(True)
            raise AssertionError("Task 2 must not start when Task 1 validation failed")

        data = tmp_path / "data"
        data.mkdir()
        write_csv(data / "target_list.csv", ["target"], [["good.com"]])
        write_csv(data / "match_log.csv", ["url", "sampled_count"],
                  [["good.com/home-buying-guide", 100]])
        write_csv(data / "miss_log.csv", ["url", "sampled_count"], [["other.com/x", 10]])

        monkeypatch.setattr(main, "step9_match_audit", fake_step9)
        monkeypatch.setattr(main, "step7_outputs",
                            lambda *args, **kwargs: {"validation": {"valid": False,
                                                                     "errors": ["broken"],
                                                                     "warnings": []},
                                                     "evaluation": {}})
        monkeypatch.setattr(main, "step8_recommendations",
                            lambda *args, **kwargs: {"recommendations": [],
                                                     "recommendation_validation": {"valid": True,
                                                                                "errors": [],
                                                                                "warnings": []}})
        monkeypatch.setattr(main, "TIMINGS", {})

        results = main.run_pipeline(str(data), str(tmp_path / "out"),
                                    str(DEFAULT_CONFIG_PATH), str(tmp_path / "cache"))

        assert called == []
        assert results["task2"]["ran"] is False
        assert results["task2"]["validation"]["valid"] is False
        assert not (tmp_path / "out" / "task2_recommendations.csv").exists()
