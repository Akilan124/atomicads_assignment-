"""
Task 3 - Mine the misses. The output files.

    task3_candidate_audit.csv   one row per miss-log URL: the evidence and the decision
    task3_recommendations.csv    the entries to add (the same schema as Task 2's)
    task3_review_queue.csv       the URLs a human has to look at
    task3_report.md              what the run found, and what it cannot tell us

Every number in these files comes from the run. Nothing is estimated.
"""
from __future__ import annotations

import csv
import os
from typing import Dict, List, Optional

from task2_rules import round_half_up
from task3_rules import (STATUS_ADD, STATUS_REJECT, STATUS_REVIEW, host_of,
                        merge_normalized_records, pct, section_of)

# --------------------------------------------------------------------------------------
# The output contracts
# --------------------------------------------------------------------------------------
RECOMMENDATION_COLUMNS = ["target", "action", "level", "score", "url_count",
                           "sampled_count", "reason"]
VALID_LEVELS = ("site", "section", "page")
VALID_STATUSES = ("ADD", "REVIEW", "REJECT", "COVERED")

CANDIDATE_COLUMNS = [
    "url", "score", "scored_from", "band", "sampled_count", "host", "section",
    "uncertain", "review_required", "crawl_status", "is_opaque",
    "site_url_count", "site_relevant_urls", "site_relevant_traffic_share",
    "site_certain_relevant_distinct_urls", "site_certain_relevant_sampled_count",
    "site_certain_relevant_traffic_share", "site_uncertain_traffic_share",
    "section_url_count", "section_relevant_urls", "section_relevant_traffic_share",
    "section_certain_relevant_distinct_urls", "section_certain_relevant_sampled_count",
    "section_certain_relevant_traffic_share", "section_uncertain_traffic_share",
    "status", "recommended_target", "recommended_level", "captured_by", "reason",
]

