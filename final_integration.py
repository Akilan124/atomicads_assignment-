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
    """Write a CSV with an exact header."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=header)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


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
    removed = {row["target"] for row in rows if row["action"] == "remove"}
    staying = [target for target in targets if target not in removed]

    seen = set()
    for row in rows:
        target = row["target"]
        if target in seen:
            errors.append(f"recommendations.csv: duplicate target {target!r}")
        seen.add(target)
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
        else:
            if target in targets and target not in removed:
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
    task3_adds = {row["recommended_target"] for row in task3_audit
                  if row["status"] == "ADD" and row.get("recommended_target")}
    for row in rows:
        target = row["target"]
        if row["action"] == "remove":
            if target not in task2_removes and target not in task2_narrows:
                errors.append(f"recommendations.csv: remove row for {target!r} is not in "
                              f"the Task 2 audit")
        else:
            if target not in task3_adds and target not in task2_narrows:
                errors.append(f"recommendations.csv: add row for {target!r} is not in the "
                              f"Task 3 audit")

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


def run_final_integration(data_dir: str, output_dir: str, config: Dict) -> Dict:
    """
    Write the final `recommendations.csv` from the Task 2 and Task 3 outputs.

    The order matters:
      1. the rows are built and checked FIRST, so a broken run never touches
         a file that is already on disk;
      2. Task 1's own recommendations file is preserved byte for byte as
         `task1_recommendations.csv` - but only when the file on disk is still
         Task 1's own file, so a second run cannot overwrite the preserved
         copy with the final file;
      3. the final file is written and read back.
    """
    from matcher import TargetMatcher

    task2_path = os.path.join(output_dir, TASK2_RECOMMENDATIONS)
    task3_path = os.path.join(output_dir, TASK3_RECOMMENDATIONS)
    task2_audit_path = os.path.join(output_dir, "task2_target_audit.csv")
    task3_audit_path = os.path.join(output_dir, "task3_candidate_audit.csv")
    final_path = os.path.join(output_dir, FINAL_RECOMMENDATIONS)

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

    task2_rows, _ = read_csv(task2_path)
    task3_rows, _ = read_csv(task3_path)
    task2_audit, _ = read_csv(task2_audit_path)
    task3_audit, _ = read_csv(task3_audit_path)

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

    # Task 1's own recommendations file is preserved before the final file is
    # written. A file that is already in the final format is left alone.
    preserved = ""
    if os.path.exists(final_path):
        existing_rows, existing_header = read_csv(final_path)
        if not is_final_format(existing_rows, existing_header):
            preserved = os.path.join(output_dir, TASK1_RECOMMENDATIONS)
            shutil.copyfile(final_path, preserved)

    write_csv(final_path, RECOMMENDATION_COLUMNS, rows)

    # re-read the file we just wrote and check it again
    written, header = read_csv(final_path)
    if header != RECOMMENDATION_COLUMNS:
        validation = {"valid": False,
                      "errors": validation["errors"] + [f"{FINAL_RECOMMENDATIONS}: wrong "
                                                        f"header {header}"],
                      "warnings": validation["warnings"]}
        os.remove(final_path)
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
        "files": [final_path] + ([preserved] if preserved else []),
    }
