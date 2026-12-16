"""
Task 3 - Mine the misses. Loading, validation and orchestration.

Task 3 works only with what Task 1 already wrote:

    data/miss_log.csv        -> url + sampled_count (the traffic)
    outputs/scored_misses.csv-> url, score, scored_from, reason
    outputs/audit.jsonl      -> crawl_status, is_opaque   (optional)
    data/target_list.csv     -> the entries we already have

It never scores a URL again, never loads the embedding model, never crawls and
never re-matches a URL: a miss-log URL matched no target when the campaign
started, and that is the fact Task 3 works from.

VALIDATION
    Every problem is collected in a list and reported. The caller must stop when
    `validation["valid"]` is False; nothing is ever silently dropped.
"""
from __future__ import annotations

import csv
import json
import os
import time
from typing import Dict, List

from matcher import TargetMatcher
from stage_provenance import (TASK1_CRITICAL_OUTPUTS, TASK3_CRITICAL_OUTPUTS,
                              TASK3_MANIFEST, validate_stage_manifest,
                              write_stage_manifest)
from task2_rules import VALID_CRAWL_STATUSES, VALID_SCORED_FROM, uncertain_from_status
from task3_outputs import write_task3_outputs
from task3_rules import band_for, build_candidates, group_context, review_candidates

# Columns each input file must have.
REQUIRED_COLUMNS = {
    "target_list.csv": ["target"],
    "miss_log.csv": ["url", "sampled_count"],
    "scored_misses.csv": ["url", "score", "scored_from", "reason"],
}

# The config keys the engine needs. These are key names, not thresholds.
REQUIRED_TASK3_SECTIONS = {
    "site": ["min_relevant_urls", "min_relevant_sampled_count",
             "min_relevant_traffic_share", "max_uncertain_traffic_share"],
    "section": ["min_relevant_urls", "min_relevant_sampled_count",
                "min_relevant_traffic_share", "max_uncertain_traffic_share"],
}


# --------------------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------------------
def get_task3_config(config: Dict) -> Dict:
    """
    Pull the `task3:` block out of the campaign config.

    The score bands are NOT repeated in the task3 block: they come from Task 1's
    `scoring:` block (relevant_min / review_min), so there is exactly one place
    where a band can be changed. The task3 block may override them, but by
    default Task 3 and Task 1 always agree on what "relevant" means.
    """
    config = config or {}
    task3 = dict(config.get("task3") or {})
    scoring = config.get("scoring") or {}
    if "relevant_score_min" not in task3 and "relevant_min" in scoring:
        task3["relevant_score_min"] = scoring["relevant_min"]
    if "review_score_min" not in task3 and "review_min" in scoring:
        task3["review_score_min"] = scoring["review_min"]
    return task3


