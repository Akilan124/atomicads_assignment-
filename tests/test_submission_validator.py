"""Regression tests for the independent submission validator."""
import csv
import json
from pathlib import Path

from matcher import TargetMatcher
from scripts.validate_submission import (Checks, validate_final_recommendations,
                                      validate_stage_freshness,
                                      validate_task3_outputs)
from stage_provenance import (FINAL_CRITICAL_OUTPUTS, TASK1_CRITICAL_OUTPUTS,
                              TASK2_CRITICAL_OUTPUTS, TASK3_CRITICAL_OUTPUTS,
                              write_stage_manifest)
from task2_outputs import AUDIT_COLUMNS as TASK2_AUDIT_COLUMNS
from task3_outputs import CANDIDATE_COLUMNS, RECOMMENDATION_COLUMNS, REVIEW_COLUMNS


def _write_csv(path: Path, header, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=header)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _task3_config():
    block = {
        "min_relevant_urls": 2,
        "min_relevant_sampled_count": 50,
        "min_relevant_traffic_share": 0.70,
        "max_uncertain_traffic_share": 0.30,
    }
    return {"site": dict(block), "section": dict(block)}


def test_fabricated_page_add_without_audit_evidence_fails(tmp_path):
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "outputs"
    data_dir.mkdir()
    output_dir.mkdir()

    target_path = data_dir / "target_list.csv"
    _write_csv(target_path, ["target"], [{"target": "existing.com"}])
    miss_path = data_dir / "miss_log.csv"
    _write_csv(miss_path, ["url", "sampled_count"],
               [{"url": "new.com/page", "sampled_count": 90}])

    audit = {column: "" for column in CANDIDATE_COLUMNS}
    audit.update({
        "url": "new.com/page",
        "score": "88",
        "scored_from": "url",
        "band": "relevant",
        "sampled_count": "90",
        "host": "new.com",
        "section": "new.com/page",
        "uncertain": "False",
        "review_required": "False",
        "crawl_status": "not_candidate",
        "is_opaque": "False",
        "status": "REJECT",
        "reason": "not enough support",
    })
    _write_csv(output_dir / "task3_candidate_audit.csv", CANDIDATE_COLUMNS, [audit])

    recommendation = {
        "target": "new.com/page",
        "action": "add",
        "level": "page",
        "score": "88",
        "url_count": "1",
        "sampled_count": "90",
        "reason": "fabricated recommendation",
    }
    _write_csv(output_dir / "task3_recommendations.csv",
               RECOMMENDATION_COLUMNS, [recommendation])
    _write_csv(output_dir / "task3_review_queue.csv", REVIEW_COLUMNS, [])
    (output_dir / "task3_report.md").write_text(
        "Thresholds used\nAssumptions and limitations\nunvalidated placeholders\n"
        "Review queue\n", encoding="utf-8")

    matcher = TargetMatcher(str(target_path))
    checks = Checks()
    validate_task3_outputs(checks, str(data_dir), str(output_dir),
                           ["existing.com"], matcher, _task3_config())

    assert any("matching ADD audit evidence" in failure for failure in checks.failed)


