"""
Task 2 - Match Audit. Part 3: the four output files.

    task2_target_audit.csv    one row per existing target with all its metrics
    task2_recommendations.csv  the proposed changes (add / remove only)
    task2_review_queue.csv    the targets a human has to look at
    task2_report.md           what the run found, and what it cannot tell us

Every number in these files comes from the run. Nothing is estimated.

The other two Task 2 files:
    task2_match_audit.py  - loading, validation and the per-URL records
    task2_rules.py        - the pure rules (band, uncertainty, aggregation, decisions)

WHY `build_rows` LIVES HERE
    The plan lists `build_rows` next to the other rules, but `task2_rules.py` is
    already at the project's 500-line limit. It is a pure function here as well:
    plain dicts in, plain dicts out.
"""
from __future__ import annotations

import csv
import os
from typing import Dict, List, Optional

from task2_rules import round_half_up

# --------------------------------------------------------------------------------------
# The output contracts
# --------------------------------------------------------------------------------------
RECOMMENDATION_COLUMNS = ["target", "action", "level", "score", "url_count",
                           "sampled_count", "reason"]
VALID_ACTIONS = ("add", "remove")
VALID_LEVELS = ("site", "section", "page")
VALID_DECISIONS = ("KEEP", "NARROW", "REMOVE", "REVIEW")

AUDIT_COLUMNS = [
    "target", "level", "decision",
    "url_count", "distinct_url_count", "sampled_count", "weighted_score",
    "relevant_count", "review_count", "irrelevant_count", "uncertain_url_count",
    "conflict_url_count",
    "relevant_sampled_count", "review_sampled_count", "irrelevant_sampled_count",
    "uncertain_sampled_count", "conflict_sampled_count",
    "relevant_url_share", "review_url_share", "irrelevant_url_share", "uncertain_url_share",
    "conflict_url_share",
    "relevant_traffic_share", "review_traffic_share", "irrelevant_traffic_share",
    "uncertain_traffic_share", "conflict_traffic_share",
    "url_count_covered", "sampled_count_covered", "weighted_score_covered",
    "urls_owned_elsewhere", "urls_owned_elsewhere_sampled_count",
    "children_found", "children_supported", "supported_children", "retained",
    "retained_non_irrelevant_traffic_share", "unresolved_outside_children_traffic_share",
    "kept_non_irrelevant_traffic", "parent_non_irrelevant_traffic",
    "unresolved_outside_children_traffic",
    "decision_explanation", "reason_for_review",
]

REVIEW_COLUMNS = [
    "target", "level", "url_count", "distinct_url_count", "sampled_count", "weighted_score",
    "relevant_traffic_share", "irrelevant_traffic_share", "uncertain_traffic_share",
    "conflict_url_count", "conflict_traffic_share",
    "retained", "retained_non_irrelevant_traffic_share",
    "unresolved_outside_children_traffic_share",
    "reason_for_review", "missing_evidence", "what_to_check", "candidate_pages",
]

# The limitations the report always states (plan section 15). They are facts about
# what the run can and cannot see, so they never change with the data.
ASSUMPTIONS = [
    "The logs hold only the **top** pages by volume, so every number here describes a "
    "biased sample of what the target list really matches.",
    "Target level (site / section / page) is a heuristic: an entry with no observed URL "
    "below it is treated as a page.",
    "Narrowing uses one path level per run (the first segment below the entry). Deeper "
    "narrowing happens on the next run of the loop.",
    "Removing a parent also stops the pages under it that no supported child covers.",
    "A narrowing `add` row reports match-log evidence for `url_count` and `sampled_count`, "
    "because the child only re-covers URLs that already match the parent. Keep that note "
    "when Task 3 merges the two lists.",
    "A child that is already a target-list entry cannot appear in a parent's child list; "
    "its URLs are attributed to it.",
    "Scores in the CSV files are rounded half up (floor(x + 0.5)); shares are written with "
    "four decimals. An empty cell means 'no data', not zero.",
    "A REMOVE decision is a removal candidate, never an automatic change. Human approval "
    "is required before the target list is edited.",
    "A narrowing must retain at least the configured share of both relevant traffic and "
    "all potentially useful traffic. Review-band or unmeasurable pages outside the "
    "supported children stay in REVIEW rather than being silently discarded.",
    "Decisions use the **attributed** metrics (the URLs Task 1 gave the entry). Removal "
    "rows report the **covered** metrics (every URL the entry matches today), so one row's "
    "numbers all describe the same population.",
]


