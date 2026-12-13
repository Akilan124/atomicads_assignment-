"""
Validate the submission against the assignment's requirements.

    python scripts/validate_submission.py --data-dir data --output-dir outputs

Every check prints PASS or FAIL with the numbers behind it. The script exits
non-zero when a check fails, so it can be used as a gate.

It checks the files, not the code: it re-reads the inputs and the outputs and
verifies that they agree. Nothing here scores, crawls or downloads anything.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import yaml  # noqa: E402

from matcher import TargetMatcher  # noqa: E402

REQUIRED_FILES = [
    "scored_matches.csv",
    "scored_misses.csv",
    "recommendations.csv",
    "task2_target_audit.csv",
    "task2_recommendations.csv",
    "task2_review_queue.csv",
    "task2_report.md",
    "task3_candidate_audit.csv",
    "task3_recommendations.csv",
    "task3_review_queue.csv",
    "task3_report.md",
    "task1_recommendations.csv",
]

MATCH_HEADER = ["url", "score", "scored_from", "reason", "matched_target"]
MISS_HEADER = ["url", "score", "scored_from", "reason"]
RECOMMENDATION_HEADER = ["target", "action", "level", "score", "url_count", "sampled_count", "reason"]
VALID_SCORED_FROM = {"url", "crawl", "crawl_failed"}
VALID_ACTIONS = {"add", "remove"}
VALID_LEVELS = {"site", "section", "page"}
VALID_DECISIONS = {"KEEP", "NARROW", "REMOVE", "REVIEW"}


class Checks:
    """Collects the check results and prints them."""

    def __init__(self):
        self.results = []

    def check(self, name, ok, detail=""):
        self.results.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))
        return bool(ok)

    @property
    def failed(self):
        return [name for name, ok, _ in self.results if not ok]


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    with open(path, newline="", encoding="utf-8") as f:
        header = next(csv.reader(f), [])
    return rows, header


def read_log(path):
    with open(path, newline="", encoding="utf-8") as f:
        return {row["url"].strip(): int(row["sampled_count"]) for row in csv.DictReader(f)}


def validate_task1_outputs(checks, data_dir, output_dir, target_list, matcher):
    """The two scored files: every input URL exactly once, valid scores, right reason."""
    match_log = read_log(os.path.join(data_dir, "match_log.csv"))
    miss_log = read_log(os.path.join(data_dir, "miss_log.csv"))

    rows, header = read_csv(os.path.join(output_dir, "scored_matches.csv"))
    checks.check("scored_matches.csv header is exact", header == MATCH_HEADER, str(header))
    urls = [row["url"] for row in rows]
    checks.check("scored_matches.csv has every match-log URL exactly once",
                 sorted(urls) == sorted(match_log) and len(urls) == len(set(urls)),
                 f"{len(urls)} rows vs {len(match_log)} log rows")
    bad_scores = [r["url"] for r in rows if not (r["score"].isdigit() and 0 <= int(r["score"]) <= 100)]
    checks.check("scored_matches.csv scores are integers in 0..100", not bad_scores,
                 f"{len(bad_scores)} bad")
    bad_source = [r["url"] for r in rows if r["scored_from"] not in VALID_SCORED_FROM]
    checks.check("scored_matches.csv scored_from values are valid", not bad_source,
                 f"{len(bad_source)} bad")
    no_reason = [r["url"] for r in rows if not r["reason"].strip()]
    checks.check("scored_matches.csv every row has a reason", not no_reason, f"{len(no_reason)} empty")
    unknown = [r["url"] for r in rows if r["matched_target"] not in target_list]
    checks.check("scored_matches.csv matched_target is always in the target list", not unknown,
                 f"{len(unknown)} unknown")
    wrong = [r["url"] for r in rows
             if matcher.match(r["url"]).matched_target != r["matched_target"]]
    checks.check("scored_matches.csv matched_target is the longest match (re-checked)",
                 not wrong, f"{len(wrong)} wrong")

    rows, header = read_csv(os.path.join(output_dir, "scored_misses.csv"))
    checks.check("scored_misses.csv header is exact", header == MISS_HEADER, str(header))
    urls = [row["url"] for row in rows]
    checks.check("scored_misses.csv has every miss-log URL exactly once",
                 sorted(urls) == sorted(miss_log) and len(urls) == len(set(urls)),
                 f"{len(urls)} rows vs {len(miss_log)} log rows")
    bad_scores = [r["url"] for r in rows if not (r["score"].isdigit() and 0 <= int(r["score"]) <= 100)]
    checks.check("scored_misses.csv scores are integers in 0..100", not bad_scores,
                 f"{len(bad_scores)} bad")
    no_reason = [r["url"] for r in rows if not r["reason"].strip()]
    checks.check("scored_misses.csv every row has a reason", not no_reason, f"{len(no_reason)} empty")
    matched = [r["url"] for r in rows if matcher.match(r["url"]).matched]
    checks.check("no miss-log URL matches an existing target", not matched, f"{len(matched)} matched")
    return match_log, miss_log


def validate_task2_outputs(checks, data_dir, output_dir, target_list, config):
    """Task 2: audit rows, recommendation rows, review queue and the report."""
    task2_config = config.get("task2") or {}
    audit_rows, audit_header = read_csv(os.path.join(output_dir, "task2_target_audit.csv"))
    checks.check("task2_target_audit.csv has one row per target",
                 [r["target"] for r in audit_rows] == target_list,
                 f"{len(audit_rows)} rows vs {len(target_list)} targets")
    bad = [r["target"] for r in audit_rows if r["decision"] not in VALID_DECISIONS]
    checks.check("task2_target_audit.csv decisions are valid", not bad, f"{len(bad)} bad")
    bad = [r["target"] for r in audit_rows if r["level"] not in VALID_LEVELS]
    checks.check("task2_target_audit.csv levels are valid", not bad, f"{len(bad)} bad")
    bad = [r["target"] for r in audit_rows
           if not (r["url_count"].isdigit() and r["sampled_count"].isdigit())]
    checks.check("task2_target_audit.csv counts are integers", not bad, f"{len(bad)} bad")

    rec_rows, rec_header = read_csv(os.path.join(output_dir, "task2_recommendations.csv"))
    checks.check("task2_recommendations.csv header is the assignment schema",
                 rec_header == RECOMMENDATION_HEADER, str(rec_header))
    checks.check("task2_recommendations.csv only has add/remove rows",
                 all(r["action"] in VALID_ACTIONS for r in rec_rows),
                 f"{len(rec_rows)} rows")
    checks.check("task2_recommendations.csv levels are valid",
                 all(r["level"] in VALID_LEVELS for r in rec_rows))
    checks.check("task2_recommendations.csv numbers are integers",
                 all(r["score"].isdigit() and r["url_count"].isdigit() and r["sampled_count"].isdigit()
                     for r in rec_rows))
    checks.check("task2_recommendations.csv has no duplicate target/action pairs",
                 len({(r["target"], r["action"]) for r in rec_rows}) == len(rec_rows))
    unknown = [r["target"] for r in rec_rows
               if r["action"] == "remove" and r["target"] not in target_list]
    checks.check("every task2 remove target exists in the target list", not unknown,
                 f"{len(unknown)} unknown")
    existing = [r["target"] for r in rec_rows
                if r["action"] == "add" and r["target"] in target_list]
    checks.check("no task2 add target is already on the target list", not existing,
                 f"{len(existing)} existing")

    # every REMOVE in the audit has exactly one remove row, and its numbers are
    # the covered numbers from the audit row
    audit_by_target = {r["target"]: r for r in audit_rows}
    remove_targets = {r["target"] for r in audit_rows if r["decision"] == "REMOVE"}
    row_targets = {r["target"] for r in rec_rows if r["action"] == "remove"}
    checks.check("every REMOVE target has a remove row, and no other target does",
                 remove_targets == row_targets,
                 f"{len(remove_targets)} removals, {len(row_targets)} rows")
    mismatched = []
    for row in rec_rows:
        if row["action"] != "remove":
            continue
        audit = audit_by_target.get(row["target"])
        if audit is None:
            mismatched.append(row["target"])
            continue
        if (row["url_count"] != audit["url_count_covered"]
                or row["sampled_count"] != audit["sampled_count_covered"]
                or row["score"] != audit["weighted_score_covered"]):
            mismatched.append(row["target"])
    checks.check("remove rows use the covered metrics of the audit row", not mismatched,
                 f"{len(mismatched)} mismatched")
    keep_review = [r["target"] for r in audit_rows
                   if r["decision"] in ("KEEP", "REVIEW") and r["target"] in row_targets]
    checks.check("KEEP and REVIEW targets never get a recommendation row", not keep_review,
                 f"{len(keep_review)} bad")

    review_rows, review_header = read_csv(os.path.join(output_dir, "task2_review_queue.csv"))
    review_targets = {r["target"] for r in audit_rows if r["decision"] == "REVIEW"}
    checks.check("the review queue holds exactly the REVIEW targets",
                 {r["target"] for r in review_rows} == review_targets,
                 f"{len(review_rows)} rows vs {len(review_targets)} REVIEW targets")
    checks.check("every review row explains what is missing and what to check",
                 all(r["reason_for_review"].strip() and r["missing_evidence"].strip()
                     and r["what_to_check"].strip() for r in review_rows))

    # evidence: a remove row must sit on the traffic that the audit row reports
    evidence_bad = []
    for row in rec_rows:
        if row["action"] != "remove":
            continue
        audit = audit_by_target.get(row["target"])
        if audit and float(audit["relevant_traffic_share"] or 0) > \
                task2_config["remove"]["max_relevant_traffic_share"]:
            evidence_bad.append(row["target"])
    checks.check("no remove row contradicts the remove thresholds", not evidence_bad,
                 f"{len(evidence_bad)} bad")

    report = open(os.path.join(output_dir, "task2_report.md"), encoding="utf-8").read()
    for needle in ("audit records ignored", "Single-URL evidence", "unvalidated placeholders",
                   "Crawl limitations", "Thresholds used"):
        checks.check(f"task2_report.md states '{needle}'", needle in report)

    # the low-evidence removals must be named in the report
    single = [r["target"] for r in audit_rows
              if r["decision"] == "REMOVE" and r["url_count_covered"] == "1"]
    missing = [t for t in single if t not in report]
    checks.check("every single-URL removal is named in the report", not missing,
                 f"{len(single)} single-URL removals, {len(missing)} unnamed")
    return audit_rows, rec_rows, review_rows


def validate_task3_outputs(checks, data_dir, output_dir, target_list, matcher):
    """Task 3: the candidate audit, the add rows and the review queue."""
    miss_log = read_log(os.path.join(data_dir, "miss_log.csv"))

    audit_rows, audit_header = read_csv(os.path.join(output_dir, "task3_candidate_audit.csv"))
    checks.check("task3_candidate_audit.csv holds every miss-log URL exactly once",
                 sorted(row["url"] for row in audit_rows) == sorted(miss_log)
                 and len(audit_rows) == len(set(row["url"] for row in audit_rows)),
                 f"{len(audit_rows)} rows vs {len(miss_log)} URLs")
    bad = [row["url"] for row in audit_rows
           if row["status"] not in ("ADD", "REVIEW", "REJECT", "COVERED")]
    checks.check("task3_candidate_audit.csv statuses are valid", not bad, f"{len(bad)} bad")
    bad = [row["url"] for row in audit_rows if not row["reason"].strip()]
    checks.check("task3_candidate_audit.csv every row has a reason", not bad, f"{len(bad)} empty")
    no_evidence = [row["url"] for row in audit_rows
                   if row["status"] == "ADD" and not row["recommended_target"].strip()]
    checks.check("every ADD row names the entry it supports", not no_evidence,
                 f"{len(no_evidence)} bad")
    bad = [row["url"] for row in audit_rows
           if row["status"] == "ADD" and row["recommended_level"] not in VALID_LEVELS]
    checks.check("every ADD row has a valid level", not bad, f"{len(bad)} bad")

    rec_rows, rec_header = read_csv(os.path.join(output_dir, "task3_recommendations.csv"))
    checks.check("task3_recommendations.csv header is the assignment schema",
                 rec_header == RECOMMENDATION_HEADER, str(rec_header))
    checks.check("task3_recommendations.csv only has add rows",
                 all(row["action"] == "add" for row in rec_rows), f"{len(rec_rows)} rows")
    checks.check("task3_recommendations.csv levels are valid",
                 all(row["level"] in VALID_LEVELS for row in rec_rows))
    checks.check("task3_recommendations.csv numbers are integers",
                 all(row["score"].isdigit() and row["url_count"].isdigit()
                     and row["sampled_count"].isdigit() for row in rec_rows))
    checks.check("task3_recommendations.csv has no duplicate target",
                 len({row["target"] for row in rec_rows}) == len(rec_rows),
                 f"{len(rec_rows)} rows")
    existing = [row["target"] for row in rec_rows if row["target"] in target_list]
    checks.check("no task3 add target is already on the target list", not existing,
                 f"{len(existing)} existing")
    covered = [row["target"] for row in rec_rows
               if matcher.all_matching_targets(row["target"])]
    checks.check("no task3 add target is already covered by an existing entry",
                 not covered, f"{len(covered)} covered")

    # a page-level entry must not be the whole domain: one page is not enough
    over_broad = [row["target"] for row in rec_rows
                  if row["level"] in ("site", "section") and int(row["url_count"]) < 2]
    checks.check("no site or section is proposed on the strength of one page",
                 not over_broad, f"{len(over_broad)} bad")

    review_rows, review_header = read_csv(os.path.join(output_dir, "task3_review_queue.csv"))
    review_targets = {row["url"] for row in audit_rows if row["status"] == "REVIEW"}
    checks.check("the task3 review queue holds exactly the REVIEW rows",
                 {row["url"] for row in review_rows} == review_targets,
                 f"{len(review_rows)} rows vs {len(review_targets)} REVIEW URLs")
    checks.check("every task3 review row explains what is missing and what to check",
                 all(row["reason_for_review"].strip() and row["missing_evidence"].strip()
                     and row["what_to_check"].strip() for row in review_rows))

    report = open(os.path.join(output_dir, "task3_report.md"), encoding="utf-8").read()
    for needle in ("Thresholds used", "Assumptions and limitations", "unvalidated placeholders",
                   "Review queue"):
        checks.check(f"task3_report.md states '{needle}'", needle in report)
    return audit_rows, rec_rows, review_rows


def validate_final_recommendations(checks, output_dir, target_list, matcher):
    """The final file: Task 2 removals + Task 3 additions."""
    rows, header = read_csv(os.path.join(output_dir, "recommendations.csv"))
    checks.check("recommendations.csv header is exact", header == RECOMMENDATION_HEADER,
                 str(header))
    checks.check("recommendations.csv only has add/remove rows",
                 all(row["action"] in VALID_ACTIONS for row in rows), f"{len(rows)} rows")
    checks.check("recommendations.csv levels are valid",
                 all(row["level"] in VALID_LEVELS for row in rows))
    checks.check("recommendations.csv numbers are integers",
                 all(row["score"].isdigit() and row["url_count"].isdigit()
                     and row["sampled_count"].isdigit() for row in rows))
    checks.check("recommendations.csv every row has a reason",
                 all(row["reason"].strip() for row in rows))
    targets = [row["target"] for row in rows]
    checks.check("recommendations.csv has no duplicate target",
                 len(targets) == len(set(targets)), f"{len(targets)} rows")
    unknown = [row["target"] for row in rows
               if row["action"] == "remove" and row["target"] not in target_list]
    checks.check("every remove target is on the target list", not unknown,
                 f"{len(unknown)} unknown")
    existing = [row["target"] for row in rows
                if row["action"] == "add" and row["target"] in target_list]
    checks.check("no add target is already on the target list", not existing,
                 f"{len(existing)} existing")

    # the final file must be exactly the union of the two audit files
    task2_rows, _ = read_csv(os.path.join(output_dir, "task2_recommendations.csv"))
    task3_rows, _ = read_csv(os.path.join(output_dir, "task3_recommendations.csv"))
    task2_removes = {row["target"] for row in task2_rows if row["action"] == "remove"}
    task3_adds = {row["target"] for row in task3_rows if row["action"] == "add"}
    final_removes = {row["target"] for row in rows if row["action"] == "remove"}
    final_adds = {row["target"] for row in rows if row["action"] == "add"}
    checks.check("the remove rows are exactly the Task 2 removals",
                 final_removes == task2_removes,
                 f"{len(final_removes)} vs {len(task2_removes)}")
    checks.check("the add rows are exactly the Task 3 additions",
                 final_adds == task3_adds,
                 f"{len(final_adds)} vs {len(task3_adds)}")

    # Task 1's own file is preserved and still uses its own actions
    task1_path = os.path.join(output_dir, "task1_recommendations.csv")
    if os.path.exists(task1_path):
        task1_rows, task1_header = read_csv(task1_path)
        checks.check("task1_recommendations.csv keeps Task 1's own action names",
                     all(row["action"] in ("ADD", "EXPAND", "REMOVE", "REVIEW")
                         for row in task1_rows),
                     f"{len(task1_rows)} rows")
    return rows


def main():
    parser = argparse.ArgumentParser(description="Validate the assignment submission")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--output-dir", default="outputs")
    parser.add_argument("--config", default="config/campaign.yaml")
    args = parser.parse_args()

    checks = Checks()
    print("== required files ==")
    for name in REQUIRED_FILES:
        path = os.path.join(args.output_dir, name)
        checks.check(f"{name} exists", os.path.exists(path),
                     f"{os.path.getsize(path)} bytes" if os.path.exists(path) else "missing")

    config = yaml.safe_load(open(args.config, encoding="utf-8"))
    target_list = [row["target"].strip() for row in
                   csv.DictReader(open(os.path.join(args.data_dir, "target_list.csv"),
                                       encoding="utf-8"))]
    matcher = TargetMatcher(os.path.join(args.data_dir, "target_list.csv"),
                            lowercase_path=(config.get("matcher") or {}).get("lowercase_path", False))

    print("== task 1 outputs ==")
    validate_task1_outputs(checks, args.data_dir, args.output_dir, target_list, matcher)

    print("== task 2 outputs ==")
    validate_task2_outputs(checks, args.data_dir, args.output_dir, target_list, config)

    print("== task 3 outputs ==")
    validate_task3_outputs(checks, args.data_dir, args.output_dir, target_list, matcher)

    print("== final recommendations ==")
    validate_final_recommendations(checks, args.output_dir, target_list, matcher)

    print()
    if checks.failed:
        print(f"RESULT: FAIL - {len(checks.failed)} check(s) failed:")
        for name in checks.failed:
            print(f"  - {name}")
        return 1
    print(f"RESULT: PASS - {len(checks.results)} checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