def test_stage_freshness_check_detects_changed_task1_evidence(tmp_path):
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "outputs"
    data_dir.mkdir()
    output_dir.mkdir()

    _write_csv(data_dir / "target_list.csv", ["target"], [{"target": "existing.com"}])
    _write_csv(data_dir / "match_log.csv", ["url", "sampled_count"],
               [{"url": "existing.com/page", "sampled_count": 10}])
    _write_csv(data_dir / "miss_log.csv", ["url", "sampled_count"],
               [{"url": "new.com/page", "sampled_count": 10}])
    _write_csv(output_dir / "scored_matches.csv",
               ["url", "score", "scored_from", "reason", "matched_target"],
               [{"url": "existing.com/page", "score": 80, "scored_from": "url",
                 "reason": "evidence", "matched_target": "existing.com"}])
    _write_csv(output_dir / "scored_misses.csv",
               ["url", "score", "scored_from", "reason"],
               [{"url": "new.com/page", "score": 80, "scored_from": "url",
                 "reason": "evidence"}])
    (output_dir / "audit.jsonl").write_text(
        '{"total_urls": 2}\n'
        '{"url": "existing.com/page", "crawl_status": "not_candidate"}\n'
        '{"url": "new.com/page", "crawl_status": "not_candidate"}\n',
        encoding="utf-8")

    _write_csv(output_dir / "task2_recommendations.csv", RECOMMENDATION_COLUMNS, [])
    _write_csv(output_dir / "task2_target_audit.csv",
               ["target", "decision", "level"], [])
    _write_csv(output_dir / "task3_recommendations.csv", RECOMMENDATION_COLUMNS, [])
    _write_csv(output_dir / "task3_candidate_audit.csv",
               ["url", "status"], [])
    (output_dir / "task2_review_queue.csv").write_text("", encoding="utf-8")
    (output_dir / "task2_report.md").write_text("task 2 fixture\n", encoding="utf-8")
    (output_dir / "task3_review_queue.csv").write_text("", encoding="utf-8")
    (output_dir / "task3_report.md").write_text("task 3 fixture\n", encoding="utf-8")

    config = {"scoring": {"relevant_min": 70, "review_min": 40}}
    (output_dir / "data_profile.md").write_text("# fixture\n", encoding="utf-8")
    (output_dir / "input_validation.json").write_text(
        '{"valid": true}\n', encoding="utf-8")
    (output_dir / "crawl_report.json").write_text('{}\n', encoding="utf-8")
    (output_dir / "evaluation_report.json").write_text(
        '{"runtimes_seconds": {}}\n', encoding="utf-8")
    (output_dir / "review_sample.csv").write_text("url,score\n", encoding="utf-8")
    _write_csv(output_dir / "task1_recommendations.csv", RECOMMENDATION_COLUMNS, [])
    (output_dir / "task1_recommendation_report.md").write_text(
        "# fixture\n", encoding="utf-8")
    write_stage_manifest(str(output_dir), "task1", config, str(data_dir),
                         TASK1_CRITICAL_OUTPUTS)
    write_stage_manifest(str(output_dir), "task2", config, str(data_dir),
                         TASK2_CRITICAL_OUTPUTS)
    write_stage_manifest(str(output_dir), "task3", config, str(data_dir),
                         TASK3_CRITICAL_OUTPUTS)
    _write_csv(output_dir / "recommendations.csv", RECOMMENDATION_COLUMNS, [])
    write_stage_manifest(str(output_dir), "final", config, str(data_dir),
                         FINAL_CRITICAL_OUTPUTS)

    checks = Checks()
    validate_stage_freshness(checks, str(data_dir), str(output_dir), config)
    assert not checks.failed

    _write_csv(output_dir / "recommendations.csv", RECOMMENDATION_COLUMNS, [{
        "target": "new.com/page", "action": "add", "level": "page",
        "score": "80", "url_count": "1", "sampled_count": "10",
        "reason": "changed final",
    }])
    checks = Checks()
    validate_stage_freshness(checks, str(data_dir), str(output_dir), config)
    assert any("final artifacts are fresh and unmodified" in failure
               for failure in checks.failed)
    _write_csv(output_dir / "recommendations.csv", RECOMMENDATION_COLUMNS, [])
    write_stage_manifest(str(output_dir), "final", config, str(data_dir),
                         FINAL_CRITICAL_OUTPUTS)

    final_manifest_path = output_dir / "final_manifest.json"
    tampered = json.loads(final_manifest_path.read_text(encoding="utf-8"))
    tampered["inputs"]["outputs/task1_manifest.json"] = "0" * 64
    final_manifest_path.write_text(json.dumps(tampered), encoding="utf-8")
    checks = Checks()
    validate_stage_freshness(checks, str(data_dir), str(output_dir), config)
    assert any("final artifacts are fresh and unmodified" in failure
               for failure in checks.failed)
    write_stage_manifest(str(output_dir), "final", config, str(data_dir),
                         FINAL_CRITICAL_OUTPUTS)

    _write_csv(output_dir / "scored_matches.csv",
               ["url", "score", "scored_from", "reason", "matched_target"],
               [{"url": "existing.com/page", "score": 81, "scored_from": "url",
                 "reason": "changed evidence", "matched_target": "existing.com"}])
    checks = Checks()
    validate_stage_freshness(checks, str(data_dir), str(output_dir), config)
    assert any("task2 artifacts are fresh and unmodified" in failure
               for failure in checks.failed)