# --------------------------------------------------------------------------------------
# Small formatting helpers
# --------------------------------------------------------------------------------------
def _fmt_score(value: Optional[float]) -> str:
    """A score for the CSV: a half-up rounded integer, empty when unknown."""
    return "" if value is None else str(round_half_up(value))


def _fmt_share(value: Optional[float]) -> str:
    """A share for the CSV: four decimals, empty when there is no data."""
    return "" if value is None else f"{value:.4f}"


def _pct(value: Optional[float]) -> str:
    """A share as a readable percentage. None -> 'N/A', never '0%'."""
    return "N/A" if value is None else f"{value * 100:.0f}%"


# --------------------------------------------------------------------------------------
# The recommendation rows
# --------------------------------------------------------------------------------------
def build_rows(analyses: List[Dict]) -> List[Dict]:
    """
    The recommendation rows: what a buyer should change in the target list.

    Only two actions appear: "remove" and "add". The internal decisions KEEP and
    REVIEW never produce a row - they stay in the audit file and the review queue.

    A removal row reports the COVERED figures (every URL the entry matches
    today), so its score, url_count and sampled_count all describe the same
    population. The decision itself was made on the ATTRIBUTED figures.

    A narrowing "add" row reports the child's match-log evidence, because the
    child only re-covers URLs that already match its parent.
    """
    rows: List[Dict] = []
    for analysis in analyses:
        decision = analysis["decision"]
        if decision["decision"] == "REMOVE":
            rows.append(_remove_row(analysis, decision))
        elif decision["decision"] == "NARROW":
            rows.append(_narrow_remove_row(analysis, decision))
            for child in analysis["children"]:
                if child["supported"]:
                    rows.append(_add_row(child))
    rows.sort(key=lambda row: (row["target"], row["action"]))
    return rows


def _remove_row(analysis: Dict, decision: Dict) -> Dict:
    """One removal row for a target we advise to take out of the list."""
    covered = analysis["covered"]
    return {
        "target": analysis["target"],
        "action": "remove",
        "level": analysis["level"],
        "score": _fmt_score(covered["weighted_score"]),
        "url_count": covered["url_count"],
        "sampled_count": covered["sampled_count"],
        "reason": _remove_reason(analysis, covered),
    }


def _remove_reason(analysis: Dict, covered: Dict) -> str:
    """The readable reason line of a removal row."""
    metrics = analysis["metrics"]
    owned = covered["urls_owned_elsewhere"]
    parts = [
        f"{_pct(metrics['irrelevant_traffic_share'])} of the traffic under this entry scored "
        f"in the irrelevant band and only {_pct(metrics['relevant_traffic_share'])} was relevant",
        f"{covered['url_count']} URL(s) and {covered['sampled_count']} sampled request(s) match "
        f"this entry today (traffic-weighted score {_fmt_score(covered['weighted_score'])})",
    ]
    if owned:
        parts.append(f"{owned} of those URLs keep matching through a more specific entry "
                     f"({covered['urls_owned_elsewhere_sampled_count']} sampled request(s)), so "
                     f"only {covered['url_count'] - owned} URL(s) lose this match")
    else:
        parts.append("all of those URLs lose this match")
    parts.append("human approval is required before this removal is applied")
    return "; ".join(parts) + "."


def _narrow_remove_row(analysis: Dict, decision: Dict) -> Dict:
    """One removal row for the parent of a narrowing."""
    covered = analysis["covered"]
    children = ", ".join(decision["supported_children"])
    dropped = decision["dropped_irrelevant_traffic_share"]
    dropped_phrase = (f"drop {_pct(dropped)} of the irrelevant traffic (measured only)"
                      if dropped is not None else "there is no measured irrelevant traffic to drop")
    row = _remove_row(analysis, decision)
    row["reason"] = (
        f"narrow it to {children}: the supported children keep "
        f"{_pct(decision['kept_relevant_traffic_share'])} of the relevant traffic and "
        f"{dropped_phrase}; {covered['url_count']} URL(s) and {covered['sampled_count']} "
        f"sampled request(s) match this entry today (traffic-weighted score "
        f"{_fmt_score(covered['weighted_score'])}); human approval is required before "
        f"this removal is applied.")
    return row


