"""
Task 2 - Match Audit. Part 1: load and validate Task 1's output, then build one
record per match-log URL.

WHAT TASK 2 IS
    Task 1 answers "is this page relevant?".
    Task 2 answers "which target-list entries bring mostly irrelevant pages, and
    can they be removed or narrowed?".

    Task 2 only aggregates what Task 1 already wrote. It never scores a URL
    again, never loads the embedding model, never crawls, and never re-matches a
    URL - it uses Task 1's `matched_target` column.

FILES READ
    data/target_list.csv        -> the existing target-list entries
    data/match_log.csv          -> url + sampled_count (traffic)
    outputs/scored_matches.csv  -> url, score, scored_from, reason, matched_target
    outputs/audit.jsonl         -> url, crawl_status, is_opaque   (optional)

    If audit.jsonl is missing, Task 2 still runs: a URL counts as uncertain when
    Task 1 could not score it from the page (scored_from == "crawl_failed").
    Budget-skipped URLs cannot be spotted that way, so the uncertain share is
    then understated - the report says so.

VALIDATION
    Every problem is collected in a list and reported. The caller must stop when
    `validation["valid"]` is False; nothing is ever silently dropped.

THE OTHER TWO TASK 2 FILES
    task2_rules.py   - the pure rule functions (band, uncertainty, later the
                       aggregation and the decisions)
    task2_outputs.py - writing and checking the four output files
"""
from __future__ import annotations

import csv
import json
import os
import time
from typing import Dict, List

from matcher import TargetMatcher
from task2_outputs import write_task2_outputs
from task2_rules import (VALID_CRAWL_STATUSES, VALID_SCORED_FROM, analyze_target,
                         band_of, uncertain_from_status)

# Columns each input file must have.
REQUIRED_COLUMNS = {
    "target_list.csv": ["target"],
    "match_log.csv": ["url", "sampled_count"],
    "scored_matches.csv": ["url", "score", "scored_from", "reason", "matched_target"],
}

# The config keys the engine needs. These are key names, not thresholds.
REQUIRED_TASK2_KEYS = ["relevant_score_min", "review_score_min", "min_urls",
                       "min_sampled_count", "remove", "keep", "child_section"]
REQUIRED_TASK2_SECTIONS = {
    "remove": ["min_irrelevant_traffic_share", "max_relevant_traffic_share",
               "max_uncertain_traffic_share"],
    "keep": ["min_relevant_traffic_share"],
    "child_section": ["min_urls", "min_sampled_count", "min_relevant_traffic_share",
                      "max_uncertain_traffic_share", "min_parent_relevant_traffic_retained"],
}


# --------------------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------------------
def get_task2_config(config: Dict) -> Dict:
    """
    Pull the `task2:` block out of the campaign config.

    The two score bands fall back to the `scoring:` block when the task2 block
    does not repeat them. Every other threshold must be present in the task2
    block: a missing threshold is a validation error, never a hidden default.
    """
    config = config or {}
    task2 = dict(config.get("task2") or {})
    scoring = config.get("scoring") or {}
    if "relevant_score_min" not in task2 and "relevant_min" in scoring:
        task2["relevant_score_min"] = scoring["relevant_min"]
    if "review_score_min" not in task2 and "review_min" in scoring:
        task2["review_score_min"] = scoring["review_min"]
    return task2


def validate_task2_config(task2: Dict) -> List[str]:
    """Check that every threshold Task 2 needs is configured."""
    errors: List[str] = []
    for key in REQUIRED_TASK2_KEYS:
        if key not in task2:
            errors.append(f"config: task2.{key} is missing")
    for section, keys in REQUIRED_TASK2_SECTIONS.items():
        if section not in task2:
            continue                      # already reported above
        block = task2[section] or {}
        for key in keys:
            if key not in block:
                errors.append(f"config: task2.{section}.{key} is missing")
    return errors