def test_malformed_task1_recommendation_header_fails_cleanly(tmp_path):
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "outputs"
    data_dir.mkdir()
    output_dir.mkdir()

    target_path = data_dir / "target_list.csv"
    _write_csv(target_path, ["target"], [{"target": "existing.com"}])
    _write_csv(output_dir / "recommendations.csv", RECOMMENDATION_COLUMNS, [])
    _write_csv(output_dir / "task2_recommendations.csv", RECOMMENDATION_COLUMNS, [])
    _write_csv(output_dir / "task3_recommendations.csv", RECOMMENDATION_COLUMNS, [])
    _write_csv(output_dir / "task2_target_audit.csv", TASK2_AUDIT_COLUMNS, [])
    _write_csv(output_dir / "task1_recommendations.csv", ["target", "action"], [])

    matcher = TargetMatcher(str(target_path))
    checks = Checks()
    validate_final_recommendations(
        checks, str(output_dir), ["existing.com"], matcher)

    assert any("task1_recommendations.csv header is exact" in failure
               for failure in checks.failed)


def test_normalized_aliases_validate_against_merged_page_metrics(tmp_path):
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "outputs"
    data_dir.mkdir()
    output_dir.mkdir()

    target_path = data_dir / "target_list.csv"
    _write_csv(target_path, ["target"], [{"target": "existing.com"}])
    aliases = [("new.com/page", 60, 80), ("https://www.new.com/page/", 40, 100)]
    _write_csv(data_dir / "miss_log.csv", ["url", "sampled_count"],
               [{"url": url, "sampled_count": traffic}
                for url, traffic, _ in aliases])

    audits = []
    for url, traffic, score in aliases:
        row = {column: "" for column in CANDIDATE_COLUMNS}
        row.update({
            "url": url,
            "score": str(score),
            "scored_from": "url",
            "band": "relevant",
            "sampled_count": str(traffic),
            "host": "new.com",
            "section": "new.com/page",
            "uncertain": "False",
            "review_required": "False",
            "crawl_status": "not_candidate",
            "is_opaque": "False",
            "status": "ADD",
            "recommended_target": "new.com/page",
            "recommended_level": "page",
            "reason": "fixture evidence",
        })
        audits.append(row)
    _write_csv(output_dir / "task3_candidate_audit.csv", CANDIDATE_COLUMNS, audits)
    _write_csv(output_dir / "task3_recommendations.csv", RECOMMENDATION_COLUMNS, [{
        "target": "new.com/page", "action": "add", "level": "page", "score": "88",
        "url_count": "1", "sampled_count": "100", "reason": "fixture evidence",
    }])
    _write_csv(output_dir / "task3_review_queue.csv", REVIEW_COLUMNS, [])
    (output_dir / "task3_report.md").write_text(
        "Thresholds used\nAssumptions and limitations\nunvalidated placeholders\n"
        "Review queue\n", encoding="utf-8")

    matcher = TargetMatcher(str(target_path))
    checks = Checks()
    validate_task3_outputs(checks, str(data_dir), str(output_dir),
                           ["existing.com"], matcher, _task3_config())

    assert "every task3 recommendation is tied to matching ADD audit evidence and metrics" \
        not in checks.failed
    assert not checks.failed


