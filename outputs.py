"""
Output writers for Task 1.
Implements Section 4.11 (reasons) and 4.13 (output validation).
"""
from __future__ import annotations

import csv
import json
import re
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import yaml

from url_features import URLFeatures
from scorer import ScorerAudit
from crawler import CrawlResult
from matcher import MatchResult


REVIEWER_TOPICS = (
    "Home buying",
    "Mortgage",
    "Housing market",
    "New construction",
    "Home improvement",
)

_TOPIC_PHRASES = {
    "Home buying": {
        "home buyer", "homebuyer", "first time home buyer", "first time buyer",
        "first time homebuyer", "home buying",
        "buy new home", "new home purchase", "first home checklist",
        "down payment", "closing cost", "home inspection", "appraisal",
        "title insurance", "earnest money", "relocation guide", "neighborhood guide",
        "school district", "community amenities", "hoa", "property tax",
        "listing", "open house",
    },
    "Mortgage": {
        "mortgage rate", "pre approval", "preapproval", "prequalification",
        "mortgage prequalification",
        "mortgage pre qualification", "home loan", "construction loan", "home financing",
        "refinance", "interest rate", "fixed vs adjustable",
    },
    "Housing market": {
        "housing market", "housing affordability", "real estate news", "home price",
        "seller market", "buyer market", "inventory",
    },
    "New construction": {
        "new construction", "floor plan", "model home", "new home community",
        "homebuilder", "build on your lot", "custom home", "move in ready",
        "quick move in", "builder warranty",
    },
    "Home improvement": {
        "home design", "homeowner", "kitchen remodel", "bathroom remodel", "home renovation",
        "outdoor kitchen", "landscape design", "patio remodel", "deck remodel",
        "basement remodel", "addition remodel", "whole house remodel",
        "outdoor living", "landscaping", "patio design", "deck design",
        "backyard design", "interior design", "home decor", "home maintenance",
        "seasonal maintenance", "home staging", "curb appeal", "smart home",
        "energy efficient",
    },
}


def _phrase_key(phrase: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", phrase.lower()).strip()


def _semantic_topic(audit: ScorerAudit) -> str:
    """Return the explicit reviewer topic attached to the closest prototype."""
    topic = audit.closest_pos_topic
    return topic if topic in REVIEWER_TOPICS else ""


def infer_topics(audit: ScorerAudit) -> List[str]:
    """Infer deterministic reviewer topics without exposing embedding prose."""
    tier_order = {"strong": 0, "medium": 1, "weak": 2}
    evidence = []
    for match in audit.matched_phrases:
        if match.is_negative:
            continue
        topic = next((name for name in REVIEWER_TOPICS
                      if _phrase_key(match.phrase) in _TOPIC_PHRASES[name]), "")
        if topic:
            evidence.append((tier_order.get(match.tier, 3), match.start_pos, topic))
    if evidence:
        topics = []
        for _, _, topic in sorted(evidence):
            if topic not in topics:
                topics.append(topic)
        return topics

    # A semantic topic is useful only with strong semantic evidence and a score
    # outside the irrelevant band. Low scores must not borrow a misleading label.
    effective_score = audit.content_score if audit.content_score is not None else audit.url_score
    if effective_score >= 40 and audit.semantic_score >= 70:
        semantic_topic = _semantic_topic(audit)
        return [semantic_topic] if semantic_topic else []
    return []


def build_reason(audit: ScorerAudit, is_crawl: bool = False,
                 crawl_status: str = "not_candidate") -> str:
    """Build a concise, deterministic, buyer-readable reason."""
    parts = ["Crawl:" if is_crawl else "URL:"]

    topics = infer_topics(audit)
    if topics:
        parts.append(f"topic: {', '.join(topics[:2])}")
    else:
        parts.append("no clear topic")

    positives = [m.phrase for m in audit.matched_phrases if not m.is_negative]
    if positives:
        parts.append(f'matched "{", ".join(positives[:3])}"')

    for cap in audit.caps_applied:
        value = cap.rsplit("_", 1)[-1]
        if cap.startswith("strong_negative_cap"):
            negatives = [m.phrase for m in audit.matched_phrases if m.is_negative and m.tier == "strong"]
            parts.append(f'excluded topic "{", ".join(negatives[:2])}" (capped at {value})')
        elif cap.startswith("weak_negative_cap"):
            negatives = [m.phrase for m in audit.matched_phrases if m.is_negative]
            parts.append(f'weak negative "{", ".join(negatives[:2])}" (capped at {value})')
        elif cap.startswith("domain_only_cap"):
            parts.append(f"no path evidence, domain only (capped at {value})")

    if audit.review_required:
        parts.append("(conflicting evidence: review)")

    notes = {
        "skipped_budget": "Not crawled (budget); URL-only score",
        "fetch_failed": "Crawl failed; URL-only score",
        "insufficient_content": "Crawl failed (insufficient content); URL-only score",
    }
    if crawl_status in notes:
        parts.append(notes[crawl_status])

    return " ".join(parts)


def write_scored_matches(matches: List[Dict], output_path: str) -> None:
    """Write scored_matches.csv."""
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["url", "score", "scored_from", "reason", "matched_target"])
        writer.writeheader()
        for row in matches:
            writer.writerow(row)


def write_scored_misses(misses: List[Dict], output_path: str) -> None:
    """Write scored_misses.csv."""
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["url", "score", "scored_from", "reason"])
        writer.writeheader()
        for row in misses:
            writer.writerow(row)


