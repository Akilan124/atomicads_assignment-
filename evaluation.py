"""
Evaluation and analysis for Task 1 (Section 6).

Descriptive sanity checks only: with no human labels there is no accuracy to report.
Bands and thresholds come from the config; nothing here is a validated value.
"""
from __future__ import annotations

import csv
import json
import random
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

DEFAULT_BANDS = {"relevant_min": 70, "review_min": 40}
GAP_THRESHOLD = 30  # URL-vs-content difference worth explaining (placeholder)
TRAP_WORDS = ["recipe", "cooking", "gift", "celebrity", "sports", "gaming", "politics", "weather", "rental"]


def band_of(score: int, bands: Dict) -> str:
    if score >= bands["relevant_min"]:
        return "relevant"
    return "review" if score >= bands["review_min"] else "not_relevant"


def load_scores(scored_matches_path: str, scored_misses_path: str) -> Tuple[Dict, Dict]:
    """Load scores from the output CSVs."""
    def read(path):
        with open(path, "r", newline="", encoding="utf-8") as f:
            return {r["url"]: {"score": int(r["score"]), "scored_from": r["scored_from"],
                               "reason": r["reason"], "matched_target": r.get("matched_target", "")}
                    for r in csv.DictReader(f)}
    return read(scored_matches_path), read(scored_misses_path)


def load_audits(audit_path: str) -> Dict[str, Dict]:
    """Load audit.jsonl (first line is metadata) into {url: audit}."""
    audits = {}
    with open(audit_path, "r", encoding="utf-8") as f:
        next(f, None)
        for line in f:
            if line.strip():
                a = json.loads(line)
                audits[a["url"]] = a
    return audits


def _basic_stats(values: List[float]) -> Dict:
    if not len(values):
        return {}
    arr = np.array(values)
    return {"count": len(values), "mean": float(arr.mean()), "median": float(np.median(arr)),
            "std": float(arr.std()), "min": float(arr.min()), "max": float(arr.max()),
            "p25": float(np.percentile(arr, 25)), "p75": float(np.percentile(arr, 75))}


def score_distributions(match_scores: Dict, miss_scores: Dict, bands: Dict = DEFAULT_BANDS) -> Dict:
    """Score histograms, band counts and summary stats: match log vs miss log."""
    def one(scores):
        values = [d["score"] for d in scores.values()]
        hist = Counter(f"{min(v // 10, 9) * 10}-{min(v // 10, 9) * 10 + 9}" for v in values)
        return {"histogram": dict(sorted(hist.items(), key=lambda kv: int(kv[0].split("-")[0]))),
                "bands": dict(Counter(band_of(v, bands) for v in values)),
                "stats": _basic_stats(values)}
    return {"match": one(match_scores), "miss": one(miss_scores), "bands_used": bands}


def url_vs_content_agreement(audits: Dict[str, Dict]) -> Dict:
    """URL-only vs content score for successfully crawled pages."""
    rows = [(a["url"], a["url_score"], a["content_score"]) for a in audits.values()
            if a.get("crawl_status") == "success" and a.get("content_score") is not None]
    if not rows:
        return {"message": "No successful crawls to compare"}

    url_s = np.array([r[1] for r in rows])
    content_s = np.array([r[2] for r in rows])
    gaps = sorted(({"url": u, "url_score": us, "content_score": cs, "gap": abs(us - cs)}
                   for u, us, cs in rows if abs(us - cs) >= GAP_THRESHOLD),
                  key=lambda g: -g["gap"])
    return {
        "crawled_count": len(rows),
        "url_mean": float(url_s.mean()),
        "content_mean": float(content_s.mean()),
        "mean_diff": float((content_s - url_s).mean()),
        "correlation": (float(np.corrcoef(url_s, content_s)[0, 1])
                        if len(rows) > 1 and url_s.std() > 0 and content_s.std() > 0 else None),
        "gap_threshold": GAP_THRESHOLD,
        "large_gaps": gaps[:20],
        "gap_stats": _basic_stats(list(np.abs(url_s - content_s))),
    }


def lexicon_embedding_agreement(audits: Dict[str, Dict], high: int = 70, low: int = 40) -> Dict:
    """Pages where the lexicon and the embedding disagree strongly (diagnostic, not a crawl trigger)."""
    disagreements = [{"url": a["url"], "lexical": a["lexical_score"], "semantic": a["semantic_score"],
                      "margin": a.get("margin", 0)}
                     for a in audits.values()
                     if (a["lexical_score"] >= high and a["semantic_score"] <= low)
                     or (a["lexical_score"] <= low and a["semantic_score"] >= high)]
    return {"disagreement_count": len(disagreements), "total": len(audits),
            "thresholds": {"high": high, "low": low}, "examples": disagreements[:20]}


def handpicked_examples(match_scores: Dict, miss_scores: Dict, audits: Dict[str, Dict]) -> Dict:
    """High, borderline, low examples, keyword traps and review-required cases for the write-up."""
    rows = ([("match", u, d["score"], d["reason"]) for u, d in match_scores.items()]
            + [("miss", u, d["score"], d["reason"]) for u, d in miss_scores.items()])
    rows.sort(key=lambda r: r[2], reverse=True)

    def fmt(items):
        return [{"source": s, "url": u, "score": sc, "reason": r} for s, u, sc, r in items]

    scores = {**{u: d["score"] for u, d in match_scores.items()}, **{u: d["score"] for u, d in miss_scores.items()}}
    return {
        "high": fmt(rows[:5]),
        "low": fmt(rows[-5:]),
        "borderline": fmt([r for r in rows if 40 <= r[2] <= 69][:5]),
        "keyword_traps": fmt([r for r in rows if r[2] >= 70 and any(w in r[1].lower() for w in TRAP_WORDS)][:5]),
        "review_required": [{"url": u, "score": scores[u], "caps": a.get("caps_applied", [])}
                            for u, a in audits.items() if a.get("review_required") and u in scores][:5],
    }