def test_normalized_duplicate_task3_recommendations_fail(tmp_path):
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "outputs"
    data_dir.mkdir()
    output_dir.mkdir()

    target_path = data_dir / "target_list.csv"
    _write_csv(target_path, ["target"], [{"target": "existing.com"}])
    _write_csv(data_dir / "miss_log.csv", ["url", "sampled_count"],
               [{"url": "new.com/page", "sampled_count": 90}])

    audit = {column: "" for column in CANDIDATE_COLUMNS}
    audit.update({
        "url": "new.com/page",
        "score": "88",
        "scored_from": "url",
        "band": "relevant",
        "sampled_count": "90",
        "host": "new.com",
        "section": "new.com/page",
        "uncertain": "False",
        "review_required": "False",
        "crawl_status": "not_candidate",
        "is_opaque": "False",
        "status": "ADD",
        "recommended_target": "new.com/page",
        "recommended_level": "page",
        "reason": "fixture evidence",
    })
    _write_csv(output_dir / "task3_candidate_audit.csv", CANDIDATE_COLUMNS, [audit])
    rows = [{
        "target": target, "action": "add", "level": "page", "score": "88",
        "url_count": "1", "sampled_count": "90", "reason": "fixture evidence",
    } for target in ("new.com/page", "https://www.new.com/page/")]
    _write_csv(output_dir / "task3_recommendations.csv", RECOMMENDATION_COLUMNS, rows)
    _write_csv(output_dir / "task3_review_queue.csv", REVIEW_COLUMNS, [])
    (output_dir / "task3_report.md").write_text(
        "Thresholds used\nAssumptions and limitations\nunvalidated placeholders\n"
        "Review queue\n", encoding="utf-8")

    matcher = TargetMatcher(str(target_path))
    checks = Checks()
    validate_task3_outputs(checks, str(data_dir), str(output_dir),
                           ["existing.com"], matcher, _task3_config())

    assert "task3_recommendations.csv has no duplicate target" in checks.failed


def test_section_aliases_sum_traffic_without_inflating_page_count(tmp_path):
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "outputs"
    data_dir.mkdir()
    output_dir.mkdir()

    target_path = data_dir / "target_list.csv"
    _write_csv(target_path, ["target"], [{"target": "existing.com"}])
    audit_specs = [
        ("new.com/guides/one", 60, 80),
        ("https://www.new.com/guides/one/", 40, 100),
        ("new.com/guides/two", 50, 90),
    ]
    _write_csv(data_dir / "miss_log.csv", ["url", "sampled_count"],
               [{"url": url, "sampled_count": traffic}
                for url, traffic, _ in audit_specs])

    audits = []
    for url, traffic, score in audit_specs:
        row = {column: "" for column in CANDIDATE_COLUMNS}
        row.update({
            "url": url,
            "score": str(score),
            "scored_from": "url",
            "band": "relevant",
            "sampled_count": str(traffic),
            "host": "new.com",
            "section": "new.com/guides",
            "uncertain": "False",
            "review_required": "False",
            "crawl_status": "not_candidate",
            "is_opaque": "False",
            "status": "ADD",
            "recommended_target": "new.com/guides",
            "recommended_level": "section",
            "section_certain_relevant_distinct_urls": "2",
            "section_certain_relevant_sampled_count": "150",
            "section_certain_relevant_traffic_share": "1.0000",
            "section_uncertain_traffic_share": "0.0000",
            "reason": "fixture evidence",
        })
        audits.append(row)
    _write_csv(output_dir / "task3_candidate_audit.csv", CANDIDATE_COLUMNS, audits)
    _write_csv(output_dir / "task3_recommendations.csv", RECOMMENDATION_COLUMNS, [{
        "target": "new.com/guides", "action": "add", "level": "section", "score": "89",
        "url_count": "2", "sampled_count": "150", "reason": "fixture evidence",
    }])
    _write_csv(output_dir / "task3_review_queue.csv", REVIEW_COLUMNS, [])
    (output_dir / "task3_report.md").write_text(
        "Thresholds used\nAssumptions and limitations\nunvalidated placeholders\n"
        "Review queue\n", encoding="utf-8")

    matcher = TargetMatcher(str(target_path))
    checks = Checks()
    validate_task3_outputs(checks, str(data_dir), str(output_dir),
                           ["existing.com"], matcher, _task3_config())

    assert "every task3 recommendation is tied to matching ADD audit evidence and metrics" \
        not in checks.failed
    assert not checks.failed