REVIEW_COLUMNS = [
    "url", "score", "sampled_count", "band", "host", "section", "crawl_status", "is_opaque",
    "review_required", "reason_for_review", "missing_evidence", "what_to_check",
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


# --------------------------------------------------------------------------------------
# The rows
# --------------------------------------------------------------------------------------
def build_recommendation_rows(candidates: List[Dict]) -> List[Dict]:
    """
    The rows of `task3_recommendations.csv`: the entries to add.

    `url_count` and `sampled_count` are the miss-log evidence of the entry: how
    many miss-log URLs it would match, and their traffic. That is exactly what
    the assignment asks for on an add row.
    """
    rows = []
    for candidate in candidates:
        metrics = candidate["metrics"]
        rows.append({
            "target": candidate["target"],
            "action": "add",
            "level": candidate["level"],
            "score": _fmt_score(candidate.get("score", metrics["weighted_score"])),
            "url_count": metrics["url_count"],
            "sampled_count": metrics["sampled_count"],
            "reason": candidate["reason"],
        })
    return rows


def build_candidate_rows(records: List[Dict], candidates: List[Dict], review: List[Dict],
                         context: Dict[str, Dict], covered: Dict[str, str],
                         matcher) -> List[Dict]:
    """One row per miss-log URL: the evidence behind it and what was decided."""
    supporting = {}
    captured = {}
    for candidate in candidates:
        for url in candidate.get("supporting_variants", candidate["supporting_urls"]):
            supporting[url] = candidate
        if candidate["level"] != "page":
            for url in candidate["urls"]:
                if url not in supporting:
                    captured[url] = candidate["target"]

    review_by_url = {row["url"]: row for row in review}
    logical_by_normalized = {
        record["normalized_url"]: record
        for record in merge_normalized_records(records, matcher)
    }

    rows = []
    for record in records:
        url = record["url"]
        logical = logical_by_normalized[matcher.normalize(url)]
        site = context[url]["site"]
        section = context[url]["section"]
        candidate = supporting.get(url)

        if candidate is not None:
            status = STATUS_ADD
            recommended_target = candidate["target"]
            recommended_level = candidate["level"]
            reason = candidate["reason"]
        elif url in review_by_url:
            status = STATUS_REVIEW
            recommended_target = ""
            recommended_level = ""
            reason = review_by_url[url]["reason_for_review"]
        elif url in covered:
            status = "COVERED"
            recommended_target = covered[url]
            recommended_level = ""
            reason = (f"already matched by the existing target '{covered[url]}' - adding "
                      f"something here would change nothing")
        else:
            status = STATUS_REJECT
            recommended_target = ""
            recommended_level = ""
            reason = (f"score {record['score']} is below the review band and the evidence is "
                      f"good enough to trust it")

        rows.append({
            "url": url,
            "score": record["score"],
            "scored_from": record["scored_from"],
            "band": record["band"],
            "sampled_count": record["sampled_count"],
            "host": host_of(url, matcher),
            "section": section_of(url, matcher),
            "uncertain": logical.get("uncertain", record["uncertain"]),
            "review_required": logical.get("review_required",
                                            record.get("review_required", False)),
            "crawl_status": record["crawl_status"] or "",
            "is_opaque": record["is_opaque"],
            "site_url_count": site["url_count"],
            "site_relevant_urls": site["relevant_count"],
            "site_relevant_traffic_share": _fmt_share(site["relevant_traffic_share"]),
            "site_certain_relevant_distinct_urls": site["certain_relevant_distinct_count"],
            "site_certain_relevant_sampled_count": site["certain_relevant_sampled_count"],
            "site_certain_relevant_traffic_share": _fmt_share(
                site["certain_relevant_traffic_share"]),
            "site_uncertain_traffic_share": _fmt_share(site["uncertain_traffic_share"]),
            "section_url_count": section["url_count"],
            "section_relevant_urls": section["relevant_count"],
            "section_relevant_traffic_share": _fmt_share(section["relevant_traffic_share"]),
            "section_certain_relevant_distinct_urls": section[
                "certain_relevant_distinct_count"],
            "section_certain_relevant_sampled_count": section[
                "certain_relevant_sampled_count"],
            "section_certain_relevant_traffic_share": _fmt_share(
                section["certain_relevant_traffic_share"]),
            "section_uncertain_traffic_share": _fmt_share(section["uncertain_traffic_share"]),
            "status": status,
            "recommended_target": recommended_target,
            "recommended_level": recommended_level,
            "captured_by": captured.get(url, ""),
            "reason": reason,
        })
    return rows


def build_review_rows(review: List[Dict]) -> List[Dict]:
    """The rows of `task3_review_queue.csv`."""
    return [dict(row) for row in review]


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


def write_task3_outputs(records: List[Dict], candidates: List[Dict], review: List[Dict],
                        inputs: Dict, output_dir: str, context: Dict[str, Dict],
                        covered: Dict[str, str], matcher,
                        elapsed_seconds: Optional[float] = None) -> Dict:
    """
    Write the four Task 3 files and check their schemas.

    If the recommendations file does not pass validation it is removed, so a
    broken run never leaves behind a file that looks like a good answer.
    """
    task3_config = inputs["task3_config"]
    recommendation_rows = build_recommendation_rows(candidates)
    candidate_rows = build_candidate_rows(records, candidates, review, context, covered, matcher)
    review_rows = build_review_rows(review)

    audit_path = os.path.join(output_dir, "task3_candidate_audit.csv")
    recommendations_path = os.path.join(output_dir, "task3_recommendations.csv")
    review_path = os.path.join(output_dir, "task3_review_queue.csv")
    report_path = os.path.join(output_dir, "task3_report.md")

    write_csv(audit_path, CANDIDATE_COLUMNS, candidate_rows)
    write_csv(review_path, REVIEW_COLUMNS, review_rows)
    write_csv(recommendations_path, RECOMMENDATION_COLUMNS, recommendation_rows)

    # The three CSVs are checked first: the report is written after the check,
    # so that it can state the result.
    validation = validate_task3_outputs(output_dir, inputs["target_list"], inputs["miss_urls"],
                                        matcher, check_report=False)
    if not validation["valid"] and os.path.exists(recommendations_path):
        os.remove(recommendations_path)

    counts = {"ADD": 0, "REVIEW": 0, "REJECT": 0, "COVERED": 0}
    for row in candidate_rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1

    write_task3_report(records, candidates, review, candidate_rows, counts, inputs,
                       validation, report_path)

    return {
        "validation": validation,
        "candidate_count": len(candidate_rows),
        "recommendation_count": len(recommendation_rows),
        "review_count": len(review_rows),
        "status_counts": counts,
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


def _recommendation_group_key(url: str, level: str, matcher) -> str:
    """The logical page/site/section key used to recompute recommendation metrics."""
    normalized = matcher.normalize(url)
    host, separator, path = normalized.partition("/")
    if level == "site" or not separator or not path:
        return host
    return f"{host}/{path.split('/')[0]}"


def _audit_boolean(value) -> Optional[bool]:
    """Parse an audit boolean. Empty means false; unknown text is invalid."""
    if isinstance(value, bool):
        return value
    normalized = str(value or "").strip().lower()
    if normalized == "":
        return False
    if normalized in ("true", "1", "yes"):
        return True
    if normalized in ("false", "0", "no"):
        return False
    return None


def validate_alias_status_consistency(audit_rows: List[Dict], matcher) -> List[str]:
    """Require one decision and one merged evidence state per normalized URL.

    Different spellings of one page must not be able to show ADD in one audit
    row and REVIEW in another. Uncertainty and conflict flags are merged before
    decisions, so every alias must expose that same merged state too.
    """
    errors: List[str] = []
    groups: Dict[str, List[Dict]] = {}
    for row in audit_rows:
        url = (row.get("url") or "").strip()
        if not url:
            errors.append("task3_candidate_audit.csv: alias row has an empty URL")
            continue
        groups.setdefault(matcher.normalize(url), []).append(row)

    for normalized, rows in groups.items():
        statuses = {row.get("status") or "" for row in rows}
        if len(statuses) > 1:
            errors.append(
                "task3_candidate_audit.csv: normalized URL aliases have different "
                f"statuses ({', '.join(sorted(statuses))}): {normalized}")
        if statuses == {STATUS_ADD}:
            candidate_keys = {
                (matcher.normalize((row.get("recommended_target") or "").strip()),
                 (row.get("recommended_level") or "").strip())
                for row in rows
                if (row.get("recommended_target") or "").strip()
            }
            if len(candidate_keys) > 1:
                errors.append(
                    "task3_candidate_audit.csv: normalized URL aliases support different "
                    f"candidates: {normalized}")
        uncertain_values = []
        conflict_values = []
        for row in rows:
            uncertain = _audit_boolean(row.get("uncertain"))
            conflict = _audit_boolean(row.get("review_required"))
            if uncertain is None:
                errors.append(
                    f"task3_candidate_audit.csv: invalid uncertain value for {row.get('url')!r}")
            else:
                uncertain_values.append(uncertain)
            if conflict is None:
                errors.append(
                    "task3_candidate_audit.csv: invalid review_required value for "
                    f"{row.get('url')!r}")
            else:
                conflict_values.append(conflict)
        if uncertain_values and len(set(uncertain_values)) > 1:
            errors.append(
                "task3_candidate_audit.csv: normalized URL aliases have different "
                f"merged uncertainty states: {normalized}")
        if conflict_values and len(set(conflict_values)) > 1:
            errors.append(
                "task3_candidate_audit.csv: normalized URL aliases have different "
                f"merged conflict states: {normalized}")
    return errors


def expected_recommendation_metrics(row: Dict, audit_rows: List[Dict],
                                     matcher) -> Dict:
    """Recompute one recommendation's metrics from its audit evidence.

    Raw alias rows are folded into one logical page before metrics are
    calculated. Their traffic is summed exactly once and their scores are
    weighted by their own traffic. A page recommendation still counts as one
    distinct URL.
    """
    if row["level"] == "page":
        target = matcher.normalize(row["target"])
        aliases = [audit for audit in audit_rows
                   if matcher.normalize(audit["url"]) == target]
        if not aliases:
            return {"error": "no exact page audit evidence"}
        traffic = sum(int(audit["sampled_count"]) for audit in aliases)
        weighted = sum(int(audit["score"]) * int(audit["sampled_count"])
                       for audit in aliases)
        if traffic:
            score = round_half_up(weighted / traffic)
        else:
            score = round_half_up(sum(int(audit["score"]) for audit in aliases)
                                  / len(aliases))
        return {
            "score": score,
            "url_count": 1,
            "sampled_count": traffic,
        }

    group_key = _recommendation_group_key(row["target"], row["level"], matcher)
    pages = {}
    for audit in audit_rows:
        if _recommendation_group_key(audit["url"], row["level"], matcher) != group_key:
            continue
        normalized = matcher.normalize(audit["url"])
        pages.setdefault(normalized, []).append(audit)
    if not pages:
        return {"error": "no audit population"}

    logical_rows = []
    for normalized in sorted(pages):
        aliases = pages[normalized]
        traffic = sum(int(audit["sampled_count"]) for audit in aliases)
        weighted = sum(int(audit["score"]) * int(audit["sampled_count"])
                       for audit in aliases)
        score = (weighted / traffic if traffic else
                 sum(int(audit["score"]) for audit in aliases) / len(aliases))
        logical_rows.append({
            "score": score,
            "sampled_count": traffic,
        })

    traffic = sum(logical["sampled_count"] for logical in logical_rows)
    weighted = sum(logical["score"] * logical["sampled_count"]
                   for logical in logical_rows)
    return {
        "score": round_half_up(weighted / traffic) if traffic else 0,
        "url_count": len(logical_rows),
        "sampled_count": traffic,
    }


def validate_task3_outputs(output_dir: str, targets: List[str], miss_urls: Dict[str, int],
                           matcher, check_report: bool = True) -> Dict:
    """
    Check the written files against their schemas.

    The recommendations file must have the exact header, only add rows, a valid
    level, integer numbers and no duplicate targets. Every target we advise to
    add must be new: it may not be on the target list, and it may not be
    covered by an entry that is already there.
    """
    errors: List[str] = []
    audit_path = os.path.join(output_dir, "task3_candidate_audit.csv")
    recommendations_path = os.path.join(output_dir, "task3_recommendations.csv")
    review_path = os.path.join(output_dir, "task3_review_queue.csv")
    report_path = os.path.join(output_dir, "task3_report.md")

    for path, name in ((audit_path, "task3_candidate_audit.csv"),
                       (recommendations_path, "task3_recommendations.csv"),
                       (review_path, "task3_review_queue.csv")):
        if not os.path.exists(path):
            errors.append(f"{name}: file not found")
    if check_report and not os.path.exists(report_path):
        errors.append("task3_report.md: file not found")
    if errors:
        return {"valid": False, "errors": errors, "warnings": []}

    rows, header = _read_csv(recommendations_path)
    if header != RECOMMENDATION_COLUMNS:
        errors.append(f"task3_recommendations.csv: wrong header {header}")
        return {"valid": False, "errors": errors, "warnings": []}
    seen = set()
    for row in rows:
        target = row["target"]
        normalized = matcher.normalize(target)
        if normalized in seen:
            errors.append(f"task3_recommendations.csv: duplicate target {target!r}")
        seen.add(normalized)
        if row["action"] != "add":
            errors.append(f"task3_recommendations.csv: action must be 'add', "
                          f"got {row['action']!r}")
        if row["level"] not in VALID_LEVELS:
            errors.append(f"task3_recommendations.csv: invalid level {row['level']!r}")
        for column in ("score", "url_count", "sampled_count"):
            try:
                int(row[column])
            except (TypeError, ValueError):
                errors.append(f"task3_recommendations.csv: {column} is not an integer "
                              f"for {target!r}: {row[column]!r}")
        if not row["reason"].strip():
            errors.append(f"task3_recommendations.csv: empty reason for {target!r}")
        if target in targets:
            errors.append(f"task3_recommendations.csv: add row for a target that already "
                          f"exists {target!r}")
        elif matcher.all_matching_targets(target):
            errors.append(f"task3_recommendations.csv: add row for a target that an existing "
                          f"entry already covers {target!r}")

    audit_rows, audit_header = _read_csv(audit_path)
    if audit_header != CANDIDATE_COLUMNS:
        errors.append(f"task3_candidate_audit.csv: wrong header {audit_header}")
        return {"valid": False, "errors": errors, "warnings": []}
    audited = [row["url"] for row in audit_rows]
    if len(audited) != len(set(audited)):
        errors.append("task3_candidate_audit.csv: duplicate URL rows")
    if sorted(audited) != sorted(miss_urls):
        errors.append(f"task3_candidate_audit.csv: it must hold every miss-log URL exactly "
                      f"once ({len(audited)} rows vs {len(miss_urls)} URLs)")
    for row in audit_rows:
        if row["status"] not in VALID_STATUSES:
            errors.append(f"task3_candidate_audit.csv: invalid status {row['status']!r}")
    errors.extend(validate_alias_status_consistency(audit_rows, matcher))

    # Every recommendation must have ADD audit evidence, and every ADD audit
    # row must point to a published recommendation.
    recommendation_keys = {
        (matcher.normalize(row["target"]), row["level"]) for row in rows
    }
    for row in rows:
        key = (matcher.normalize(row["target"]), row["level"])
        evidence = [audit for audit in audit_rows
                    if audit["status"] == STATUS_ADD
                    and matcher.normalize(audit["recommended_target"]) == key[0]
                    and audit["recommended_level"] == key[1]]
        if not evidence:
            errors.append(
                f"task3_recommendations.csv: {row['target']!r} has no matching ADD "
                "audit evidence")
            continue
        try:
            expected = expected_recommendation_metrics(row, audit_rows, matcher)
        except (TypeError, ValueError):
            errors.append(
                f"task3_recommendations.csv: {row['target']!r} has unreadable audit metrics")
            continue
        if expected.get("error"):
            errors.append(
                f"task3_recommendations.csv: {row['target']!r} has "
                f"{expected['error']}")
            continue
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
                f"task3_recommendations.csv: {row['target']!r} metrics do not match "
                f"its audit evidence ({actual} vs {expected})")
    for audit in audit_rows:
        if audit["status"] != STATUS_ADD:
            continue
        key = (matcher.normalize(audit["recommended_target"]), audit["recommended_level"])
        if key not in recommendation_keys:
            errors.append(
                f"task3_candidate_audit.csv: ADD evidence for {audit['url']!r} has no "
                "matching recommendation row")

    review_rows, review_header = _read_csv(review_path)
    if review_header != REVIEW_COLUMNS:
        errors.append(f"task3_review_queue.csv: wrong header {review_header}")
        return {"valid": False, "errors": errors, "warnings": []}
    review_urls = {row["url"] for row in review_rows}
    expected = {row["url"] for row in audit_rows if row["status"] == STATUS_REVIEW}
    if review_urls != expected:
        errors.append(f"task3_review_queue.csv: it must hold exactly the REVIEW rows "
                      f"({len(review_urls)} rows vs {len(expected)} REVIEW URLs)")
    for row in review_rows:
        for column in ("reason_for_review", "missing_evidence", "what_to_check"):
            if not row[column].strip():
                errors.append(f"task3_review_queue.csv: empty {column} for {row['url']!r}")

    if check_report:
        with open(report_path, encoding="utf-8") as f:
            if not f.read().strip():
                errors.append("task3_report.md: file is empty")

    return {"valid": not errors, "errors": errors, "warnings": []}


# --------------------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------------------
def write_task3_report(records: List[Dict], candidates: List[Dict], review: List[Dict],
                       candidate_rows: List[Dict], counts: Dict, inputs: Dict,
                       validation: Dict, path: str) -> None:
    """
    Write task3_report.md: what the run found, and what it cannot tell us.

    Only numbers from this run appear here, and no run timing is written, so
    two runs on the same data produce the same report. The limitations section
    says plainly what the numbers do not prove.
    """
    stats = inputs["validation"]["stats"]
    task3_config = inputs["task3_config"]
    bands = {"relevant": 0, "review": 0, "irrelevant": 0}
    for record in records:
        bands[record["band"]] += 1
    uncertain = [record for record in records if record["uncertain"]]
    levels = {"site": 0, "section": 0, "page": 0}
    for candidate in candidates:
        levels[candidate["level"]] += 1

    lines = []
    add = lines.append

    def table(headers, rows):
        """One markdown table."""
        add("| " + " | ".join(headers) + " |")
        add("|" + "|".join(["---"] * len(headers)) + "|")
        for row in rows:
            add("| " + " | ".join(str(cell) for cell in row) + " |")
        add("")

    add("# Task 3 - Mine the misses report")
    add("")
    add("Generated from the files Task 1 wrote. Every number below comes from this run.")
    add("")

    add("## What was read")
    add("")
    read_rows = [("miss-log URLs", stats["miss_urls"]),
                 ("sampled requests in the miss log", stats["total_sampled_count"]),
                 ("scored rows used", stats["scored_rows"]),
                 ("audit records used", stats["audit_records_used"]),
                 ("audit records ignored (not miss-log URLs)", stats["audit_records_ignored"]),
                 ("audit trail found", "yes" if stats["audit_present"] else "no"),
                 ("relevant pages (score >= %s)" % task3_config["relevant_score_min"],
                  bands["relevant"]),
                 ("review-band pages (%s-%s)" % (task3_config["review_score_min"],
                                                 task3_config["relevant_score_min"] - 1),
                  bands["review"]),
                 ("pages below the review band", bands["irrelevant"]),
                 ("pages we could not measure", len(uncertain))]
    for name, value in read_rows:
        add(f"- {name}: {value}")
    add("")

    add("## Entries to add")
    add("")
    if candidates:
        add("Ranked by relevance first, then by traffic.")
        add("")
        table(["target", "level", "score", "miss-log URLs", "sampled requests", "reason"],
              [(candidate["target"], candidate["level"],
                _fmt_score(candidate["metrics"]["weighted_score"]),
                candidate["metrics"]["url_count"], candidate["metrics"]["sampled_count"],
                candidate["reason"])
               for candidate in candidates])
        add("`miss-log URLs` is how many miss-log URLs the entry would match, and "
            "`sampled requests` is their traffic - the evidence behind the row. The score is "
            "the traffic-weighted mean of the scores of those URLs.")
    else:
        add("No entry met the evidence rules: nothing is proposed for addition.")
    add("")

    add("## The level of each recommendation")
    add("")
    add(f"- site: {levels['site']}")
    add(f"- section: {levels['section']}")
    add(f"- page: {levels['page']}")
    add("")
    if levels["site"] == 0 and levels["section"] == 0:
        add("No site and no section was proposed. A site or section needs at least two "
            "certain relevant supporting pages and enough relevant traffic; uncertain or "
            "conflicting pages do not count as support. Where that evidence is missing, "
            "the safe recommendation is the page itself. A buyer who sees more certain "
            "traffic from the same domain in the next run can promote it later.")
    add("")

    add("## Review queue")
    add("")
    add(f"Pages a human has to look at: {len(review)}.")
    reasons = {}
    review_band = (f"{task3_config['review_score_min']}-"
                   f"{task3_config['relevant_score_min'] - 1}")
    for row in review:
        if "conflicting lexical and semantic" in row["reason_for_review"]:
            kind = "conflicting evidence"
        elif row["band"] == "review":
            kind = f"review band ({review_band})"
        else:
            kind = "no usable evidence"
        reasons[kind] = reasons.get(kind, 0) + 1
    for kind, count in sorted(reasons.items()):
        add(f"- {kind}: {count}")
    add("")
    add("The full queue is in `task3_review_queue.csv`, with `reason_for_review`, "
        "`missing_evidence` and `what_to_check` for every URL.")
    add("")

    add("## Every miss-log URL")
    add("")
    table(["status", "pages"],
          [(status, counts.get(status, 0)) for status in ("ADD", "REVIEW", "REJECT", "COVERED")])
    add("`ADD` = the URL is the evidence for an entry we propose to add. `REVIEW` = a human "
        "has to look at it. `REJECT` = scored, not relevant, and the evidence is good enough "
        "to say so. `COVERED` = an existing entry already matches it.")
    add("")

    add("## Thresholds used")
    add("")
    add("The score bands come from the `scoring:` block of `config/campaign.yaml` "
        "(the same bands Task 1 and Task 2 use). The rest comes from the `task3:` block. They "
        "are **unvalidated placeholders**, chosen as conservative evidence floors but not "
        "fitted to labels. No labelled data exists, so no accuracy is claimed.")
    add("")
    threshold_rows = [("scoring.relevant_min", task3_config["relevant_score_min"]),
                      ("scoring.review_min", task3_config["review_score_min"])]
    for section in ("site", "section"):
        for name, value in sorted(task3_config[section].items()):
            threshold_rows.append((f"{section}.{name}", value))
    table(["threshold", "value"], threshold_rows)

    add("## Assumptions and limitations")
    add("")
    for assumption in ASSUMPTIONS:
        add(f"- {assumption}")
    add("")

    add("## Validation")
    add("")
    add(f"Task 3 output validation: **{'PASS' if validation['valid'] else 'FAIL'}**")
    for error in validation["errors"][:10]:
        add(f"- ERROR: {error}")
    add("")

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


# The limitations the report always states (plan section 15 of Task 2).
ASSUMPTIONS = [
    "The logs hold only the **top** pages by volume, so every number here describes a "
    "biased sample of the inventory we are missing.",
    "A domain or a section is only added when at least two observed pages are certainly "
    "relevant and mostly relevant traffic; one relevant page is never enough to promote "
    "a whole domain.",
    "Task 1's final score is reused directly. A semantically relevant page is not rejected "
    "for lacking a separate lexicon term, while uncertain or conflicting pages stay in "
    "review and never support an addition.",
    "A page-level entry matches that page and almost nothing else, so it is precise but it "
    "does not catch the articles published there tomorrow.",
    "A crawl failure is uncertainty, never proof of irrelevance: those pages go to the "
    "review queue instead of being rejected.",
    "The traffic-weighted score of an entry describes the pages it would match, including "
    "the irrelevant ones - that is the relevance of the entry as a whole.",
    "A URL that looks relevant on a keyword but scores below the review band stays out "
    "of the recommendations; keyword shape is not ground truth.",
]
