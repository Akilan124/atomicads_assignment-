"""
Task 1 recommendation engine - PART 1: the facts.

This file answers one question only: **"what do we know about each input URL?"**

It joins three things that already exist on disk:

    data/match_log.csv, data/miss_log.csv  -> sampled_count (traffic volume)
    outputs/scored_matches.csv,
    outputs/scored_misses.csv              -> relevance score (0-100)
    outputs/audit.jsonl                    -> crawl status, matched phrases, embedding margin

Rules that never change here:
  * nothing is invented - a URL with no traffic value keeps "no traffic value"
  * nothing is downloaded - this file only reads files that already exist
  * a crawl failure is NOT proof of irrelevance (see `UrlEvidence.informative`)

The other two parts of the engine:
    recommendations.py       - the rules (ADD / EXPAND / REMOVE / REVIEW)
    recommendation_outputs.py - writing and checking the output files
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

# --------------------------------------------------------------------------------------
# The output contract required by the assignment (exact names, exact order).
# --------------------------------------------------------------------------------------
RECOMMENDATION_COLUMNS = [
    "target", "action", "level", "score", "url_count", "sampled_count", "reason",
]
VALID_ACTIONS = ("ADD", "EXPAND", "REMOVE", "REVIEW")
VALID_LEVELS = ("HIGH", "MEDIUM", "LOW")


# --------------------------------------------------------------------------------------
# One URL = one UrlEvidence record
# --------------------------------------------------------------------------------------
@dataclass
class UrlEvidence:
    """Everything the engine knows about a single URL."""

    url: str
    score: int                                  # relevance score, 0-100
    scored_from: str                            # "url" | "crawl" | "crawl_failed"
    sampled_count: Optional[int]                # traffic as supplied; None = not supplied
    matched_target: Optional[str] = None       # target-list entry that grabbed this URL
    crawl_status: str = "not_candidate"         # success | fetch_failed | insufficient_content | ...
    review_required: bool = False               # the scorer saw conflicting signals
    is_opaque: bool = False                     # URL text says almost nothing
    lexical_score: int = 0                      # score from URL words only
    margin: Optional[float] = None              # embedding margin (positive - negative)
    semantic_score: Optional[float] = None      # embedding similarity to the best prototype
    closest_neg_prototype: str = ""             # excluded topic the URL leaned towards
    caps_applied: List[str] = field(default_factory=list)
    positive_phrases: List[str] = field(default_factory=list)
    negative_phrases: List[str] = field(default_factory=list)

    # Thresholds used by the properties below (copied from the config at load time).
    positive_margin_min: float = 0.05
    negative_semantic_max: float = 10.0

    # -- traffic ------------------------------------------------------------------------
    @property
    def weight(self) -> float:
        """Traffic weight for the weighted mean. 0 means "no usable traffic value"."""
        if self.sampled_count is None or self.sampled_count < 0:
            return 0.0
        return float(self.sampled_count)

    # -- crawl --------------------------------------------------------------------------
    @property
    def crawl_attempted(self) -> bool:
        """True when a crawl was tried (successfully or not)."""
        return self.crawl_status in ("success", "fetch_failed", "insufficient_content")

    @property
    def crawled_successfully(self) -> bool:
        """True when the page was really fetched and gave usable text."""
        return self.crawl_status == "success"

    @property
    def informative(self) -> bool:
        """
        Can this URL be used as proof that a target is irrelevant?

        Only URLs whose text we could actually read count:
          * scored from the URL itself and the URL was not opaque, or
          * scored from fetched page content.

        A failed crawl, insufficient content and an opaque URL never prove irrelevance.
        """
        return (not self.is_opaque) and self.scored_from in ("url", "crawl")

    # -- topic signals ------------------------------------------------------------------
    @property
    def has_positive_evidence(self) -> bool:
        """A positive phrase matched, or the URL text produced any lexical score."""
        return bool(self.positive_phrases) or self.lexical_score > 0

    @property
    def has_positive_prototype(self) -> bool:
        """The embedding clearly leaned to a relevant topic (outside the contradiction band)."""
        return isinstance(self.margin, (int, float)) and self.margin > self.positive_margin_min

    @property
    def positive_signal(self) -> bool:
        """Any weak sign the page is on-topic."""
        return self.has_positive_evidence or self.has_positive_prototype

    @property
    def excluded_topic_evidence(self) -> bool:
        """Strong sign the page is about an excluded topic."""
        if self.negative_phrases:
            return True
        if any("strong_negative_cap" in cap for cap in self.caps_applied):
            return True
        if isinstance(self.margin, (int, float)) and self.margin < 0:
            return True
        if (isinstance(self.semantic_score, (int, float))
                and self.semantic_score <= self.negative_semantic_max
                and self.closest_neg_prototype):
            return True
        return False


# --------------------------------------------------------------------------------------
# One candidate target = one CandidateMetrics record
# --------------------------------------------------------------------------------------
@dataclass
class CandidateMetrics:
    """The numbers the rules use to judge one target."""

    target: str
    urls: List[UrlEvidence] = field(default_factory=list)
    url_count: int = 0
    sampled_count: int = 0
    mean_score: float = 0.0
    weighted_mean_score: float = 0.0
    weight_fallback: bool = False          # True when the plain mean was used instead
    unweighted_count: int = 0              # URLs with no usable sampled_count
    pct_relevant: float = 0.0
    pct_not_relevant: float = 0.0
    crawl_attempted: int = 0
    crawl_success: int = 0
    evidence_coverage: float = 0.0         # share of URLs scored from fetched content
    urls_with_negative_evidence: int = 0
    urls_with_positive_evidence: int = 0
    urls_review_required: int = 0
    # The same counts, but only over URLs that may prove irrelevance
    # (failed crawls and opaque URLs are left out).
    eligible_count: int = 0
    eligible_not_relevant: int = 0
    eligible_relevant: int = 0
    eligible_pct_not_relevant: float = 0.0
    eligible_pct_relevant: float = 0.0
    eligible_negative_topic: int = 0       # eligible low URLs that point at an excluded topic


# --------------------------------------------------------------------------------------
# One output row
# --------------------------------------------------------------------------------------
@dataclass
class Recommendation:
    """One line of `recommendations.csv` (plus the URLs that back it up)."""

    target: str
    action: str
    level: str
    score: int
    url_count: int
    sampled_count: int
    reason: str
    supporting_urls: List[str] = field(default_factory=list)

    def to_row(self) -> Dict:
        """The exact dict the CSV writer needs."""
        return {
            "target": self.target,
            "action": self.action,
            "level": self.level,
            "score": self.score,
            "url_count": self.url_count,
            "sampled_count": self.sampled_count,
            "reason": self.reason,
        }


# --------------------------------------------------------------------------------------
# Everything the engine reads, already joined on the URL
# --------------------------------------------------------------------------------------
@dataclass
class RecommendationInputs:
    """The joined input data."""

    match_urls: List[UrlEvidence] = field(default_factory=list)
    miss_urls: List[UrlEvidence] = field(default_factory=list)
    target_list: List[str] = field(default_factory=list)
    all_urls: Dict[str, UrlEvidence] = field(default_factory=dict)

    @property
    def match_by_target(self) -> Dict[str, List[UrlEvidence]]:
        """Matched URLs grouped by the target-list entry that captured them."""
        groups: Dict[str, List[UrlEvidence]] = {}
        for evidence in self.match_urls:
            if evidence.matched_target:
                groups.setdefault(evidence.matched_target, []).append(evidence)
        return groups


# --------------------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------------------
def _read_csv(path) -> List[Dict]:
    """Read a CSV file into a list of dicts."""
    with open(path, "r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _parse_sampled_count(raw) -> Optional[int]:
    """
    Read a sampled_count value.

    Returns None when the value is missing or unusable - we never guess traffic.
    """
    if raw is None:
        return None
    raw = str(raw).strip()
    if not raw:
        return None
    try:
        value = int(float(raw))
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def _load_traffic(data_dir: Path) -> Dict[str, int]:
    """Traffic comes only from the original input logs."""
    traffic: Dict[str, int] = {}
    for name in ("match_log.csv", "miss_log.csv"):
        path = data_dir / name
        if not path.exists():
            continue
        for row in _read_csv(path):
            url = (row.get("url") or "").strip()
            count = _parse_sampled_count(row.get("sampled_count"))
            if url and count is not None:
                traffic[url] = count
    return traffic


def _load_audits(output_dir: Path) -> Dict[str, Dict]:
    """Read outputs/audit.jsonl (first line is metadata) into {url: audit}."""
    path = output_dir / "audit.jsonl"
    if not path.exists():
        return {}
    from evaluation import load_audits          # reuse the existing reader
    try:
        return load_audits(str(path))
    except (OSError, ValueError):
        return {}


def _split_phrases(audit: Dict, negative_phrases: set) -> Tuple[List[str], List[str]]:
    """
    Split the audit's matched phrases into positive and negative ones.

    The audit already marks a phrase with `is_negative`; the extra set is only a
    fallback for older audit files.
    """
    positive, negative = [], []
    for match in audit.get("matched_phrases") or []:
        phrase = (match.get("phrase") or "").strip()
        if not phrase:
            continue
        is_negative = bool(match.get("is_negative")) or phrase.lower() in negative_phrases
        (negative if is_negative else positive).append(phrase)
    return positive, negative


def _make_evidence(url: str, row: Dict, audit: Dict, traffic: Dict[str, int],
                   positive_margin_min: float, negative_semantic_max: float,
                   negative_phrases: set) -> UrlEvidence:
    """Turn one scored row + its audit entry into one evidence record."""
    try:
        score = int(float(row.get("score", 0)))
    except (TypeError, ValueError):
        score = 0

    positive, negative = _split_phrases(audit, negative_phrases)
    return UrlEvidence(
        url=url,
        score=score,
        scored_from=(row.get("scored_from") or "url").strip(),
        sampled_count=traffic.get(url),
        matched_target=(row.get("matched_target") or "").strip() or None,
        crawl_status=(audit.get("crawl_status") or "not_candidate"),
        review_required=bool(audit.get("review_required")),
        is_opaque=bool(audit.get("is_opaque")),
        lexical_score=int(audit.get("lexical_score") or 0),
        margin=audit.get("margin"),
        semantic_score=audit.get("semantic_score"),
        closest_neg_prototype=audit.get("closest_neg_prototype") or "",
        caps_applied=list(audit.get("caps_applied") or []),
        positive_phrases=positive,
        negative_phrases=negative,
        positive_margin_min=positive_margin_min,
        negative_semantic_max=negative_semantic_max,
    )


def load_recommendation_inputs(data_dir: str, output_dir: str,
                               negative_phrases: Optional[set] = None,
                               positive_margin_min: float = 0.05,
                               negative_semantic_max: float = 10.0) -> RecommendationInputs:
    """
    Load and join everything the engine needs.

    Args:
        data_dir: folder with target_list.csv, match_log.csv, miss_log.csv
        output_dir: folder with scored_matches.csv, scored_misses.csv, audit.jsonl
        negative_phrases: optional fallback list of negative phrases (lowercase)
        positive_margin_min: embedding margin above which a positive signal counts
        negative_semantic_max: semantic score at/below which a URL is far from every topic
    """
    data_path = Path(data_dir)
    output_path = Path(output_dir)
    negative_phrases = {str(p).lower() for p in (negative_phrases or set())}

    traffic = _load_traffic(data_path)
    audits = _load_audits(output_path)

    def build_rows(scored_path: Path) -> List[UrlEvidence]:
        rows: List[UrlEvidence] = []
        if not scored_path.exists():
            return rows
        for row in _read_csv(scored_path):
            url = (row.get("url") or "").strip()
            if not url:
                continue
            audit = audits.get(url, {})
            evidence = _make_evidence(url, row, audit, traffic,
                                      positive_margin_min, negative_semantic_max,
                                      negative_phrases)
            rows.append(evidence)
        return rows

    match_urls = build_rows(output_path / "scored_matches.csv")
    miss_urls = build_rows(output_path / "scored_misses.csv")

    target_list: List[str] = []
    target_path = data_path / "target_list.csv"
    if target_path.exists():
        for row in _read_csv(target_path):
            target = (row.get("target") or "").strip()
            if target:
                target_list.append(target)

    all_urls = {evidence.url: evidence for evidence in match_urls + miss_urls}
    return RecommendationInputs(match_urls=match_urls, miss_urls=miss_urls,
                                target_list=target_list, all_urls=all_urls)


# --------------------------------------------------------------------------------------
# Measuring a group of URLs
# --------------------------------------------------------------------------------------
def calculate_candidate_metrics(target: str, urls: Sequence[UrlEvidence],
                                relevant_min: int, review_min: int) -> CandidateMetrics:
    """
    Aggregate the evidence behind one candidate target.

    The score is the traffic-weighted mean:

        Sw = sum(s_i * w_i) / sum(w_i)
        s_i = relevance score of URL i
        w_i = the supplied sampled_count of URL i   (never multiplied)

    If no URL carries a usable traffic value the weighted mean is undefined, so the
    plain mean is used instead and `weight_fallback` records that.
    """
    metrics = CandidateMetrics(target=target, urls=list(urls))
    metrics.url_count = len(urls)
    if not urls:
        return metrics

    scores = [u.score for u in urls]
    weights = [u.weight for u in urls]
    total_weight = sum(weights)

    metrics.mean_score = round(sum(scores) / len(scores), 2)
    metrics.unweighted_count = sum(1 for w in weights if w == 0.0)
    if total_weight > 0:
        metrics.weighted_mean_score = round(
            sum(s * w for s, w in zip(scores, weights)) / total_weight, 2)
        metrics.weight_fallback = False
    else:
        metrics.weighted_mean_score = metrics.mean_score
        metrics.weight_fallback = True

    metrics.sampled_count = sum(int(u.sampled_count) for u in urls if u.sampled_count is not None)
    metrics.pct_relevant = round(100.0 * sum(1 for s in scores if s >= relevant_min) / metrics.url_count, 1)
    metrics.pct_not_relevant = round(100.0 * sum(1 for s in scores if s < review_min) / metrics.url_count, 1)

    metrics.crawl_attempted = sum(1 for u in urls if u.crawl_attempted)
    metrics.crawl_success = sum(1 for u in urls if u.crawled_successfully)
    metrics.evidence_coverage = round(100.0 * metrics.crawl_success / metrics.url_count, 1)
    metrics.urls_with_negative_evidence = sum(1 for u in urls if u.excluded_topic_evidence)
    metrics.urls_with_positive_evidence = sum(1 for u in urls if u.has_positive_evidence)
    metrics.urls_review_required = sum(1 for u in urls if u.review_required)

    # The same counts over URLs that are allowed to prove irrelevance.
    eligible = [u for u in urls if u.informative]
    metrics.eligible_count = len(eligible)
    if eligible:
        metrics.eligible_not_relevant = sum(1 for u in eligible if u.score < review_min)
        metrics.eligible_relevant = sum(1 for u in eligible if u.score >= relevant_min)
        metrics.eligible_pct_not_relevant = round(
            100.0 * metrics.eligible_not_relevant / metrics.eligible_count, 1)
        metrics.eligible_pct_relevant = round(
            100.0 * metrics.eligible_relevant / metrics.eligible_count, 1)
        metrics.eligible_negative_topic = sum(
            1 for u in eligible if u.score < review_min and u.excluded_topic_evidence)

    return metrics