def validate_task3_config(task3: Dict) -> List[str]:
    """Check that every threshold Task 3 needs is configured."""
    errors: List[str] = []
    for key in ("relevant_score_min", "review_score_min"):
        if key not in task3:
            errors.append(f"config: task3.{key} is missing")
    for section, keys in REQUIRED_TASK3_SECTIONS.items():
        if section not in task3:
            errors.append(f"config: task3.{section} is missing")
            continue
        block = task3[section] or {}
        for key in keys:
            if key not in block:
                errors.append(f"config: task3.{section}.{key} is missing")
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
def load_task3_inputs(data_dir: str, output_dir: str, config: Dict) -> Dict:
    """
    Load and validate everything Task 3 needs.

    Returns a dict with:
        target_list    the target-list entries, in file order
        miss_urls      {url: sampled_count}
        scored_rows    {url: row of scored_misses.csv}
        audits         {url: audit record} - only miss-log URLs
        audit_present  True when audit.jsonl was found
        audit_ignored  how many audit records were ignored (not miss-log URLs)
        task3_config   the `task3:` block plus the score bands
        validation     {"valid": bool, "errors": [...], "warnings": [...], "stats": {...}}
    """
    errors: List[str] = []
    warnings: List[str] = []

    task3_config = get_task3_config(config)
    errors.extend(validate_task3_config(task3_config))

    target_path = os.path.join(data_dir, "target_list.csv")
    miss_path = os.path.join(data_dir, "miss_log.csv")
    scored_path = os.path.join(output_dir, "scored_misses.csv")
    audit_path = os.path.join(output_dir, "audit.jsonl")

    for path, name in ((target_path, "target_list.csv"),
                       (miss_path, "miss_log.csv"),
                       (scored_path, "scored_misses.csv")):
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

    # --- the miss log (traffic) --------------------------------------------------------
    miss_urls: Dict[str, int] = {}
    if os.path.exists(miss_path) and _check_columns(miss_path, "miss_log.csv", errors):
        for row in _read_csv(miss_path):
            url = (row.get("url") or "").strip()
            if not url:
                errors.append("miss_log.csv: empty url")
                continue
            if url in miss_urls:
                errors.append(f"miss_log.csv: duplicate url '{url}'")
                continue
            raw = (row.get("sampled_count") or "").strip()
            try:
                count = int(raw)
            except ValueError:
                errors.append(f"miss_log.csv: sampled_count is not an integer for "
                              f"'{url}': {raw!r}")
                continue
            if count < 0:
                errors.append(f"miss_log.csv: negative sampled_count for '{url}': {count}")
                continue
            miss_urls[url] = count

    # --- Task 1's scored misses ---------------------------------------------------------
    scored_rows: Dict[str, Dict] = {}
    if os.path.exists(scored_path) and _check_columns(scored_path, "scored_misses.csv", errors):
        for row in _read_csv(scored_path):
            url = (row.get("url") or "").strip()
            if not url:
                errors.append("scored_misses.csv: empty url")
                continue
            if url in scored_rows:
                errors.append(f"scored_misses.csv: duplicate url '{url}'")
                continue
            scored_rows[url] = row

        for url in [u for u in miss_urls if u not in scored_rows]:
            errors.append(f"scored_misses.csv: miss-log url has no scored row: '{url}'")
        for url in [u for u in scored_rows if u not in miss_urls]:
            errors.append(f"scored_misses.csv: scored url is not in the miss log: '{url}'")

        for url, row in scored_rows.items():
            raw_score = (row.get("score") or "").strip()
            try:
                score = int(raw_score)
            except ValueError:
                errors.append(f"scored_misses.csv: score is not an integer for "
                              f"'{url}': {raw_score!r}")
            else:
                if not 0 <= score <= 100:
                    errors.append(f"scored_misses.csv: score out of range for "
                                  f"'{url}': {score}")
            scored_from = (row.get("scored_from") or "").strip()
            if scored_from not in VALID_SCORED_FROM:
                errors.append(f"scored_misses.csv: invalid scored_from for "
                              f"'{url}': {scored_from!r}")
            if not (row.get("reason") or "").strip():
                errors.append(f"scored_misses.csv: empty reason for '{url}'")

    # --- Task 1's audit trail (optional) ------------------------------------------------
    audits: Dict[str, Dict] = {}
    audit_present = os.path.exists(audit_path)
    audit_ignored = 0
    if audit_present:
        audit_records, duplicate_urls = load_audit_records(audit_path)
        for url in duplicate_urls:
            if url in miss_urls:
                errors.append(f"audit.jsonl: duplicate audit record for '{url}'")
            else:
                audit_ignored += 1
        for url in [u for u in miss_urls if u not in audit_records]:
            errors.append(f"audit.jsonl: no audit record for miss-log url '{url}'")
        for url, record in audit_records.items():
            if url not in miss_urls:
                audit_ignored += 1
                continue
            audits[url] = record
            status = record.get("crawl_status")
            if status not in VALID_CRAWL_STATUSES:
                errors.append(f"audit.jsonl: unknown crawl_status for '{url}': {status!r}")
        if audit_ignored:
            warnings.append(f"audit.jsonl: {audit_ignored} record(s) are not miss-log "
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
            "miss_urls": len(miss_urls),
            "scored_rows": len(scored_rows),
            "audit_records_used": len(audits),
            "audit_records_ignored": audit_ignored,
            "audit_present": audit_present,
            "total_sampled_count": sum(miss_urls.values()),
        },
    }

    return {
        "target_list": target_list,
        "miss_urls": miss_urls,
        "scored_rows": scored_rows,
        "audits": audits,
        "audit_present": audit_present,
        "audit_ignored": audit_ignored,
        "task3_config": task3_config,
        "validation": validation,
    }