def _add_row(child: Dict) -> Dict:
    """One add row for a supported child section."""
    metrics = child["metrics"]
    return {
        "target": child["target"],
        "action": "add",
        "level": "section",
        "score": _fmt_score(metrics["weighted_score"]),
        "url_count": metrics["url_count"],
        "sampled_count": metrics["sampled_count"],
        "reason": (
            f"supported child section: {_pct(metrics['relevant_traffic_share'])} of the traffic "
            f"under it is relevant ({metrics['url_count']} URL(s), "
            f"{metrics['sampled_count']} sampled request(s), traffic-weighted score "
            f"{_fmt_score(metrics['weighted_score'])}); evidence from match log, because these "
            f"URLs already match the parent entry"),
    }


# --------------------------------------------------------------------------------------
# The audit rows and the review rows
# --------------------------------------------------------------------------------------
def build_audit_rows(analyses: List[Dict]) -> List[Dict]:
    """One row per existing target: every metric, both populations and the decision."""
    rows = []
    for analysis in analyses:
        metrics = analysis["metrics"]
        covered = analysis["covered"]
        decision = analysis["decision"]
        children = analysis["children"]
        supported = [child["target"] for child in children if child["supported"]]
        rows.append({
            "target": analysis["target"],
            "level": analysis["level"],
            "decision": decision["decision"],
            "url_count": metrics["url_count"],
            "distinct_url_count": metrics["distinct_url_count"],
            "sampled_count": metrics["sampled_count"],
            "weighted_score": _fmt_score(metrics["weighted_score"]),
            "relevant_count": metrics["relevant_count"],
            "review_count": metrics["review_count"],
            "irrelevant_count": metrics["irrelevant_count"],
            "uncertain_url_count": metrics["uncertain_url_count"],
            "conflict_url_count": metrics["conflict_url_count"],
            "relevant_sampled_count": metrics["relevant_sampled_count"],
            "review_sampled_count": metrics["review_sampled_count"],
            "irrelevant_sampled_count": metrics["irrelevant_sampled_count"],
            "uncertain_sampled_count": metrics["uncertain_sampled_count"],
            "conflict_sampled_count": metrics["conflict_sampled_count"],
            "relevant_url_share": _fmt_share(metrics["relevant_url_share"]),
            "review_url_share": _fmt_share(metrics["review_url_share"]),
            "irrelevant_url_share": _fmt_share(metrics["irrelevant_url_share"]),
            "uncertain_url_share": _fmt_share(metrics["uncertain_url_share"]),
            "conflict_url_share": _fmt_share(metrics["conflict_url_share"]),
            "relevant_traffic_share": _fmt_share(metrics["relevant_traffic_share"]),
            "review_traffic_share": _fmt_share(metrics["review_traffic_share"]),
            "irrelevant_traffic_share": _fmt_share(metrics["irrelevant_traffic_share"]),
            "uncertain_traffic_share": _fmt_share(metrics["uncertain_traffic_share"]),
            "conflict_traffic_share": _fmt_share(metrics["conflict_traffic_share"]),
            "url_count_covered": covered["url_count"],
            "sampled_count_covered": covered["sampled_count"],
            "weighted_score_covered": _fmt_score(covered["weighted_score"]),
            "urls_owned_elsewhere": covered["urls_owned_elsewhere"],
            "urls_owned_elsewhere_sampled_count": covered["urls_owned_elsewhere_sampled_count"],
            "children_found": len(children),
            "children_supported": len(supported),
            "supported_children": "; ".join(supported),
            "retained": _fmt_share(decision["retained"]),
            "retained_non_irrelevant_traffic_share": _fmt_share(
                decision["retained_non_irrelevant_traffic_share"]),
            "unresolved_outside_children_traffic_share": _fmt_share(
                decision["unresolved_outside_children_traffic_share"]),
            "kept_non_irrelevant_traffic": decision["kept_non_irrelevant_traffic"],
            "parent_non_irrelevant_traffic": decision["parent_non_irrelevant_traffic"],
            "unresolved_outside_children_traffic": decision[
                "unresolved_outside_children_traffic"],
            "decision_explanation": decision["decision_reason"],
            "reason_for_review": decision["reason_for_review"],
        })
    return rows


