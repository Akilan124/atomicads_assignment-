"""
Combine the Task 2 and Task 3 recommendations into the assignment's final file.

    outputs/recommendations.csv   target,action,level,score,url_count,sampled_count,reason

Task 2 contributes the REMOVE rows: the target-list entries that mostly bring
irrelevant pages. Task 3 contributes the ADD rows: the relevant inventory the
target list is missing. KEEP and REVIEW never appear here - they stay in the
review queues, where a human decides.

A NARROW adds one more thing: the parent is removed AND its supported child
sections are added, because removing the parent without adding the children
would throw away relevant inventory. The two rows always travel together.

Task 1's own recommendation file (written by its Step 8 engine) is preserved
byte for byte as `task1_recommendations.csv` before the final file is written.
"""
from __future__ import annotations

import csv
import os
import shutil
from typing import Dict, List

from stage_provenance import (FINAL_CRITICAL_OUTPUTS, FINAL_MANIFEST,
                              TASK1_CRITICAL_OUTPUTS, TASK2_CRITICAL_OUTPUTS,
                              TASK3_CRITICAL_OUTPUTS, validate_stage_manifest,
                              write_stage_manifest)
from task2_outputs import AUDIT_COLUMNS as TASK2_AUDIT_COLUMNS
from task3_outputs import CANDIDATE_COLUMNS as TASK3_CANDIDATE_COLUMNS
from task3_outputs import (expected_recommendation_metrics,
                            validate_alias_status_consistency)

RECOMMENDATION_COLUMNS = ["target", "action", "level", "score", "url_count",
                           "sampled_count", "reason"]
VALID_ACTIONS = ("add", "remove")
VALID_LEVELS = ("site", "section", "page")

TASK2_RECOMMENDATIONS = "task2_recommendations.csv"
TASK3_RECOMMENDATIONS = "task3_recommendations.csv"
TASK1_RECOMMENDATIONS = "task1_recommendations.csv"
FINAL_RECOMMENDATIONS = "recommendations.csv"


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------
def read_csv(path: str):
    """Read a CSV file: the rows and the header, in that order."""
    with open(path, newline="", encoding="utf-8") as f:
        header = next(csv.reader(f), [])
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return rows, header


def write_csv(path: str, header: List[str], rows: List[Dict]) -> None:
    """Write a CSV atomically with an exact header.

    The consumable path appears only after the complete file is on disk. A
    write or replace failure therefore leaves no partial recommendations file
    that could look current.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = path + ".tmp"
    try:
        with open(temporary, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=header)
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


# --------------------------------------------------------------------------------------
# Building the final rows
# --------------------------------------------------------------------------------------
def build_final_rows(task2_rows: List[Dict], task3_rows: List[Dict]) -> List[Dict]:
    """
    The rows of the final recommendations file.

    Every row of both source files is carried over. Nothing is filtered out
    here: a row with a wrong action or a wrong number must reach the
    validation, not disappear from the file.

    Removals come first (biggest traffic first - that is the impact), then
    additions (most relevant first, then the biggest traffic).
    """
    rows = [dict(row) for row in task2_rows] + [dict(row) for row in task3_rows]

    def sort_key(row):
        action = (row.get("action") or "").strip()
        order = 0 if action == "remove" else (1 if action == "add" else 2)
        score = _as_int(row.get("score"))
        sampled = _as_int(row.get("sampled_count"))
        target = row.get("target") or ""
        if order == 0:
            return (order, -sampled, target)
        if order == 1:
            return (order, -score, -sampled, target)
        return (order, target)

    return sorted(rows, key=sort_key)


def _as_int(value) -> int:
    """A number for sorting. A value that is not a number sorts as -1."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