# --------------------------------------------------------------------------------------
# Small file helpers
# --------------------------------------------------------------------------------------
def _read_csv(path: str) -> List[Dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _header(path: str) -> List[str]:
    with open(path, newline="", encoding="utf-8") as f:
        return next(csv.reader(f), [])


def _check_columns(path: str, name: str, errors: List[str]) -> bool:
    """True when the file has every column it must have."""
    header = _header(path)
    missing = [column for column in REQUIRED_COLUMNS[name] if column not in header]
    for column in missing:
        errors.append(f"{name}: missing column '{column}'")
    return not missing


def load_audit_records(path: str):
    """
    Read audit.jsonl into ({url: record}, [duplicate urls]).

    The first line is metadata - skip it. A URL that appears twice is reported
    instead of being merged (duplicate audit records are never merged).
    """
    records: Dict[str, Dict] = {}
    duplicates: List[str] = []
    with open(path, "r", encoding="utf-8") as f:
        next(f, None)                     # metadata line
        for line in f:
            if not line.strip():
                continue
            record = json.loads(line)
            url = str(record.get("url", "")).strip()
            if not url:
                continue
            if url in records:
                if url not in duplicates:
                    duplicates.append(url)
                continue
            records[url] = record
    return records, duplicates


# --------------------------------------------------------------------------------------
# Load + validate
# --------------------------------------------------------------------------------------
def load_task2_inputs(data_dir: str, output_dir: str, config: Dict) -> Dict:
    """
    Load and validate everything Task 2 needs.

    Returns a dict with:
        target_list    the target-list entries, in file order
        match_urls     {url: sampled_count}
        scored_rows    {url: row of scored_matches.csv}
        audits         {url: audit record} - only match-log URLs
        audit_present  True when audit.jsonl was found
        audit_ignored  how many audit records were ignored (not match-log URLs)
        task2_config   the `task2:` block
        validation     {"valid": bool, "errors": [...], "warnings": [...], "stats": {...}}

    The caller must stop when validation["valid"] is False.
    """
    errors: List[str] = []
    warnings: List[str] = []

    task2_config = get_task2_config(config)
    errors.extend(validate_task2_config(task2_config))

    target_path = os.path.join(data_dir, "target_list.csv")
    match_path = os.path.join(data_dir, "match_log.csv")
    scored_path = os.path.join(output_dir, "scored_matches.csv")
    audit_path = os.path.join(output_dir, "audit.jsonl")

    for path, name in ((target_path, "target_list.csv"),
                       (match_path, "match_log.csv"),
                       (scored_path, "scored_matches.csv")):
        if not os.path.exists(path):
            errors.append(f"{name}: file not found at {path}")

    # --- the target list ---------------------------------------------------------------
    target_list: List[str] = []
    if os.path.exists(target_path) and _check_columns(target_path, "target_list.csv", errors):
        for row in _read_csv(target_path):
            target = (row.get("target") or "").strip()
            if not target:
                errors.append("target_list.csv: empty target")
                continue
            if target in target_list:
                errors.append(f"target_list.csv: duplicate target '{target}'")
                continue
            target_list.append(target)

    # --- the match log (traffic) -------------------------------------------------------
    match_urls: Dict[str, int] = {}
    if os.path.exists(match_path) and _check_columns(match_path, "match_log.csv", errors):
        for row in _read_csv(match_path):
            url = (row.get("url") or "").strip()
            if not url:
                errors.append("match_log.csv: empty url")
                continue
            if url in match_urls:
                errors.append(f"match_log.csv: duplicate url '{url}'")
                continue
            raw = (row.get("sampled_count") or "").strip()
            try:
                count = int(raw)
            except ValueError:
                errors.append(f"match_log.csv: sampled_count is not an integer for "
                              f"'{url}': {raw!r}")
                continue
            if count < 0:
                errors.append(f"match_log.csv: negative sampled_count for '{url}': {count}")
                continue
            match_urls[url] = count

    # --- Task 1's scored matches -------------------------------------------------------
    scored_rows: Dict[str, Dict] = {}
    if os.path.exists(scored_path) and _check_columns(scored_path, "scored_matches.csv", errors):
        for row in _read_csv(scored_path):
            url = (row.get("url") or "").strip()
            if not url:
                errors.append("scored_matches.csv: empty url")
                continue
            if url in scored_rows:
                errors.append(f"scored_matches.csv: duplicate url '{url}'")
                continue
            scored_rows[url] = row

        for url in [u for u in match_urls if u not in scored_rows]:
            errors.append(f"scored_matches.csv: match-log url has no scored row: '{url}'")
        for url in [u for u in scored_rows if u not in match_urls]:
            errors.append(f"scored_matches.csv: scored url is not in the match log: '{url}'")

        for url, row in scored_rows.items():
            raw_score = (row.get("score") or "").strip()
            try:
                score = int(raw_score)
            except ValueError:
                errors.append(f"scored_matches.csv: score is not an integer for "
                              f"'{url}': {raw_score!r}")
            else:
                if not 0 <= score <= 100:
                    errors.append(f"scored_matches.csv: score out of range for "
                                  f"'{url}': {score}")
            scored_from = (row.get("scored_from") or "").strip()
            if scored_from not in VALID_SCORED_FROM:
                errors.append(f"scored_matches.csv: invalid scored_from for "
                              f"'{url}': {scored_from!r}")
            target = (row.get("matched_target") or "").strip()
            if not target:
                errors.append(f"scored_matches.csv: empty matched_target for '{url}'")
            elif target not in target_list:
                errors.append(f"scored_matches.csv: matched_target '{target}' for "
                              f"'{url}' is not in target_list.csv")

    # --- Task 1's audit trail (optional) ------------------------------------------------
    audits: Dict[str, Dict] = {}
    audit_present = os.path.exists(audit_path)
    audit_ignored = 0
    if audit_present:
        audit_records, duplicate_urls = load_audit_records(audit_path)
        for url in duplicate_urls:
            if url in match_urls:
                errors.append(f"audit.jsonl: duplicate audit record for '{url}'")
            else:
                audit_ignored += 1
        for url in [u for u in match_urls if u not in audit_records]:
            errors.append(f"audit.jsonl: no audit record for match-log url '{url}'")
        for url, record in audit_records.items():
            if url not in match_urls:
                audit_ignored += 1
                continue
            audits[url] = record
            status = record.get("crawl_status")
            if status not in VALID_CRAWL_STATUSES:
                errors.append(f"audit.jsonl: unknown crawl_status for '{url}': {status!r}")
            if record.get("is_opaque") and status == "not_candidate":
                warnings.append(f"audit.jsonl: opaque URL with crawl_status "
                                f"'not_candidate': '{url}'")
        if audit_ignored:
            warnings.append(f"audit.jsonl: {audit_ignored} record(s) are not match-log "
                            f"URLs and were ignored")
    else:
        warnings.append("audit.jsonl not found: uncertain traffic is understated, because "
                        "budget-skipped URLs look like ordinary URL-only scores")

    validation = {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "targets": len(target_list),
            "match_urls": len(match_urls),
            "scored_rows": len(scored_rows),
            "audit_records_used": len(audits),
            "audit_records_ignored": audit_ignored,
            "audit_present": audit_present,
            "total_sampled_count": sum(match_urls.values()),
        },
    }

    return {
        "target_list": target_list,
        "match_urls": match_urls,
        "scored_rows": scored_rows,
        "audits": audits,
        "audit_present": audit_present,
        "audit_ignored": audit_ignored,
        "task2_config": task2_config,
        "validation": validation,
    }


