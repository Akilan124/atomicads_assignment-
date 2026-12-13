"""
Main pipeline for Task 1: URL-First Contextual Relevance Scoring.
Runs the build order of Section 0.5 end to end:
  0 profile data -> 1 parse URLs -> 2 match targets (+ data check) -> 3 score URLs
  -> 6 crawl uncertain/opaque URLs -> 7 write outputs, validate, evaluate.
(Lexicon, embedding, fusion and caps are built and tested as separate stages, but run as one
scoring pass here.)
"""
from __future__ import annotations

import csv
import json
import random
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, List, Tuple

import yaml

from url_features import URLParser, URLFeatures, DEFAULT_CONFIG_PATH
from matcher import TargetMatcher, MatchResult, check_logs_against_targets
from scorer import RelevanceScorer, ScorerAudit
from crawler import Crawler, CrawlResult
from outputs import (build_reason, write_scored_matches, write_scored_misses, write_audit,
                     write_crawl_report, validate_outputs, audit_to_dict)
from evaluation import (generate_evaluation_report, load_scores, load_audits,
                        export_review_sample, domain_variant_comparison)
from recommendation_data import load_recommendation_inputs
from recommendations import RecommendationEngine
from recommendation_outputs import (write_recommendations_csv, validate_recommendations,
                                    write_recommendation_report)

TIMINGS: Dict[str, float] = {}


@contextmanager
def stage(name: str):
    """Measure the wall-clock time of a pipeline stage (reported, never estimated)."""
    start = time.time()
    yield
    TIMINGS[name] = round(time.time() - start, 2)


def load_config(config_path: str) -> dict:
    with open(config_path, "r") as f:
        return yaml.safe_load(f)