def test_mixed_alias_statuses_fail_task3_validation(tmp_path):
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "outputs"
    data_dir.mkdir()
    output_dir.mkdir()

    target_path = data_dir / "target_list.csv"
    _write_csv(target_path, ["target"], [{"target": "existing.com"}])
    urls = ["new.com/page", "https://www.new.com/page/"]
    _write_csv(data_dir / "miss_log.csv", ["url", "sampled_count"],
               [{"url": url, "sampled_count": 90} for url in urls])

    audits = []
    for url, status in zip(urls, ("ADD", "REVIEW")):
        row = {column: "" for column in CANDIDATE_COLUMNS}
        row.update({
            "url": url,
            "score": "88",
            "scored_from": "url",
            "band": "relevant",
            "sampled_count": "90",
            "host": "new.com",
            "section": "new.com/page",
            "uncertain": "False",
            "review_required": "False",
            "crawl_status": "not_candidate",
            "is_opaque": "False",
            "status": status,
            "recommended_target": "new.com/page" if status == "ADD" else "",
            "recommended_level": "page" if status == "ADD" else "",
            "reason": "fixture evidence",
        })
        audits.append(row)
    _write_csv(output_dir / "task3_candidate_audit.csv", CANDIDATE_COLUMNS, audits)
    _write_csv(output_dir / "task3_recommendations.csv", RECOMMENDATION_COLUMNS, [{
        "target": "new.com/page", "action": "add", "level": "page", "score": "88",
        "url_count": "1", "sampled_count": "90", "reason": "fixture evidence",
    }])
    review = {column: "" for column in REVIEW_COLUMNS}
    review.update({
        "url": urls[1], "score": "88", "sampled_count": "90", "band": "relevant",
        "host": "new.com", "section": "new.com/page", "crawl_status": "not_candidate",
        "is_opaque": "False", "review_required": "False",
        "reason_for_review": "review", "missing_evidence": "review",
        "what_to_check": "review",
    })
    _write_csv(output_dir / "task3_review_queue.csv", REVIEW_COLUMNS, [review])
    (output_dir / "task3_report.md").write_text(
        "Thresholds used\nAssumptions and limitations\nunvalidated placeholders\n"
        "Review queue\n", encoding="utf-8")

    matcher = TargetMatcher(str(target_path))
    checks = Checks()
    validate_task3_outputs(checks, str(data_dir), str(output_dir),
                           ["existing.com"], matcher, _task3_config())

    assert any("normalized Task 3 aliases share one status" in failure
               for failure in checks.failed)


def test_normalized_duplicate_final_recommendations_fail(tmp_path):
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "outputs"
    data_dir.mkdir()
    output_dir.mkdir()

    target_path = data_dir / "target_list.csv"
    _write_csv(target_path, ["target"], [{"target": "existing.com"}])
    rows = [{
        "target": target, "action": "add", "level": "page", "score": "88",
        "url_count": "1", "sampled_count": "90", "reason": "fixture evidence",
    } for target in ("new.com/page", "https://www.new.com/page/")]
    _write_csv(output_dir / "recommendations.csv", RECOMMENDATION_COLUMNS, rows)
    _write_csv(output_dir / "task2_recommendations.csv", RECOMMENDATION_COLUMNS, [])
    _write_csv(output_dir / "task3_recommendations.csv", RECOMMENDATION_COLUMNS, rows)
    _write_csv(output_dir / "task2_target_audit.csv", TASK2_AUDIT_COLUMNS, [])

    matcher = TargetMatcher(str(target_path))
    checks = Checks()
    validate_final_recommendations(checks, str(output_dir), ["existing.com"], matcher)

    assert "recommendations.csv has no duplicate target" in checks.failed


def test_malformed_task2_audit_fails_cleanly_in_final_validation(tmp_path):
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "outputs"
    data_dir.mkdir()
    output_dir.mkdir()

    target_path = data_dir / "target_list.csv"
    _write_csv(target_path, ["target"], [{"target": "existing.com"}])
    _write_csv(output_dir / "recommendations.csv", RECOMMENDATION_COLUMNS, [])
    _write_csv(output_dir / "task2_recommendations.csv", RECOMMENDATION_COLUMNS, [])
    _write_csv(output_dir / "task3_recommendations.csv", RECOMMENDATION_COLUMNS, [])
    _write_csv(output_dir / "task2_target_audit.csv", ["target", "level"],
               [{"target": "existing.com", "level": "site"}])

    matcher = TargetMatcher(str(target_path))
    checks = Checks()
    validate_final_recommendations(
        checks, str(output_dir), ["existing.com"], matcher)

    assert any("task2_target_audit.csv header is exact" in failure
               for failure in checks.failed)