def export_review_sample(match_scores: Dict, miss_scores: Dict, audits: Dict[str, Dict],
                         output_path: str, bands: Dict = DEFAULT_BANDS,
                         sample_size: int = 200, seed: int = 42) -> Dict:
    """
    Write a template for HUMAN labelling (Section 6.1). The sample is random within strata
    (source x score band), plus all flagged cases (opaque, trap words, review-required) as
    far as the size allows. A fixed seed keeps it reproducible.
    """
    rng = random.Random(seed)
    pool = []
    for source, scores in (("match", match_scores), ("miss", miss_scores)):
        for url, d in scores.items():
            a = audits.get(url, {})
            pool.append({"url": url, "source": source, "score": d["score"],
                         "band": band_of(d["score"], bands),
                         "is_opaque": a.get("is_opaque", False),
                         "has_trap": any(w in url.lower() for w in TRAP_WORDS),
                         "review_required": a.get("review_required", False)})

    flagged = [c for c in pool if c["review_required"] or c["has_trap"] or c["is_opaque"]]
    rest = [c for c in pool if not (c["review_required"] or c["has_trap"] or c["is_opaque"])]

    selected = rng.sample(flagged, min(len(flagged), sample_size // 2))

    strata: Dict[Tuple[str, str], List] = {}
    for c in rest:
        strata.setdefault((c["source"], c["band"]), []).append(c)
    per_stratum = max(1, (sample_size - len(selected)) // max(1, len(strata)))
    for key in sorted(strata):
        selected.extend(rng.sample(strata[key], min(per_stratum, len(strata[key]))))
    selected = selected[:sample_size]

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    fields = ["url", "source", "score", "is_opaque", "has_trap", "review_required", "human_label", "human_notes"]
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for c in selected:
            writer.writerow({**{k: c[k] for k in fields[:6]}, "human_label": "", "human_notes": ""})

    return {"sample_size": len(selected), "by_source": dict(Counter(c["source"] for c in selected)),
            "by_band": dict(Counter(c["band"] for c in selected)), "seed": seed}


def domain_variant_comparison(features: Dict, scorer, bands: Dict = DEFAULT_BANDS, top: int = 15) -> Dict:
    """
    Compare the embedding score of path-only text vs path-plus-domain text (Section 6.2).
    Opaque URLs with no path words are counted separately: they have no path-only text.
    """
    parser = scorer.parser
    pairs = []  # (url, path_only_text, with_domain_text)
    no_path = 0
    for url, f in features.items():
        path_text = " ".join(f.section_tokens + f.slug_tokens)
        if not path_text:
            no_path += 1
            continue
        with_domain = parser.text_template.format(
            section_tokens=" ".join(f.section_tokens), slug_tokens=" ".join(f.slug_tokens),
            domain_words=" ".join(f.domain_words))
        pairs.append((url, path_text, " ".join(with_domain.split())))

    if not pairs:
        return {"message": "No URLs with path words to compare", "no_path_words": no_path}

    scorer.embedding.precompute([t for _, a, b in pairs for t in (a, b)])
    diffs = []
    for url, path_text, with_domain in pairs:
        s_path = scorer.embedding.score(path_text)[0]
        s_dom = scorer.embedding.score(with_domain)[0]
        diffs.append({"url": url, "path_only": s_path, "path_plus_domain": s_dom, "diff": s_dom - s_path})

    abs_diff = [abs(d["diff"]) for d in diffs]
    band_changes = sum(1 for d in diffs if band_of(d["path_only"], bands) != band_of(d["path_plus_domain"], bands))
    return {
        "compared": len(diffs),
        "no_path_words_skipped": no_path,
        "mean_abs_diff": float(np.mean(abs_diff)),
        "mean_signed_diff": float(np.mean([d["diff"] for d in diffs])),
        "band_changes": band_changes,
        "largest_differences": sorted(diffs, key=lambda d: -abs(d["diff"]))[:top],
    }


def generate_evaluation_report(match_scores: Dict, miss_scores: Dict, audit_path: str,
                               crawl_report: Dict, output_dir: str,
                               bands: Optional[Dict] = None,
                               domain_comparison: Optional[Dict] = None,
                               runtimes: Optional[Dict] = None) -> Dict:
    """Generate and write the evaluation report."""
    bands = bands or DEFAULT_BANDS
    audits = load_audits(audit_path)
    report = {
        "distributions": score_distributions(match_scores, miss_scores, bands),
        "url_vs_content": url_vs_content_agreement(audits),
        "lexicon_vs_embedding": lexicon_embedding_agreement(audits),
        "path_only_vs_path_plus_domain": domain_comparison or {"message": "not computed"},
        "examples": handpicked_examples(match_scores, miss_scores, audits),
        "crawl_report": crawl_report,
        "runtimes_seconds": runtimes or {},
    }
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    with open(Path(output_dir) / "evaluation_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    return report


if __name__ == "__main__":
    print("Evaluation module - used by main.py after scoring")