# --------------------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------------------
def validate_final_rows(rows: List[Dict], targets: List[str], matcher,
                        task2_audit: List[Dict], task3_audit: List[Dict]) -> Dict:
    """
    Check the final rows before they are written.

    The schema must be exact, the actions and levels valid, the numbers
    integers, and every row must be traceable to the audit file it came from.
    """
    errors: List[str] = []
    errors.extend(validate_alias_status_consistency(task3_audit, matcher))
    removed = {row["target"] for row in rows if row["action"] == "remove"}
    staying = [target for target in targets if target not in removed]

    seen = set()
    normalized_existing = {matcher.normalize(target) for target in targets}
    for row in rows:
        target = row["target"]
        normalized_target = matcher.normalize(target)
        if normalized_target in seen:
            errors.append(f"recommendations.csv: duplicate target {target!r}")
        seen.add(normalized_target)
        if row["action"] not in VALID_ACTIONS:
            errors.append(f"recommendations.csv: invalid action {row['action']!r}")
        if row["level"] not in VALID_LEVELS:
            errors.append(f"recommendations.csv: invalid level {row['level']!r}")
        for column in ("score", "url_count", "sampled_count"):
            try:
                int(row[column])
            except (TypeError, ValueError):
                errors.append(f"recommendations.csv: {column} is not an integer for "
                              f"{target!r}: {row[column]!r}")
        if not row["reason"].strip():
            errors.append(f"recommendations.csv: empty reason for {target!r}")
        if row["action"] == "remove":
            if target not in targets:
                errors.append(f"recommendations.csv: remove row for an unknown target "
                              f"{target!r}")
            if "human approval" not in row["reason"].lower():
                errors.append(f"recommendations.csv: remove row for {target!r} does not "
                              f"state that human approval is required")
        else:
            if normalized_target in normalized_existing and target not in removed:
                errors.append(f"recommendations.csv: add row for a target that already "
                              f"exists {target!r}")
            matches = matcher.all_matching_targets(target)
            covered = [t for t in staying if t in matches]
            if covered:
                errors.append(f"recommendations.csv: add row for {target!r} is already "
                              f"covered by {', '.join(covered)}")

    # traceability: every row must exist in the audit file it came from
    task2_removes = {row["target"] for row in task2_audit if row["decision"] == "REMOVE"}
    task2_narrows = {row["target"] for row in task2_audit if row["decision"] == "NARROW"}
    task2_narrow_children = {
        matcher.normalize(child.strip())
        for row in task2_audit if row["decision"] == "NARROW"
        for child in (row.get("supported_children") or "").split(";")
        if child.strip()
    }
    task3_adds = {(matcher.normalize(row["recommended_target"]), row["recommended_level"])
                  for row in task3_audit
                  if row["status"] == "ADD" and row.get("recommended_target")}

    # Every NARROW must publish its parent removal and one add row for each
    # supported child. A removal without its replacement loses relevant pages.
    final_removes = [row["target"] for row in rows if row["action"] == "remove"]
    final_adds = [matcher.normalize(row["target"])
                  for row in rows if row["action"] == "add"]
    for audit_row in task2_audit:
        decision = audit_row.get("decision")
        target = audit_row.get("target")
        if decision == "REMOVE":
            if final_removes.count(target) != 1:
                errors.append(
                    f"recommendations.csv: REMOVE target {target!r} must have exactly "
                    "one removal row")
        elif decision == "NARROW":
            if final_removes.count(target) != 1:
                errors.append(
                    f"recommendations.csv: NARROW parent {target!r} must have exactly "
                    "one removal row")
            children = [child.strip() for child in
                        (audit_row.get("supported_children") or "").split(";")
                        if child.strip()]
            if not children:
                errors.append(
                    f"recommendations.csv: NARROW parent {target!r} has no supported child")
            for child in children:
                if final_adds.count(matcher.normalize(child)) != 1:
                    errors.append(
                        f"recommendations.csv: NARROW parent {target!r} must have exactly "
                        f"one add row for supported child {child!r}")

    for row in rows:
        target = row["target"]
        if row["action"] == "remove":
            if target not in task2_removes and target not in task2_narrows:
                errors.append(f"recommendations.csv: remove row for {target!r} is not in "
                              f"the Task 2 audit")
            else:
                evidence = [audit for audit in task2_audit
                            if audit.get("target") == target
                            and audit.get("decision") in ("REMOVE", "NARROW")]
                if evidence:
                    audit = evidence[0]
                    expected = {
                        "score": audit.get("weighted_score_covered", ""),
                        "url_count": audit.get("url_count_covered", ""),
                        "sampled_count": audit.get("sampled_count_covered", ""),
                    }
                    actual = {column: row.get(column, "") for column in expected}
                    if actual != expected:
                        errors.append(
                            f"recommendations.csv: remove row for {target!r} does not "
                            "match its Task 2 covered metrics")
        else:
            if ((matcher.normalize(target), row["level"]) not in task3_adds
                    and matcher.normalize(target) not in task2_narrow_children):
                errors.append(f"recommendations.csv: add row for {target!r} is not in the "
                              f"Task 3 audit or a supported Task 2 narrowing")
            elif matcher.normalize(target) not in task2_narrow_children:
                try:
                    expected = expected_recommendation_metrics(row, task3_audit, matcher)
                except (TypeError, ValueError):
                    expected = {"error": "unreadable audit metrics"}
                if expected.get("error"):
                    errors.append(
                        f"recommendations.csv: add row for {target!r} has "
                        f"{expected['error']}")
                else:
                    try:
                        actual = {
                            "score": int(row["score"]),
                            "url_count": int(row["url_count"]),
                            "sampled_count": int(row["sampled_count"]),
                        }
                    except (TypeError, ValueError):
                        continue
                    if actual != expected:
                        errors.append(
                            f"recommendations.csv: add row for {target!r} does not "
                            "match its Task 3 audit metrics")

    return {"valid": not errors, "errors": errors, "warnings": []}