def _read_csv(path: str) -> List[Dict]:
    with open(path, "r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_logs(match_log_path: str, miss_log_path: str) -> Tuple[List[Dict], List[Dict]]:
    """Load match and miss logs as [{'url', 'sampled_count'}]."""
    def load(path):
        return [{"url": r["url"].strip(), "sampled_count": int(r["sampled_count"])} for r in _read_csv(path)]
    return load(match_log_path), load(miss_log_path)


def load_target_list(target_list_path: str) -> List[str]:
    return [r["target"].strip() for r in _read_csv(target_list_path) if r.get("target", "").strip()]


# ---------------------------------------------------------------------------------------------
# Step 0
# ---------------------------------------------------------------------------------------------
def step0_profile_data(match_log: List[Dict], miss_log: List[Dict],
                       target_list: List[str], output_dir: str) -> Dict:
    """Step 0: inspect the real CSVs and write data_profile.md."""
    print("=== Step 0: Data Profiling ===")
    all_urls = [r["url"] for r in match_log + miss_log]

    depths = [len([s for s in (u.split("/", 1)[1] if "/" in u else "").split("/") if s]) for u in all_urls]
    domain_volume: Counter = Counter()
    for r in match_log + miss_log:
        domain_volume[r["url"].split("/")[0]] += r["sampled_count"]

    rng = random.Random(42)
    profile = {
        "match_log_rows": len(match_log),
        "miss_log_rows": len(miss_log),
        "target_list_rows": len(target_list),
        "unique_urls": len(set(all_urls)),
        "duplicate_url_rows": len(all_urls) - len(set(all_urls)),
        "url_in_both_logs": len({r["url"] for r in match_log} & {r["url"] for r in miss_log}),
        "url_checks": {
            "has_scheme": sum(u.startswith(("http://", "https://")) for u in all_urls),
            "has_www": sum(u.startswith("www.") for u in all_urls),
            "has_query": sum("?" in u for u in all_urls),
            "has_fragment": sum("#" in u for u in all_urls),
            "has_trailing_slash": sum(u.endswith("/") for u in all_urls),
            "has_uppercase": sum(any(c.isupper() for c in u) for u in all_urls),
        },
        "depth_distribution": dict(sorted(Counter(depths).items())),
        "top_domains_by_sampled_count": domain_volume.most_common(20),
        # Depth of each target: 0 = whole site, 1 = top-level section, 2+ = subsection or page
        "target_depth_distribution": dict(sorted(Counter(len(t.split("/")) - 1 for t in target_list).items())),
        "target_domains": len({t.split("/")[0] for t in target_list}),
        "sample_match_urls": rng.sample([r["url"] for r in match_log], min(30, len(match_log))),
        "sample_miss_urls": rng.sample([r["url"] for r in miss_log], min(30, len(miss_log))),
    }

    Path(output_dir).mkdir(parents=True, exist_ok=True)
    with open(Path(output_dir) / "data_profile.md", "w", encoding="utf-8") as f:
        f.write("# Data Profile\n\n")
        for key, val in profile.items():
            f.write(f"## {key}\n\n```\n{json.dumps(val, indent=2)}\n```\n\n")

    print(f"  match={len(match_log)} miss={len(miss_log)} targets={len(target_list)} "
          f"target_domains={profile['target_domains']}  checks={profile['url_checks']}")
    return profile


# ---------------------------------------------------------------------------------------------
# Steps 1-3
# ---------------------------------------------------------------------------------------------
def step1_parse_urls(all_logs: List[Dict], parser: URLParser) -> Dict[str, URLFeatures]:
    print("=== Step 1: URL Parsing ===")
    features = {e["url"]: parser.parse(e["url"]) for e in all_logs}
    print(f"  parsed {len(features)} URLs, {sum(f.is_opaque for f in features.values())} opaque")
    return features


def step2_match_targets(match_log: List[Dict], miss_log: List[Dict],
                        matcher: TargetMatcher) -> Tuple[Dict[str, MatchResult], Dict]:
    """Step 2: match every URL, then run the Section 4.12 data check."""
    print("=== Step 2: Target Matching ===")
    results = {e["url"]: matcher.match(e["url"]) for e in match_log + miss_log}
    check = check_logs_against_targets(matcher, [e["url"] for e in match_log], [e["url"] for e in miss_log])
    summary = {k: len(v) for k, v in check.items()}
    ok = not any(summary.values())
    print(f"  data check: {'PASS' if ok else 'FAIL'} {summary}")
    if not ok:
        print("  WARNING: the logs contradict the matching rule; inspect these before trusting matched_target:")
        for k, v in check.items():
            print(f"    {k}: {v[:5]}")
    return results, {"passed": ok, **summary}


def step3_score_urls(all_logs: List[Dict], features: Dict[str, URLFeatures],
                     scorer: RelevanceScorer) -> Dict[str, Tuple[int, ScorerAudit]]:
    """Steps 3-5: lexicon + embedding + fusion/caps in one pass (embeddings are batched)."""
    print("=== Steps 3-5: Scoring URLs ===")
    scorer.embedding.precompute([features[e["url"]].scored_text for e in all_logs])
    scores = {e["url"]: scorer.score_url(features[e["url"]]) for e in all_logs}
    print(f"  scored {len(scores)} URLs")
    return scores


# ---------------------------------------------------------------------------------------------
# Step 6
# ---------------------------------------------------------------------------------------------
def step6_crawl(all_logs: List[Dict], features: Dict[str, URLFeatures],
                url_scores: Dict[str, Tuple[int, ScorerAudit]], config: dict, cache_dir: str,
                scorer: RelevanceScorer) -> Tuple[Dict[str, CrawlResult], set, Dict]:
    """Step 6: pick candidates, apply the group budgets, crawl, re-score."""
    print("=== Step 6: Crawling ===")
    crawler = Crawler(config, cache_dir, scorer=scorer)

    all_url_data = [(e["url"], features[e["url"]], e["sampled_count"], *url_scores[e["url"]])
                    for e in all_logs]
    group_a, group_b = crawler.select_candidates(all_url_data)
    selected_a, selected_b, budget_report = crawler.apply_budget(group_a, group_b)
    print(f"  group A (opaque): {len(group_a)} candidates, {len(selected_a)} selected")
    print(f"  group B (uncertain): {len(group_b)} candidates, {len(selected_b)} selected")

    selected = selected_a + selected_b
    crawl_results = {c.url: crawler.crawl_and_score(c) for c in selected}

    selected_urls = set(crawl_results)
    skipped_urls = {c.url for c in group_a + group_b} - selected_urls

    status_counts = Counter(r.status for r in crawl_results.values())
    status_counts["skipped_budget"] = len(skipped_urls)
    status_counts["not_candidate"] = len(all_logs) - len(group_a) - len(group_b)
    failure_types = Counter(r.failure_reason for r in crawl_results.values() if r.status != "success")

    crawl_report = {
        "budget_report": budget_report,
        "status_counts": dict(status_counts),
        "failure_reasons": dict(failure_types),
        "crawled_details": [
            {"url": r.url, "status": r.status, "http_status": r.http_status, "word_count": r.word_count,
             "url_score": url_scores[r.url][0], "content_score": r.content_score, "scored_from": r.scored_from}
            for r in crawl_results.values()
        ],
    }
    print(f"  status counts: {dict(status_counts)}")
    return crawl_results, skipped_urls, crawl_report


# ---------------------------------------------------------------------------------------------
# Step 7
# ---------------------------------------------------------------------------------------------
def final_result(score: int, audit: ScorerAudit, crawl_result, skipped: bool):
    """Section 4.10 final score selection. Returns (score, scored_from, audit, crawl_status)."""
    if crawl_result is None:
        return score, "url", audit, ("skipped_budget" if skipped else "not_candidate")
    if crawl_result.status == "success":
        return crawl_result.content_score, "crawl", crawl_result.content_audit, "success"
    return score, "crawl_failed", audit, crawl_result.status  # fetch_failed / insufficient_content


def step7_outputs(match_log: List[Dict], miss_log: List[Dict], features: Dict[str, URLFeatures],
                  url_scores: Dict[str, Tuple[int, ScorerAudit]], matcher_results: Dict[str, MatchResult],
                  crawl_results: Dict[str, CrawlResult], skipped_urls: set, crawl_report: Dict,
                  scorer: RelevanceScorer, config: dict, data_dir: str, output_dir: str) -> Dict:
    """Step 7: write outputs, validate, evaluate."""
    print("=== Step 7: Outputs & Evaluation ===")
    rows_by_log = {"match": [], "miss": []}
    audits = []

    for log_name, log in (("match", match_log), ("miss", miss_log)):
        for entry in log:
            url = entry["url"]
            url_score, url_audit = url_scores[url]
            crawl_result = crawl_results.get(url)
            score, scored_from, audit, crawl_status = final_result(
                url_score, url_audit, crawl_result, url in skipped_urls)

            # The audit always keeps the URL-only score and the content score side by side
            audit.url_score = url_score
            audit.content_score = crawl_result.content_score if crawl_status == "success" else None
            audit.crawl_status = crawl_status
            audit.failure_reason = crawl_result.failure_reason if crawl_result else ""

            row = {"url": url, "score": score, "scored_from": scored_from,
                   "reason": build_reason(audit, is_crawl=(scored_from == "crawl"), crawl_status=crawl_status)}
            if log_name == "match":
                row["matched_target"] = matcher_results[url].matched_target or ""
            rows_by_log[log_name].append(row)
            audits.append(audit_to_dict(audit, url, features[url], crawl_result, matcher_results[url]))

    out = Path(output_dir)
    write_scored_matches(rows_by_log["match"], str(out / "scored_matches.csv"))
    write_scored_misses(rows_by_log["miss"], str(out / "scored_misses.csv"))
    write_audit(audits, str(out / "audit.jsonl"), config.get("config_version", "1.0"),
                config.get("embedding_model", ""))
    write_crawl_report(crawl_report, str(out / "crawl_report.json"))

    validation = validate_outputs(str(out / "scored_matches.csv"), str(out / "scored_misses.csv"),
                                  f"{data_dir}/match_log.csv", f"{data_dir}/miss_log.csv")

    bands = {"relevant_min": config["scoring"]["relevant_min"], "review_min": config["scoring"]["review_min"]}
    match_scores, miss_scores = load_scores(str(out / "scored_matches.csv"), str(out / "scored_misses.csv"))

    with stage("domain_variant_comparison"):
        domain_cmp = domain_variant_comparison(features, scorer, bands)
    report = generate_evaluation_report(match_scores, miss_scores, str(out / "audit.jsonl"), crawl_report,
                                        output_dir, bands=bands, domain_comparison=domain_cmp,
                                        runtimes=dict(TIMINGS))
    export_review_sample(match_scores, miss_scores, load_audits(str(out / "audit.jsonl")),
                         str(out / "review_sample.csv"), bands)

    print(f"  validation: {'PASS' if validation['valid'] else 'FAIL'}")
    for e in validation["errors"][:10]:
        print(f"    ERROR: {e}")
    return {"validation": validation, "evaluation": report}


# ---------------------------------------------------------------------------------------------
# Step 8
# ---------------------------------------------------------------------------------------------
def step8_recommendations(data_dir: str, output_dir: str, config: dict,
                          matcher: TargetMatcher) -> Dict:
    """Step 8: Evidence-based target-list recommendations.

    Reuses the scored outputs, the audit trail and the original logs. No new
    network requests are made.

    Writes `recommendations.csv` and `recommendation_report.md`, then checks the
    written file against the raw inputs.
    """
    print("=== Step 8: Recommendations ===")

    rec_config = config.get("recommendations", {}) or {}
    scoring = config.get("scoring", {}) or {}
    inputs = load_recommendation_inputs(
        data_dir, output_dir,
        positive_margin_min=rec_config.get("positive_margin_min",
                                           scoring.get("conflict_margin", 0.05)),
        negative_semantic_max=rec_config.get("negative_semantic_max", 10),
    )
    engine = RecommendationEngine(config, matcher, inputs)
    recommendations = engine.generate_recommendations()

    csv_path = str(Path(output_dir) / "recommendations.csv")
    report_path = str(Path(output_dir) / "recommendation_report.md")

    write_recommendations_csv(recommendations, csv_path)
    support = {r.target: r.supporting_urls for r in recommendations}
    validation = validate_recommendations(csv_path, inputs, support)
    write_recommendation_report(recommendations, report_path, engine, inputs, validation)

    counts = Counter(r.action for r in recommendations)
    print(f"  recommendations written: {len(recommendations)}")
    for action in ("ADD", "EXPAND", "REMOVE", "REVIEW"):
        print(f"    {action}: {counts.get(action, 0)}")
    print(f"  recommendation validation: {'PASS' if validation['valid'] else 'FAIL'}")
    for e in validation["errors"][:10]:
        print(f"    ERROR: {e}")

    return {"recommendations": recommendations, "recommendation_validation": validation}


def run_pipeline(data_dir: str = "data", output_dir: str = "outputs",
                 config_path: str = DEFAULT_CONFIG_PATH, cache_dir: str = "cache"):
    print(f"Task 1 pipeline | data: {data_dir} | output: {output_dir}")
    config = load_config(config_path)

    match_log, miss_log = load_logs(f"{data_dir}/match_log.csv", f"{data_dir}/miss_log.csv")
    target_list = load_target_list(f"{data_dir}/target_list.csv")
    all_logs = match_log + miss_log

    with stage("step0_profile"):
        step0_profile_data(match_log, miss_log, target_list, output_dir)

    parser = URLParser(config=config)
    matcher = TargetMatcher(f"{data_dir}/target_list.csv",
                            lowercase_path=config.get("matcher", {}).get("lowercase_path", False))
    scorer = RelevanceScorer(config=config)

    with stage("step1_parse"):
        features = step1_parse_urls(all_logs, parser)
    with stage("step2_match"):
        matcher_results, matcher_check = step2_match_targets(match_log, miss_log, matcher)
    with stage("step3_score"):
        url_scores = step3_score_urls(all_logs, features, scorer)
    with stage("step6_crawl"):
        crawl_results, skipped_urls, crawl_report = step6_crawl(all_logs, features, url_scores, config,
                                                                cache_dir, scorer)
    with stage("step7_outputs"):
        results = step7_outputs(match_log, miss_log, features, url_scores, matcher_results, crawl_results,
                                skipped_urls, crawl_report, scorer, config, data_dir, output_dir)
    with stage("step8_recommendations"):
        results.update(step8_recommendations(data_dir, output_dir, config, matcher))

    # Measured facts only: runtimes, matcher data check, crawl counts, validation result
    recommendation_counts = Counter(r.action for r in results["recommendations"])
    run_report = {"timings_seconds": TIMINGS, "matcher_data_check": matcher_check,
                  "crawl_status_counts": crawl_report["status_counts"],
                  "validation_passed": results["validation"]["valid"],
                  "recommendation_action_counts": dict(recommendation_counts),
                  "recommendation_validation_passed": results["recommendation_validation"]["valid"]}
    (Path(output_dir) / "run_report.json").write_text(json.dumps(run_report, indent=2))
    print(f"Done. Timings (s): {TIMINGS}")
    return results


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Task 1 Relevance Scoring Pipeline")
    ap.add_argument("--data-dir", default="data", help="Directory with the three input CSVs")
    ap.add_argument("--output-dir", default="outputs", help="Output directory")
    ap.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Config file")
    ap.add_argument("--cache-dir", default="cache", help="Cache directory")
    ap.add_argument("--profile-only", action="store_true", help="Run Step 0 (data profile) and stop")
    args = ap.parse_args()

    if args.profile_only:
        m, x = load_logs(f"{args.data_dir}/match_log.csv", f"{args.data_dir}/miss_log.csv")
        step0_profile_data(m, x, load_target_list(f"{args.data_dir}/target_list.csv"), args.output_dir)
    else:
        run_pipeline(args.data_dir, args.output_dir, args.config, args.cache_dir)