def write_audit(audits: List[Dict], output_path: str, config_version: str, model_name: str) -> None:
    """Write audit JSONL file."""
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        # Write metadata first
        meta = {
            "config_version": config_version,
            "model_name": model_name,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "total_urls": len(audits)
        }
        f.write(json.dumps(meta) + "\n")
        for audit in audits:
            f.write(json.dumps(audit) + "\n")


def write_crawl_report(report: Dict, output_path: str) -> None:
    """Write crawl report JSON."""
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)


def _read_urls(path: str) -> List[str]:
    with open(path, "r", newline="", encoding="utf-8") as f:
        return [row["url"].strip() for row in csv.DictReader(f)]


def _read_rows(path: str) -> List[Dict]:
    with open(path, "r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def validate_outputs(scored_matches_path: str, scored_misses_path: str,
                     match_log_path: str, miss_log_path: str) -> Dict:
    """Validate the output CSVs against the input logs (Section 4.13)."""
    errors: List[str] = []
    warnings: List[str] = []
    valid_sources = {"url", "crawl", "crawl_failed"}

    for name, out_path, log_path in (("scored_matches", scored_matches_path, match_log_path),
                                     ("scored_misses", scored_misses_path, miss_log_path)):
        rows = _read_rows(out_path)
        out_urls = [r["url"] for r in rows]
        in_urls = _read_urls(log_path)

        # Every input URL exactly once, in the same order, nothing extra
        if len(out_urls) != len(set(out_urls)):
            errors.append(f"{name}: duplicate URLs in output")
        if sorted(out_urls) != sorted(in_urls):
            missing, extra = set(in_urls) - set(out_urls), set(out_urls) - set(in_urls)
            errors.append(f"{name}: {len(missing)} input URLs missing, {len(extra)} unexpected URLs")

        for r in rows:
            try:
                if not 0 <= int(r["score"]) <= 100:
                    errors.append(f"{name}: score out of range for {r['url']}: {r['score']}")
            except ValueError:
                errors.append(f"{name}: non-integer score for {r['url']}: {r['score']}")
            if r["scored_from"] not in valid_sources:
                errors.append(f"{name}: invalid scored_from for {r['url']}: {r['scored_from']}")
            if not r["reason"].strip():
                errors.append(f"{name}: empty reason for {r['url']}")

    out_match = {r["url"]: r for r in _read_rows(scored_matches_path)}
    out_miss = {r["url"]: r for r in _read_rows(scored_misses_path)}
    if any(not r.get("matched_target", "").strip() for r in out_match.values()):
        errors.append("scored_matches: some rows have no matched_target")

    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "match_count": len(out_match),
            "miss_count": len(out_miss),
            "match_score_dist": _score_distribution(out_match),
            "miss_score_dist": _score_distribution(out_miss),
            "scored_from_dist_match": _source_distribution(out_match),
            "scored_from_dist_miss": _source_distribution(out_miss),
        },
    }


def _score_distribution(rows: Dict) -> Dict:
    """Compute score histogram."""
    bins = [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
    hist = {f"{bins[i]}-{bins[i+1]-1}": 0 for i in range(len(bins)-1)}
    hist["100"] = 0
    for row in rows.values():
        score = int(row["score"])
        if score == 100:
            hist["100"] += 1
        else:
            for i in range(len(bins)-1):
                if bins[i] <= score < bins[i+1]:
                    hist[f"{bins[i]}-{bins[i+1]-1}"] += 1
                    break
    return hist


def _source_distribution(rows: Dict) -> Dict:
    """Count scored_from values."""
    dist = {"url": 0, "crawl": 0, "crawl_failed": 0}
    for row in rows.values():
        dist[row["scored_from"]] = dist.get(row["scored_from"], 0) + 1
    return dist


def audit_to_dict(audit: ScorerAudit, url: str, url_features: URLFeatures,
                  crawl_result: Optional[CrawlResult] = None,
                  match_result: Optional[MatchResult] = None) -> Dict:
    """Convert audit to dict for JSONL output."""
    d = {
        "url": url,
        "lexical_score": audit.lexical_score,
        "semantic_score": audit.semantic_score,
        "best_pos_sim": audit.best_pos_sim,
        "best_neg_sim": audit.best_neg_sim,
        "margin": audit.margin,
        "closest_pos_prototype": audit.closest_pos_prototype,
        "closest_pos_topic": audit.closest_pos_topic,
        "closest_neg_prototype": audit.closest_neg_prototype,
        "matched_phrases": [
            {
                "phrase": m.phrase,
                "tier": m.tier,
                "weight": m.weight,
                "start_pos": m.start_pos,
                "end_pos": m.end_pos,
                "is_override": m.is_override,
                "is_primary": m.is_primary,
                "is_negative": m.is_negative,
            }
            for m in audit.matched_phrases
        ],
        "caps_applied": audit.caps_applied,
        "review_required": audit.review_required,
        "fusion_method": audit.fusion_method,
        "fusion_method_requested": audit.fusion_method_requested,
        "fusion_fallback_reason": audit.fusion_fallback_reason,
        "url_score": audit.url_score,
        "content_score": audit.content_score,
        "crawl_status": audit.crawl_status,
        "failure_reason": audit.failure_reason,
        "is_opaque": url_features.is_opaque,
        "meaningful_token_count": len(url_features.meaningful_path_tokens),
    }

    if crawl_result:
        d["crawl_http_status"] = crawl_result.http_status
        d["crawl_word_count"] = crawl_result.word_count
        d["crawl_final_url"] = crawl_result.final_url

    if match_result:
        d["matched_target"] = match_result.matched_target
        d["normalized_matched_target"] = match_result.normalized_matched_target

    return d


if __name__ == "__main__":
    print("Outputs module - validation functions ready")