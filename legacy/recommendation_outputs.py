"""
Task 1 recommendation engine - PART 3: writing and checking the output files.

Three jobs:

  write_recommendations_csv()  -> `outputs/task1_recommendations.csv`
  validate_recommendations()   -> checks the file against the schema and the source data
  write_recommendation_report() -> `outputs/task1_recommendation_report.md`

The validator is the safety net: it re-checks the written file against the raw
input data, so a bug in the rules cannot quietly produce a plausible-looking
but wrong file. It never raises - it returns a report with `valid`, `errors`
and `warnings`.
"""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set

from .recommendation_data import (
    RECOMMENDATION_COLUMNS,
    VALID_ACTIONS,
    VALID_LEVELS,
    Recommendation,
    RecommendationInputs,
)


# --------------------------------------------------------------------------------------
# CSV
# --------------------------------------------------------------------------------------
def write_recommendations_csv(recommendations: Sequence[Recommendation], path: str) -> None:
    """Write recommendations.csv with the exact required columns and order."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=RECOMMENDATION_COLUMNS)
        writer.writeheader()
        for r in recommendations:
            writer.writerow(r.to_row())


# --------------------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------------------
def validate_recommendations(path: str, inputs: RecommendationInputs,
                             supporting_urls: Optional[Dict[str, List[str]]] = None) -> Dict:
    """
    Check the written file against the required schema and against the source data.

    Checks performed:
      1. file exists
      2. columns are exactly the required list, in order
      3. target is not empty
      4. action is one of ADD / EXPAND / REMOVE / REVIEW
      5. level is one of HIGH / MEDIUM / LOW
      6. score is an integer in 0-100
      7. url_count is a positive integer
      8. sampled_count is a non-negative integer
      9. sampled_count never exceeds the traffic supplied in the input logs
      10. no duplicate target/action combination
      11. no target has two different actions
      12. no ADD for a target the list already covers
      13. every target is traceable to a real input URL or an existing target
      14. REMOVE / EXPAND targets exist in target_list.csv
      15. the score equals the documented traffic-weighted mean of its supporting URLs
      16. sampled_count equals the sum of the supporting URLs' sampled_count
      17. no broad ADD sits next to a narrower ADD

    Returns a report with `valid`, `errors`, `warnings` and `stats`.
    """
    report: Dict = {"valid": True, "errors": [], "warnings": [], "stats": {}}

    def fail(message: str) -> None:
        report["valid"] = False
        report["errors"].append(message)

    if not Path(path).exists():
        fail(f"recommendations file not found: {path}")
        return report

    with open(path, "r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames or []
        rows = list(reader)

    if header != RECOMMENDATION_COLUMNS:
        fail(f"columns must be exactly {RECOMMENDATION_COLUMNS}, got {header}")

    total_input_sampled = sum(
        int(u.sampled_count) for u in inputs.all_urls.values() if u.sampled_count is not None
    )
    existing_targets = {t.strip() for t in inputs.target_list}
    seen_keys: Set[tuple] = set()
    actions_by_target: Dict[str, Set[str]] = defaultdict(set)
    add_targets: List[str] = []

    for i, row in enumerate(rows, start=2):
        target = (row.get("target") or "").strip()
        action = (row.get("action") or "").strip()
        level = (row.get("level") or "").strip()

        if not target:
            fail(f"row {i}: empty target")
        if action not in VALID_ACTIONS:
            fail(f"row {i}: invalid action '{action}'")
        if level not in VALID_LEVELS:
            fail(f"row {i}: invalid level '{level}'")

        try:
            score = int(float(row.get("score", "")))
            if not 0 <= score <= 100:
                fail(f"row {i}: score {score} outside 0-100")
        except (TypeError, ValueError):
            fail(f"row {i}: score is not numeric: {row.get('score')!r}")

        try:
            url_count = int(row.get("url_count", ""))
            if url_count < 1:
                fail(f"row {i}: url_count {url_count} must be at least 1")
        except (TypeError, ValueError):
            fail(f"row {i}: url_count is not an integer: {row.get('url_count')!r}")

        try:
            sampled = int(row.get("sampled_count", ""))
            if sampled < 0:
                fail(f"row {i}: sampled_count {sampled} is negative")
            if sampled > total_input_sampled:
                fail(f"row {i}: sampled_count {sampled} exceeds the total supplied traffic")
        except (TypeError, ValueError):
            fail(f"row {i}: sampled_count is not an integer: {row.get('sampled_count')!r}")

        key = (target, action)
        if key in seen_keys:
            fail(f"row {i}: duplicate target/action combination {key}")
        seen_keys.add(key)

        if target:
            actions_by_target[target].add(action)
            if action == "ADD":
                add_targets.append(target)

        # Traceability: the target must be an existing entry, or a prefix of a real input URL.
        if target and target not in existing_targets:
            traceable = any(u == target or u.startswith(target + "/") for u in inputs.all_urls)
            if not traceable:
                fail(f"row {i}: target '{target}' is not traceable to any input URL")

        # REMOVE and EXPAND must point at an entry that is really in the target list.
        if target and action in ("REMOVE", "EXPAND") and target not in existing_targets:
            fail(f"row {i}: {action} target '{target}' is not in target_list.csv")

    # One action per target: no target is both added and removed.
    for target, actions in actions_by_target.items():
        if len(actions) > 1:
            fail(f"target '{target}' has conflicting actions {sorted(actions)}")

    # An ADD must not repeat a target the list already covers - unless the covering
    # entry is being removed in the same run, which is the "keep only the relevant
    # part" pattern.
    removed_targets = {target for target, actions in actions_by_target.items()
                       if "REMOVE" in actions}
    for target in add_targets:
        for existing in existing_targets:
            if existing in removed_targets:
                continue
            if existing == target or target.startswith(existing + "/"):
                fail(f"ADD target '{target}' is already covered by target_list entry '{existing}'")
                break

    # A broad ADD must not sit next to a narrower ADD.
    for broad in add_targets:
        if "/" not in broad:
            continue
        for narrow in add_targets:
            if narrow != broad and narrow.startswith(broad + "/"):
                fail(f"ADD target '{broad}' duplicates the narrower ADD target '{narrow}'")

    # Recompute the score and traffic from the supporting URLs.
    if supporting_urls:
        for i, row in enumerate(rows, start=2):
            target = (row.get("target") or "").strip()
            urls = supporting_urls.get(target)
            if not urls:
                continue
            evidence = [inputs.all_urls[u] for u in urls if u in inputs.all_urls]
            if not evidence:
                continue
            weights = [u.weight for u in evidence]
            total_weight = sum(weights)
            if total_weight > 0:
                expected = int(round(round(sum(u.score * w for u, w in zip(evidence, weights))
                                          / total_weight, 2)))
            else:
                expected = int(round(round(sum(u.score for u in evidence) / len(evidence), 2)))
            try:
                score = int(float(row.get("score", "")))
            except (TypeError, ValueError):
                continue
            if score != expected:
                fail(f"row {i}: score {score} does not match the traffic-weighted mean {expected}")
            expected_sampled = sum(int(u.sampled_count) for u in evidence
                                   if u.sampled_count is not None)
            try:
                sampled = int(row.get("sampled_count", ""))
            except (TypeError, ValueError):
                continue
            if sampled != expected_sampled:
                fail(f"row {i}: sampled_count {sampled} does not match the supporting URLs' "
                     f"total {expected_sampled}")

    report["stats"]["rows"] = len(rows)
    report["stats"]["action_counts"] = dict(Counter((r.get("action") or "").strip() for r in rows))
    report["stats"]["level_counts"] = dict(Counter((r.get("level") or "").strip() for r in rows))
    report["stats"]["total_input_sampled_count"] = total_input_sampled
    return report


# --------------------------------------------------------------------------------------
# Markdown report
# --------------------------------------------------------------------------------------
def write_recommendation_report(recommendations: Sequence[Recommendation], path: str,
                                engine, inputs: RecommendationInputs,
                                validation: Dict, data_kind: str = "assignment data") -> None:
    """Write a human-readable summary of what was produced and how."""
    rules = engine.rules
    action_counts = Counter(r.action for r in recommendations)
    level_counts = Counter(r.level for r in recommendations)
    ranked = sorted(recommendations, key=lambda r: (-r.score, -r.sampled_count, r.target))

    lines: List[str] = []
    lines.append("# Recommendation Report")
    lines.append("")
    lines.append(f"Generated from {data_kind}. Every number below was produced by the run.")
    lines.append("")

    # ---- totals ---------------------------------------------------------------------
    lines.append("## Totals")
    lines.append("")
    lines.append(f"- Total recommendations: **{len(recommendations)}**")
    for action in VALID_ACTIONS:
        lines.append(f"- {action}: **{action_counts.get(action, 0)}**")
    lines.append("")
    for level in VALID_LEVELS:
        lines.append(f"- {level} confidence: **{level_counts.get(level, 0)}**")
    lines.append("")

    # ---- how a row was derived -------------------------------------------------------
    lines.append("## Methodology")
    lines.append("")
    lines.append("Each candidate target is scored from the URLs that support it:")
    lines.append("")
    lines.append("- `url_count` - number of unique input URLs behind the row")
    lines.append("- `sampled_count` - sum of the supplied `sampled_count` of those URLs (never multiplied)")
    lines.append("- `score` - traffic-weighted mean relevance")
    lines.append("")
    lines.append("```")
    lines.append("Sw = sum(s_i * w_i) / sum(w_i)")
    lines.append("s_i = relevance score of URL i, w_i = supplied sampled_count of URL i")
    lines.append("```")
    lines.append("")
    lines.append("If no URL carries a usable `sampled_count`, the plain mean is used and the")
    lines.append("row says so in its reason. Traffic is never used as a relevance signal.")
    lines.append("")
    lines.append("`level` is the confidence in the recommendation, not the relevance score:")
    lines.append("")
    lines.append(f"- HIGH - at least {rules['level_high_min_urls']} supporting URLs, "
                 f"at least {rules['level_high_min_sampled']} total sampled_count, "
                 f"consistent scores and at least half the URLs backed by fetched content")
    lines.append(f"- MEDIUM - at least {rules['level_medium_min_urls']} supporting URLs with generally "
                 f"consistent evidence")
    lines.append("- LOW - few observations, URL-only evidence, conflicting signals or missing content")
    lines.append("")
    lines.append("Each row also states its granularity (`site`, `section` or `page`), which is")
    lines.append("the shape of the target entry itself: a whole domain, a domain plus one path")
    lines.append("segment, or a deeper path.")
    lines.append("")

    # ---- rules -----------------------------------------------------------------------
    lines.append("## Thresholds and confidence definitions")
    lines.append("")
    lines.append(f"- Relevant band: score >= {rules['relevant_min']}")
    lines.append(f"- Review band: {rules['review_min']} <= score < {rules['relevant_min']}")
    lines.append(f"- Not relevant: score < {rules['review_min']}")
    lines.append("")
    lines.append("Action rules:")
    lines.append("")
    lines.append(f"- ADD - missed URLs scoring >= {rules['add_min_score']} grouped at the narrowest "
                 f"slash-boundary section that still has at least {rules['add_min_urls_per_section']} "
                 f"supporting URLs; a whole domain needs at least {rules['add_min_urls_per_domain']} URLs "
                 f"spread over at least {rules['add_min_domain_sections']} sections and no mixed-topic traffic. "
                 f"A section is only promoted when at least {rules['add_min_section_relevant_pct']:.0f}% of the "
                 f"pages observed under it are relevant, otherwise the individual pages are added")
    lines.append(f"- EXPAND - an existing entry is too narrow: relevant missed traffic sits beside it "
                 f"under a parent path the list does not cover. The row names the existing entry to widen "
                 f"and the reason names the wider path")
    lines.append(f"- REMOVE - an existing target with at least {rules['remove_min_urls']} measured URLs, "
                 f"at least {rules['remove_min_negative_urls']} of them below {rules['review_min']}, at most "
                 f"{rules['remove_max_relevant_pct']:.0f}% relevant and excluded-topic evidence on at least "
                 f"{rules['remove_min_negative_evidence_pct']:.0f}% of the low-scoring URLs. Crawl failures, "
                 f"insufficient content and opaque URLs are never counted as evidence. The relevant part "
                 f"of the target is added back as a narrow entry in the same run")
    lines.append("- REVIEW - fallback for mixed content, too few observations, conflicting signals or "
                 "unconfirmed crawls; it never changes the target list on its own")
    lines.append("")

    # ---- top rows --------------------------------------------------------------------
    lines.append("## Top recommendations")
    lines.append("")
    if not recommendations:
        lines.append("No recommendation met the configured thresholds on this dataset.")
    else:
        lines.append("Ranked by relevance and volume (sampled_count).")
        lines.append("")
        lines.append("| target | action | level | score | urls | sampled_count |")
        lines.append("|---|---|---|---|---|---|")
        for r in ranked[:int(rules["top_n_in_report"])]:
            lines.append(f"| `{r.target}` | {r.action} | {r.level} | {r.score} | "
                         f"{r.url_count} | {r.sampled_count} |")
    lines.append("")

    lines.append("## Evidence for the top recommendations")
    lines.append("")
    for r in ranked[:min(5, len(ranked))]:
        lines.append(f"### {r.action} `{r.target}` ({r.level}, score {r.score})")
        lines.append("")
        lines.append(r.reason)
        lines.append("")
        if r.supporting_urls:
            lines.append("Supporting URLs:")
            lines.append("")
            for url in r.supporting_urls[:8]:
                lines.append(f"- `{url}`")
            if len(r.supporting_urls) > 8:
                lines.append(f"- ... and {len(r.supporting_urls) - 8} more")
            lines.append("")

    if recommendations:
        lines.append("## Full recommendation list")
        lines.append("")
        lines.append("| target | action | level | score | urls | sampled_count |")
        lines.append("|---|---|---|---|---|---|")
        for r in ranked:
            lines.append(f"| `{r.target}` | {r.action} | {r.level} | {r.score} | "
                         f"{r.url_count} | {r.sampled_count} |")
        lines.append("")
        lines.append("Full reasons and supporting URLs are in `task1_recommendations.csv` and the audit trail.")
        lines.append("")

    # ---- limitations -----------------------------------------------------------------
    lines.append("## Limitations")
    lines.append("")
    if action_counts.get("EXPAND", 0) == 0:
        if engine.expand_candidates_found:
            lines.append(f"- No EXPAND row survived: {engine.expand_candidates_found} widening "
                         f"candidate(s) were found but dropped by the relevance-share or "
                         f"sibling-risk rules.")
        else:
            lines.append("- No EXPAND row: no relevant missed URL sat beside an existing entry "
                         "under a parent path the target list does not cover, so no existing entry "
                         "was too narrow on this data.")

    from_crawl = sum(1 for u in inputs.all_urls.values() if u.scored_from == "crawl")
    url_only = sum(1 for u in inputs.all_urls.values() if u.scored_from == "url")
    crawl_failed = sum(1 for u in inputs.all_urls.values() if u.scored_from == "crawl_failed")
    total_urls = len(inputs.all_urls)
    if total_urls:
        lines.append(f"- Evidence coverage: {from_crawl} of {total_urls} URLs were scored from "
                     f"fetched content, {url_only} from the URL alone, {crawl_failed} kept their "
                     f"URL score because the crawl failed. That is why most rows are LOW or "
                     f"MEDIUM confidence: one URL plus a URL-only signal is thin evidence.")
    crawl_attempted = sum(1 for u in inputs.all_urls.values() if u.crawl_attempted)
    crawl_success = sum(1 for u in inputs.all_urls.values() if u.crawled_successfully)
    if crawl_attempted:
        lines.append(f"- {crawl_success} of {crawl_attempted} crawl attempts produced usable content "
                     f"({100.0 * crawl_success / crawl_attempted:.0f}%). "
                     f"Failed and insufficient pages are counted as 'no content evidence', never as proof of irrelevance.")
    else:
        lines.append("- No URL was crawled, so every recommendation rests on URL-derived evidence only.")
    lines.append("- A crawl failure or insufficient content is not evidence of irrelevance, so those URLs "
                 "cannot drive a REMOVE on their own.")
    lines.append("- A low score caused by missing URL information (opaque URLs) cannot drive a REMOVE.")
    lines.append("- The relevance scorer itself is unvalidated until human-reviewed labels exist, so the "
                 "scores behind these rows inherit that uncertainty.")
    lines.append("- Thresholds in `config/campaign.yaml` are placeholders until reviewed labels exist; "
                 "the rules are stable, the numbers are hypotheses.")
    lines.append("")

    # ---- validation ------------------------------------------------------------------
    lines.append("## Validation")
    lines.append("")
    lines.append(f"- task1_recommendations.csv schema and traceability check: "
                 f"**{'PASS' if validation.get('valid') else 'FAIL'}**")
    for e in validation.get("errors", [])[:10]:
        lines.append(f"  - ERROR: {e}")
    for w in validation.get("warnings", [])[:10]:
        lines.append(f"  - WARNING: {w}")
    lines.append("")
    lines.append("Unit tests passing proves the rules behave as specified. It does not make these")
    lines.append("recommendations statistically validated; that needs a human-reviewed label set.")
    lines.append("")

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(lines), encoding="utf-8")