# --------------------------------------------------------------------------------------
# One record per match-log URL
# --------------------------------------------------------------------------------------
def build_url_records(inputs: Dict, task2_config: Dict) -> List[Dict]:
    """
    Build one record per match-log URL.

    A record holds only what Task 2 needs to judge a target:
        url, sampled_count, score, scored_from, matched_target,
        band, uncertain, crawl_status, is_opaque

    `uncertain` is True when Task 1 could not read the page, so the URL-only
    score is not proof of anything.
    """
    records: List[Dict] = []
    for url, sampled_count in inputs["match_urls"].items():
        row = inputs["scored_rows"][url]
        audit = inputs["audits"].get(url, {})
        score = int(row["score"])
        scored_from = (row.get("scored_from") or "").strip()

        if inputs["audit_present"]:
            crawl_status = audit.get("crawl_status")
            uncertain = uncertain_from_status(crawl_status)
        else:
            # No audit trail: the only sign of a problem is a failed crawl.
            crawl_status = None
            uncertain = scored_from == "crawl_failed"

        records.append({
            "url": url,
            "sampled_count": sampled_count,
            "score": score,
            "scored_from": scored_from,
            "matched_target": (row.get("matched_target") or "").strip(),
            "band": band_of(score, task2_config),
            "uncertain": uncertain,
            "crawl_status": crawl_status,
            "is_opaque": bool(audit.get("is_opaque", False)),
        })
    return records


# --------------------------------------------------------------------------------------
# Orchestration
# --------------------------------------------------------------------------------------
def run_task2(data_dir: str, output_dir: str, config: Dict) -> Dict:
    """
    Run the whole Task 2 audit: load, validate, aggregate, decide, write.

    Task 2 never scores a URL, never loads the embedding model, never crawls and
    never re-matches a URL: it reads only what Task 1 wrote. When the inputs do
    not validate, nothing is written at all - a broken input never produces a
    report that looks like a good answer.

    Returns a dict with:
        validation          the Task 2 output validation (the files just written)
        input_validation    the validation of the files Task 1 wrote
        decision_counts     how many targets got each decision
        targets_evaluated   how many target-list entries were judged
        recommendation_count / review_count / audit_rows
        files               the four files that were written
        ran                 False when the inputs did not validate
    """
    start = time.time()

    inputs = load_task2_inputs(data_dir, output_dir, config)
    if not inputs["validation"]["valid"]:
        # No output file is written: the inputs must be fixed first.
        return {
            "ran": False,
            "validation": {"valid": False, "errors": inputs["validation"]["errors"],
                           "warnings": inputs["validation"]["warnings"]},
            "input_validation": inputs["validation"],
            "decision_counts": {},
            "targets_evaluated": 0,
            "recommendation_count": 0,
            "review_count": 0,
            "audit_rows": 0,
            "files": [],
        }

    records = build_url_records(inputs, inputs["task2_config"])

    # The matcher is Task 1's own matcher: Task 2 only asks it which entries a
    # URL would match today (covered metrics). It never re-attributes a URL.
    matcher = TargetMatcher(os.path.join(data_dir, "target_list.csv"),
                            lowercase_path=(config.get("matcher") or {}).get("lowercase_path", False))

    analyses = [analyze_target(target, records, inputs["target_list"],
                               inputs["task2_config"], matcher)
                for target in inputs["target_list"]]

    result = write_task2_outputs(analyses, inputs, output_dir,
                                 elapsed_seconds=time.time() - start)
    result["ran"] = True
    result["input_validation"] = inputs["validation"]
    return result