# --------------------------------------------------------------------------------------
# Orchestration
# --------------------------------------------------------------------------------------
def is_final_format(rows: List[Dict], header: List[str]) -> bool:
    """
    Is this file already the final file?

    The final file uses the lowercase actions `add` and `remove`. Task 1's own
    recommendation file uses `ADD`, `EXPAND`, `REMOVE` and `REVIEW`. That
    difference tells us whether the file on disk still has to be preserved.
    """
    if header != RECOMMENDATION_COLUMNS:
        return False
    return all((row.get("action") or "") in VALID_ACTIONS for row in rows)


def prepare_final_output(output_dir: str) -> str:
    """Remove the current final file before a refresh begins.

    A legacy Task 1-shaped file is preserved separately once, so old work is
    not lost when finalization fails before its own cleanup can run.
    """
    final_path = os.path.join(output_dir, FINAL_RECOMMENDATIONS)
    preserved = ""
    if not os.path.exists(final_path):
        manifest_path = os.path.join(output_dir, FINAL_MANIFEST)
        if os.path.exists(manifest_path):
            os.remove(manifest_path)
        return preserved
    try:
        existing_rows, existing_header = read_csv(final_path)
        if not is_final_format(existing_rows, existing_header):
            preserved = os.path.join(output_dir, TASK1_RECOMMENDATIONS)
            if not os.path.exists(preserved):
                shutil.copyfile(final_path, preserved)
    except (OSError, csv.Error, UnicodeError):
        # A malformed file is not trustworthy evidence. Remove it; a fresh
        # Task 1 diagnostic file, when present, remains untouched.
        pass
    finally:
        # The consumable final file and its provenance must disappear even when
        # the old file cannot be decoded or classified. Otherwise a failed
        # refresh can leave them looking current.
        for path in (final_path, os.path.join(output_dir, FINAL_MANIFEST)):
            if os.path.exists(path):
                os.remove(path)
    return preserved