def build_review_rows(analyses: List[Dict], task2_config: Dict) -> List[Dict]:
    """One row per target that needs a human look."""
    limit = int(task2_config.get("review_max_candidate_pages", 3))
    rows = []
    for analysis in analyses:
        decision = analysis["decision"]
        if decision["decision"] != "REVIEW":
            continue
        metrics = analysis["metrics"]
        pages = decision["candidate_pages"][:limit]
        rows.append({
            "target": analysis["target"],
            "level": analysis["level"],
            "url_count": metrics["url_count"],
            "distinct_url_count": metrics["distinct_url_count"],
            "sampled_count": metrics["sampled_count"],
            "weighted_score": _fmt_score(metrics["weighted_score"]),
            "relevant_traffic_share": _fmt_share(metrics["relevant_traffic_share"]),
            "irrelevant_traffic_share": _fmt_share(metrics["irrelevant_traffic_share"]),
            "uncertain_traffic_share": _fmt_share(metrics["uncertain_traffic_share"]),
            "conflict_url_count": metrics["conflict_url_count"],
            "conflict_traffic_share": _fmt_share(metrics["conflict_traffic_share"]),
            "retained": _fmt_share(decision["retained"]),
            "retained_non_irrelevant_traffic_share": _fmt_share(
                decision["retained_non_irrelevant_traffic_share"]),
            "unresolved_outside_children_traffic_share": _fmt_share(
                decision["unresolved_outside_children_traffic_share"]),
            "reason_for_review": decision["reason_for_review"],
            "missing_evidence": decision["missing_evidence"],
            "what_to_check": decision["what_to_check"],
            "candidate_pages": "; ".join(page["url"] for page in pages),
        })
    return rows