# --------------------------------------------------------------------------------------
# One record per miss-log URL
# --------------------------------------------------------------------------------------
def build_url_records(inputs: Dict, task3_config: Dict) -> List[Dict]:
    """
    Build one record per miss-log URL.

    A record holds only what Task 3 needs to judge a URL:
        url, sampled_count, score, scored_from, band, uncertain, review_required,
        crawl_status, is_opaque

    `uncertain` is True when Task 1 could not read the page, so the URL-only
    score is not proof of anything.
    """
    records: List[Dict] = []
    for url, sampled_count in inputs["miss_urls"].items():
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
            "band": band_for(score, task3_config),
            "uncertain": uncertain,
            "review_required": bool(audit.get("review_required", False)),
            "crawl_status": crawl_status,
            "is_opaque": bool(audit.get("is_opaque", False)),
        })
    return records


# --------------------------------------------------------------------------------------
# Orchestration
# --------------------------------------------------------------------------------------
TASK3_OUTPUT_FILES = (
    "task3_recommendations.csv",
    "task3_candidate_audit.csv",
    "task3_review_queue.csv",
    "task3_report.md",
    TASK3_MANIFEST,
)


def clear_task3_outputs(output_dir: str) -> None:
    """Remove prior Task 3 artifacts so a failed run cannot look current."""
    for name in TASK3_OUTPUT_FILES:
        path = os.path.join(output_dir, name)
        if os.path.exists(path):
            os.remove(path)


def run_task3(data_dir: str, output_dir: str, config: Dict) -> Dict:
    """
    Run the whole Task 3 audit: load, validate, group, decide, write.

    Task 3 never scores a URL, never loads the embedding model, never crawls and
    never re-matches a URL: it reads only what Task 1 wrote. When the inputs do
    not validate, nothing is written at all.

    Returns a dict with:
        validation          the Task 3 output validation (the files just written)
        input_validation    the validation of the files Task 1 wrote
        candidates          the entries to add
        review_count        how many URLs need a human look
        ran                 False when the inputs did not validate
    """
    start = time.time()
    clear_task3_outputs(output_dir)

    provenance_errors = validate_stage_manifest(
        output_dir, "task1", config, data_dir, TASK1_CRITICAL_OUTPUTS)
    if provenance_errors:
        return {
            "ran": False,
            "validation": {"valid": False, "errors": provenance_errors,
                           "warnings": []},
            "input_validation": {"valid": False, "errors": provenance_errors,
                                 "warnings": []},
            "candidates": [],
            "review_count": 0,
            "files": [],
        }

    inputs = load_task3_inputs(data_dir, output_dir, config)
    if not inputs["validation"]["valid"]:
        return {
            "ran": False,
            "validation": {"valid": False, "errors": inputs["validation"]["errors"],
                           "warnings": inputs["validation"]["warnings"]},
            "input_validation": inputs["validation"],
            "candidates": [],
            "review_count": 0,
            "files": [],
        }

    records = build_url_records(inputs, inputs["task3_config"])

    # The matcher is Task 1's own matcher: Task 3 only asks it where a URL sits
    # and whether an existing entry already covers it.
    matcher = TargetMatcher(os.path.join(data_dir, "target_list.csv"),
                            lowercase_path=(config.get("matcher") or {}).get("lowercase_path", False))

    candidates = build_candidates(records, inputs["target_list"], matcher,
                                  inputs["task3_config"])
    review = review_candidates(records, matcher, inputs["task3_config"])
    context = group_context(records, matcher)

    # URLs that an existing entry already matches: adding something for them
    # would change nothing, so they are reported as covered.
    covered = {}
    for record in records:
        matches = matcher.all_matching_targets(record["url"])
        if matches:
            covered[record["url"]] = matches[0]

    result = write_task3_outputs(records, candidates, review, inputs, output_dir,
                                 context, covered, matcher,
                                 elapsed_seconds=time.time() - start)
    if result["validation"]["valid"]:
        manifest_path = write_stage_manifest(
            output_dir, "task3", config, data_dir, TASK3_CRITICAL_OUTPUTS)
        result["files"].append(manifest_path)
    else:
        manifest_path = os.path.join(output_dir, TASK3_MANIFEST)
        if os.path.exists(manifest_path):
            os.remove(manifest_path)
    result["ran"] = True
    result["input_validation"] = inputs["validation"]
    result["candidates"] = candidates
    return result