def run_final_integration(data_dir: str, output_dir: str, config: Dict) -> Dict:
    """
    Write the final `recommendations.csv` from the Task 2 and Task 3 outputs.

    The order matters:
      1. any stale final file is removed before validation, so a failed or
         interrupted run cannot leave a file that looks current;
      2. the rows are built and checked before the new final file is written;
      3. Task 1's own recommendations file is preserved byte for byte as
         `task1_recommendations.csv` when the old file still uses Task 1's
         legacy action names;
      4. the final file is written and read back.
    """
    from matcher import TargetMatcher

    task2_path = os.path.join(output_dir, TASK2_RECOMMENDATIONS)
    task3_path = os.path.join(output_dir, TASK3_RECOMMENDATIONS)
    task2_audit_path = os.path.join(output_dir, "task2_target_audit.csv")
    task3_audit_path = os.path.join(output_dir, "task3_candidate_audit.csv")
    final_path = os.path.join(output_dir, FINAL_RECOMMENDATIONS)

    # The old final file is invalid from this point until the new one passes
    # every check. Preserve a legacy Task 1 file when present, then remove the
    # stale final output so a failed or interrupted run cannot look current.
    preserved = prepare_final_output(output_dir)

    for path, name in ((task2_path, TASK2_RECOMMENDATIONS),
                       (task3_path, TASK3_RECOMMENDATIONS),
                       (task2_audit_path, "task2_target_audit.csv"),
                       (task3_audit_path, "task3_candidate_audit.csv")):
        if not os.path.exists(path):
            return {"ran": False,
                    "validation": {"valid": False,
                                   "errors": [f"{name}: file not found at {path}"],
                                   "warnings": []},
                    "rows": [], "files": []}

    freshness_errors = []
    freshness_errors.extend(validate_stage_manifest(
        output_dir, "task1", config, data_dir, TASK1_CRITICAL_OUTPUTS))
    freshness_errors.extend(validate_stage_manifest(
        output_dir, "task2", config, data_dir, TASK2_CRITICAL_OUTPUTS))
    freshness_errors.extend(validate_stage_manifest(
        output_dir, "task3", config, data_dir, TASK3_CRITICAL_OUTPUTS))
    if freshness_errors:
        return {"ran": False,
                "validation": {"valid": False, "errors": freshness_errors,
                               "warnings": []},
                "rows": [], "files": []}

    task2_rows, task2_header = read_csv(task2_path)
    task3_rows, task3_header = read_csv(task3_path)
    task2_audit, task2_audit_header = read_csv(task2_audit_path)
    task3_audit, task3_audit_header = read_csv(task3_audit_path)
    schema_errors = []
    if task2_header != RECOMMENDATION_COLUMNS:
        schema_errors.append(
            f"{TASK2_RECOMMENDATIONS}: wrong header {task2_header}")
    if task3_header != RECOMMENDATION_COLUMNS:
        schema_errors.append(
            f"{TASK3_RECOMMENDATIONS}: wrong header {task3_header}")
    if task2_audit_header != TASK2_AUDIT_COLUMNS:
        schema_errors.append(
            f"task2_target_audit.csv: wrong header {task2_audit_header}")
    if task3_audit_header != TASK3_CANDIDATE_COLUMNS:
        schema_errors.append(
            f"task3_candidate_audit.csv: wrong header {task3_audit_header}")
    if schema_errors:
        return {"ran": False,
                "validation": {"valid": False, "errors": schema_errors,
                               "warnings": []},
                "rows": [], "files": []}

    targets = [row["target"].strip() for row in
               read_csv(os.path.join(data_dir, "target_list.csv"))[0]]
    matcher = TargetMatcher(os.path.join(data_dir, "target_list.csv"),
                            lowercase_path=(config.get("matcher") or {}).get("lowercase_path", False))

    rows = build_final_rows(task2_rows, task3_rows)
    validation = validate_final_rows(rows, targets, matcher, task2_audit, task3_audit)

    if not validation["valid"]:
        # Nothing is written and nothing is removed: the files that are on
        # disk stay exactly as they were.
        return {"ran": True, "validation": validation, "rows": rows, "files": [],
                "preserved_task1_file": ""}

    try:
        write_csv(final_path, RECOMMENDATION_COLUMNS, rows)
        manifest_path = write_stage_manifest(
            output_dir, "final", config, data_dir, FINAL_CRITICAL_OUTPUTS)
    except (OSError, FileNotFoundError):
        for path in (final_path, os.path.join(output_dir, FINAL_MANIFEST)):
            if os.path.exists(path):
                os.remove(path)
        raise

    # re-read the file we just wrote and check it again
    written, header = read_csv(final_path)
    if header != RECOMMENDATION_COLUMNS:
        validation = {"valid": False,
                      "errors": validation["errors"] + [f"{FINAL_RECOMMENDATIONS}: wrong "
                                                        f"header {header}"],
                      "warnings": validation["warnings"]}
        os.remove(final_path)
        if os.path.exists(manifest_path):
            os.remove(manifest_path)
        return {"ran": True, "validation": validation, "rows": rows, "files": []}

    counts = {"add": 0, "remove": 0}
    for row in written:
        counts[row["action"]] = counts.get(row["action"], 0) + 1

    return {
        "ran": True,
        "validation": validation,
        "rows": written,
        "counts": counts,
        "preserved_task1_file": preserved,
        "files": [final_path, manifest_path] + ([preserved] if preserved else []),
    }