# --------------------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------------------
def write_csv(path: str, header: List[str], rows: List[Dict]) -> None:
    """Write a CSV with an exact header."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=header)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_task2_outputs(analyses: List[Dict], inputs: Dict, output_dir: str,
                        elapsed_seconds: Optional[float] = None) -> Dict:
    """
    Write the four Task 2 files and check their schemas.

    If the recommendations file does not pass validation it is removed, so a
    broken run never leaves behind a file that looks like a good answer.
    """
    task2_config = inputs["task2_config"]
    recommendation_rows = build_rows(analyses)
    audit_rows = build_audit_rows(analyses)
    review_rows = build_review_rows(analyses, task2_config)

    recommendations_path = os.path.join(output_dir, "task2_recommendations.csv")
    audit_path = os.path.join(output_dir, "task2_target_audit.csv")
    review_path = os.path.join(output_dir, "task2_review_queue.csv")
    report_path = os.path.join(output_dir, "task2_report.md")

    write_csv(audit_path, AUDIT_COLUMNS, audit_rows)
    write_csv(review_path, REVIEW_COLUMNS, review_rows)
    write_csv(recommendations_path, RECOMMENDATION_COLUMNS, recommendation_rows)

    # The three CSVs are checked first: the report is written after the check,
    # so that it can state the result.
    validation = validate_task2_outputs(output_dir, inputs["target_list"], check_report=False)
    if not validation["valid"] and os.path.exists(recommendations_path):
        os.remove(recommendations_path)

    counts = {}
    for analysis in analyses:
        kind = analysis["decision"]["decision"]
        counts[kind] = counts.get(kind, 0) + 1

    write_task2_report(analyses, inputs, counts, recommendation_rows, review_rows,
                       validation, report_path)

    return {
        "validation": validation,
        "decision_counts": counts,
        "targets_evaluated": len(analyses),
        "recommendation_count": len(recommendation_rows),
        "review_count": len(review_rows),
        "audit_rows": len(audit_rows),
        "files": [audit_path, recommendations_path, review_path, report_path],
        "elapsed_seconds": elapsed_seconds,
    }


# --------------------------------------------------------------------------------------
# Schema validation
# --------------------------------------------------------------------------------------
def _read_csv(path: str):
    """Read a CSV file: the rows and the header, in that order."""
    with open(path, newline="", encoding="utf-8") as f:
        header = next(csv.reader(f), [])
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return rows, header


def validate_task2_outputs(output_dir: str, targets: List[str],
                           check_report: bool = True) -> Dict:
    """
    Check the written files against their schemas.

    The recommendations file must have the exact header, only add/remove rows,
    a valid level, integer numbers and no duplicate rows. Every target we advise
    to remove must exist in the target list, and every target we advise to add
    must not be in it yet.

    `check_report` is False while the report is still being written: the report
    states the result of this check, so it is written after it.
    """
    errors: List[str] = []
    recommendations_path = os.path.join(output_dir, "task2_recommendations.csv")
    audit_path = os.path.join(output_dir, "task2_target_audit.csv")
    review_path = os.path.join(output_dir, "task2_review_queue.csv")
    report_path = os.path.join(output_dir, "task2_report.md")

    for path, name in ((audit_path, "task2_target_audit.csv"),
                       (recommendations_path, "task2_recommendations.csv"),
                       (review_path, "task2_review_queue.csv")):
        if not os.path.exists(path):
            errors.append(f"{name}: file not found")
    if check_report and not os.path.exists(report_path):
        errors.append("task2_report.md: file not found")
    if errors:
        return {"valid": False, "errors": errors, "warnings": []}

    rows, header = _read_csv(recommendations_path)
    if header != RECOMMENDATION_COLUMNS:
        errors.append(f"task2_recommendations.csv: wrong header {header}")
        return {"valid": False, "errors": errors, "warnings": []}
    seen = set()
    for row in rows:
        key = (row["target"], row["action"])
        if key in seen:
            errors.append(f"task2_recommendations.csv: duplicate row {key}")
        seen.add(key)
        if row["action"] not in VALID_ACTIONS:
            errors.append(f"task2_recommendations.csv: invalid action {row['action']!r}")
        if row["level"] not in VALID_LEVELS:
            errors.append(f"task2_recommendations.csv: invalid level {row['level']!r}")
        for column in ("score", "url_count", "sampled_count"):
            try:
                int(row[column])
            except (TypeError, ValueError):
                errors.append(f"task2_recommendations.csv: {column} is not an integer "
                              f"for {row['target']!r}: {row[column]!r}")
        if not row["reason"].strip():
            errors.append(f"task2_recommendations.csv: empty reason for {row['target']!r}")
        if row["action"] == "remove" and row["target"] not in targets:
            errors.append(f"task2_recommendations.csv: remove row for an unknown target "
                          f"{row['target']!r}")
        if (row["action"] == "remove"
                and "human approval" not in row["reason"].lower()):
            errors.append(f"task2_recommendations.csv: remove row for {row['target']!r} "
                          f"does not state that human approval is required")
        if row["action"] == "add" and row["target"] in targets:
            errors.append(f"task2_recommendations.csv: add row for a target that already "
                          f"exists {row['target']!r}")

    audit_rows, audit_header = _read_csv(audit_path)
    if audit_header != AUDIT_COLUMNS:
        errors.append(f"task2_target_audit.csv: wrong header {audit_header}")
        return {"valid": False, "errors": errors, "warnings": []}
    audited = [row["target"] for row in audit_rows]
    if len(audited) != len(set(audited)):
        errors.append("task2_target_audit.csv: duplicate target rows")
    for target in targets:
        if target not in audited:
            errors.append(f"task2_target_audit.csv: missing target {target!r}")
    for row in audit_rows:
        if row["decision"] not in VALID_DECISIONS:
            errors.append(f"task2_target_audit.csv: invalid decision {row['decision']!r}")
        if row["level"] not in VALID_LEVELS:
            errors.append(f"task2_target_audit.csv: invalid level {row['level']!r}")

    # A narrowing is one atomic change: remove the parent and add every
    # supported child. A parent removal without its replacement rows is never
    # a valid Task 2 output.
    expected_removes = {
        row["target"] for row in audit_rows
        if row["decision"] in ("REMOVE", "NARROW")
    }
    expected_adds = {
        child.strip()
        for row in audit_rows if row["decision"] == "NARROW"
        for child in (row.get("supported_children") or "").split(";")
        if child.strip()
    }
    actual_removes = {row["target"] for row in rows if row["action"] == "remove"}
    actual_adds = {row["target"] for row in rows if row["action"] == "add"}
    if actual_removes != expected_removes:
        errors.append(
            "task2_recommendations.csv: remove rows do not match REMOVE/NARROW audit "
            f"decisions ({sorted(actual_removes)} vs {sorted(expected_removes)})")
    if actual_adds != expected_adds:
        errors.append(
            "task2_recommendations.csv: add rows do not match every supported child "
            f"of NARROW decisions ({sorted(actual_adds)} vs {sorted(expected_adds)})")
    for row in audit_rows:
        if row["decision"] == "NARROW" and not (
                row.get("supported_children") or "").strip():
            errors.append(
                f"task2_target_audit.csv: NARROW target {row['target']!r} has no "
                "supported child")

    review_rows, review_header = _read_csv(review_path)
    if review_header != REVIEW_COLUMNS:
        errors.append(f"task2_review_queue.csv: wrong header {review_header}")
        return {"valid": False, "errors": errors, "warnings": []}
    for row in review_rows:
        if not row["reason_for_review"].strip():
            errors.append(f"task2_review_queue.csv: empty reason for {row['target']!r}")

    if check_report:
        with open(report_path, encoding="utf-8") as f:
            if not f.read().strip():
                errors.append("task2_report.md: file is empty")

    return {"valid": not errors, "errors": errors, "warnings": []}


# --------------------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------------------
def write_task2_report(analyses: List[Dict], inputs: Dict, counts: Dict,
                       recommendation_rows: List[Dict], review_rows: List[Dict],
                       validation: Dict, path: str) -> None:
    """
    Write task2_report.md: what the run found, and what it cannot tell us.

    Only numbers from this run appear here. The limitations section says plainly
    what the numbers do not prove.
    """
    stats = inputs["validation"]["stats"]
    task2_config = inputs["task2_config"]
    removals = [a for a in analyses if a["decision"]["decision"] == "REMOVE"]
    narrowings = [a for a in analyses if a["decision"]["decision"] == "NARROW"]
    keeps = [a for a in analyses if a["decision"]["decision"] == "KEEP"]
    single_url_removals = [a for a in removals
                           if a["metrics"]["distinct_url_count"] < 2]
    uncertain_targets = [a for a in analyses if a["metrics"]["uncertain_url_count"]]
    candidate_targets = [a for a in analyses if a["decision"]["candidate_pages"]]
    crawl_status_counts = _crawl_status_counts(inputs)

    lines = []
    add = lines.append

    def table(headers, rows):
        """One markdown table."""
        add("| " + " | ".join(headers) + " |")
        add("|" + "|".join(["---"] * len(headers)) + "|")
        for row in rows:
            add("| " + " | ".join(str(cell) for cell in row) + " |")
        add("")

    add("# Task 2 - Match Audit report")
    add("")
    add("Generated from the files Task 1 wrote. Every number below comes from this run.")
    add("")

    add("## What was read")
    add("")
    read_rows = [("target-list entries", stats["targets"]),
                 ("match-log URLs", stats["match_urls"]),
                 ("sampled requests in the match log", stats["total_sampled_count"]),
                 ("scored rows used", stats["scored_rows"]),
                 ("audit records used", stats["audit_records_used"]),
                 ("audit records ignored (not match-log URLs)", stats["audit_records_ignored"]),
                 ("audit trail found", "yes" if stats["audit_present"] else "no")]
    for name, value in read_rows:
        add(f"- {name}: {value}")
    add("")

    add("## Decisions")
    add("")
    table(["decision", "targets"],
          [(decision, counts.get(decision, 0))
           for decision in ("KEEP", "NARROW", "REMOVE", "REVIEW")])
    add(f"Target-list entries that are mostly relevant and are kept whole: {len(keeps)}.")
    add("")

    add("## Removal candidates")
    add("")
    add("Every REMOVE row is a candidate for human review. The pipeline never edits the "
        "target list, and no removal is applied without explicit human approval.")
    add("")
    if removals:
        table(["target", "level", "covered URLs", "covered requests", "owned elsewhere",
               "attributed URLs", "attributed distinct URLs", "attributed requests", "score"],
              [(a["target"], a["level"], a["covered"]["url_count"],
                a["covered"]["sampled_count"], a["covered"]["urls_owned_elsewhere"],
                a["metrics"]["url_count"], a["metrics"]["distinct_url_count"],
                a["metrics"]["sampled_count"],
                _fmt_score(a["covered"]["weighted_score"]))
               for a in sorted(removals, key=lambda a: -a["covered"]["sampled_count"])])
        add("`covered` = every URL the entry matches today. `owned elsewhere` = covered URLs "
            "that a more specific entry owns, so they keep matching after a removal. "
            "`attributed` = the URLs that actually lose this match - that is the business "
            "impact of a removal.")
    else:
        add("No target met the removal rule.")
    add("")

    add("### Single-URL evidence")
    add("")
    if single_url_removals:
        add(f"{len(single_url_removals)} removal recommendation(s) have only one covered URL; "
            "this must not happen because removal also requires at least two distinct "
            "measured URLs:")
        for analysis in sorted(single_url_removals,
                               key=lambda a: -a["covered"]["sampled_count"]):
            covered = analysis["covered"]
            add(f"- {analysis['target']}: {covered['url_count']} URL, "
                f"{covered['sampled_count']} sampled request(s), score "
                f"{_fmt_score(covered['weighted_score'])}")
    else:
        add("No removal recommendation rests on one observed URL. The rule requires at "
            "least two distinct measured URLs, in production and in sample/test mode.")
    add("")

    add("## Narrowing")
    add("")
    if narrowings:
        for analysis in narrowings:
            decision = analysis["decision"]
            add(f"- **{analysis['target']}** -> {', '.join(decision['supported_children'])}: "
                f"{decision['decision_reason']}")
    else:
        supported_children = sum(len([child for child in a["children"] if child["supported"]])
                                 for a in analyses)
        child_cfg = task2_config["child_section"]
        add(f"No target produced a narrowing recommendation: {supported_children} supported "
            f"child section(s) were found in the whole target list. A child needs at least "
            f"{child_cfg['min_urls']} URLs, {child_cfg['min_sampled_count']} sampled requests "
            f"and {_pct(child_cfg['min_relevant_traffic_share'])} relevant traffic.")
    add("")

    add("## Review queue")
    add("")
    add(f"Targets a human has to look at: {len(review_rows)}.")
    reasons = {}
    for analysis in analyses:
        if analysis["decision"]["decision"] != "REVIEW":
            continue
        reason = analysis["decision"]["reason_for_review"]
        if "Not enough evidence" in reason:
            kind = "not enough evidence"
        elif "supported relevant subsection" in reason:
            kind = "supported children keep too little relevant traffic"
        else:
            kind = "mixed evidence"
        reasons[kind] = reasons.get(kind, 0) + 1
    for kind, count in sorted(reasons.items()):
        add(f"- {kind}: {count}")
    add(f"- targets with candidate pages listed: {len(candidate_targets)}")
    add("")
    add("The full queue is in `task2_review_queue.csv`, with `reason_for_review`, "
        "`missing_evidence`, `what_to_check` and the candidate pages.")
    add("")

    add("## Crawl limitations")
    add("")
    table(["crawl status", "URLs"], sorted(crawl_status_counts.items()))
    add(f"Targets with at least one URL we could not measure: {len(uncertain_targets)}.")
    add("")
    add("A failed or skipped crawl leaves only the URL-only score. Those pages are never "
        "proof of irrelevance: the removal rule refuses to fire while too much of the "
        "traffic is unmeasurable.")
    if not stats["audit_present"]:
        add("")
        add("`audit.jsonl` was not found, so a URL counts as uncertain only when Task 1 "
            "could not score it from the page (`scored_from == crawl_failed`). Budget-skipped "
            "URLs cannot be spotted that way, so the uncertain share in this run is "
            "understated.")
    add("")

    add("## Thresholds used")
    add("")
    add("All thresholds come from `config/campaign.yaml` under `task2:`. They are "
        "**unvalidated placeholders**, not fitted to labels. Production defaults require "
        "repeated evidence (5 URLs, 5 distinct URLs, and 100 sampled requests); the "
        "supplied sample is smaller, so it cannot exercise production removal decisions. "
        "No labelled data exists, so no accuracy is claimed.")
    add("")
    threshold_rows = [(name, task2_config[name]) for name in
                      ("relevant_score_min", "review_score_min", "min_urls",
                       "min_distinct_urls", "min_sampled_count")
                      if name in task2_config]
    for section in ("remove", "keep", "child_section"):
        threshold_rows += [(f"{section}.{name}", value)
                           for name, value in sorted(task2_config[section].items())]
    table(["threshold", "value"], threshold_rows)

    add("## Assumptions and limitations")
    add("")
    for assumption in ASSUMPTIONS:
        add(f"- {assumption}")
    add("")

    add("## Validation")
    add("")
    add(f"Task 2 output validation: **{'PASS' if validation['valid'] else 'FAIL'}**")
    for error in validation["errors"][:10]:
        add(f"- ERROR: {error}")
    add("")

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def _crawl_status_counts(inputs: Dict) -> Dict:
    """How many match-log URLs had each crawl status."""
    counts: Dict[str, int] = {}
    for audit in inputs["audits"].values():
        status = audit.get("crawl_status") or "unknown"
        counts[status] = counts.get(status, 0) + 1
    return counts
