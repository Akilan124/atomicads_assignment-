"""
Task 1 recommendation engine - PART 2b: the engine.

`RecommendationEngine` puts the pieces together:

  * it loads every threshold from `config/campaign.yaml`
  * it provides the shared helpers (normalization, prefixes, granularity, score note)
  * it runs the four rules (inherited from `RecommendationRules`)
  * it removes duplicate and contradictory rows
  * it sorts and caps the output

The engine never downloads anything. It only reads what the earlier pipeline
steps already wrote.

The four parts of the engine:

    recommendation_data.py     - what we know about each URL (loading + metrics)
    recommendation_rules.py    - the four rules (ADD / EXPAND / REMOVE / REVIEW)
    recommendations.py         - this file: the engine that runs them
    recommendation_outputs.py  - writing and checking the output files
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Set, Tuple

from .recommendation_data import (
    CandidateMetrics,
    Recommendation,
    RecommendationInputs,
    UrlEvidence,
    calculate_candidate_metrics,
)
from .recommendation_rules import RecommendationRules

# Order used when sorting the output file (ADD first, REVIEW last).
ACTION_ORDER = {"ADD": 0, "EXPAND": 1, "REMOVE": 2, "REVIEW": 3}
LEVEL_ORDER = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}

# Every threshold the engine uses, with its default value.
# The `recommendations:` block in config/campaign.yaml overrides these.
DEFAULT_RULES: Dict[str, float] = {
    # score bands (also read from the `scoring:` block when not set here)
    "relevant_min": 70,                 # score >= this counts as relevant
    "review_min": 40,                   # score >= this (but < relevant) = needs a look
    # ADD
    "add_min_score": 70,                # a missed URL must reach this score to count
    "add_min_urls_per_section": 2,      # supporting URLs before a section is promoted
    "add_min_urls_per_domain": 3,       # supporting URLs before a whole site is promoted
    "add_min_domain_sections": 2,       # distinct top sections needed for a site entry
    "add_max_domain_not_relevant_pct": 40,   # cap on mixed-topic traffic under a site entry
    "add_min_section_relevant_pct": 60,      # a section needs mostly relevant pages
    "add_max_level_depth": 2,           # deepest path level considered (site/section/page)
    # EXPAND
    "expand_min_score": 70,
    "expand_min_urls": 2,
    "expand_min_shared_depth": 1,       # minimum path segments in the wider parent path
    # REMOVE
    "remove_min_urls": 3,               # measured URLs needed before removing
    "remove_min_negative_urls": 2,      # low-scoring URLs that count as repeated evidence
    "remove_min_not_relevant_pct": 60,
    "remove_max_relevant_pct": 40,
    "remove_min_negative_evidence_pct": 50,  # excluded-topic evidence among low-scoring URLs
    "remove_max_opaque_pct": 40,            # opaque URLs are never proof of irrelevance
    # REVIEW
    "review_min_urls": 1,
    "review_max_rows": 40,
    # evidence signals read from the audit trail
    "positive_margin_min": 0.05,        # embedding margin above which a positive signal counts
    "negative_semantic_max": 10,        # semantic score at/below which a URL is far from every topic
    # confidence levels (evidence strength, not relevance)
    "level_high_min_urls": 3,
    "level_high_min_sampled": 50,
    "level_high_min_pct": 80,
    "level_medium_min_urls": 2,
    # output limits
    "max_rows": 120,
    "top_n_in_report": 15,
}


class RecommendationEngine(RecommendationRules):
    """Rule-based, deterministic recommendation builder."""

    def __init__(self, config: Dict, matcher, inputs: RecommendationInputs):
        self.config = config
        self.matcher = matcher
        self.inputs = inputs

        # ---- load every threshold from the config ---------------------------------
        scoring = config.get("scoring", {}) or {}
        rec = config.get("recommendations", {}) or {}
        self.rules: Dict[str, float] = dict(DEFAULT_RULES)
        self.rules["relevant_min"] = scoring.get("relevant_min", self.rules["relevant_min"])
        self.rules["review_min"] = scoring.get("review_min", self.rules["review_min"])
        self.rules.update(rec)

        # Bookkeeping for the report and for lookups.
        self._metrics: Dict[str, CandidateMetrics] = {}
        self._supporting: Dict[str, List[str]] = {}
        # How many widening candidates were found before the rules ran (for the report).
        self.expand_candidates_found = 0

    # ----------------------------------------------------------------------------------
    # Shared helpers (used by every rule)
    # ----------------------------------------------------------------------------------
    def normalize(self, url: str) -> str:
        """Use the project's own normalization so targets and URLs stay comparable."""
        return self.matcher.normalize(url)

    def _prefixes(self, normalized_url: str) -> List[str]:
        """Slash-boundary prefixes, deepest first. `a.com/b/c` -> a.com/b/c, a.com/b, a.com."""
        parts = normalized_url.split("/")
        return ["/".join(parts[:i]) for i in range(len(parts), 0, -1)]

    def _depth(self, normalized: str) -> int:
        """0 = whole domain, 1 = top section, 2+ = deeper path."""
        return len(normalized.split("/")) - 1

    def _granularity(self, target: str) -> str:
        """site | section | page - the shape of the target entry itself."""
        depth = self._depth(self.normalize(target))
        if depth == 0:
            return "site"
        if depth == 1:
            return "section"
        return "page"

    def _is_covered(self, candidate: str) -> bool:
        """True when the current target list already covers this path."""
        return self.matcher.match(candidate).matched

    def _score_note(self, m: CandidateMetrics) -> str:
        """One sentence describing how the row's score was combined, and any fallback."""
        note = (f"traffic-weighted relevance {m.weighted_mean_score:.0f} "
                f"(mean {m.mean_score:.0f})")
        if m.weight_fallback:
            note += "; no usable sampled_count, unweighted mean used"
        elif m.unweighted_count:
            note += (f"; {m.unweighted_count} URL(s) without a usable sampled_count "
                     f"carry no traffic weight")
        return note

    def _metrics_for(self, target: str, urls: Sequence[UrlEvidence]) -> CandidateMetrics:
        """Measure a group of URLs and remember the result (used by the report)."""
        m = calculate_candidate_metrics(target, urls,
                                        int(self.rules["relevant_min"]),
                                        int(self.rules["review_min"]))
        self._metrics[target] = m
        self._supporting[target] = [u.url for u in urls]
        return m

    # ----------------------------------------------------------------------------------
    # LEVEL - confidence in the recommendation, not the relevance score
    # ----------------------------------------------------------------------------------
    def _level_for(self, m: CandidateMetrics, positive: bool) -> str:
        """
        HIGH   - enough URLs, consistent evidence, meaningful traffic, little ambiguity
        MEDIUM - several observations, generally consistent, some crawl gaps
        LOW    - few observations, URL-only evidence, conflicting or missing content
        """
        if (m.url_count >= self.rules["level_high_min_urls"]
                and m.sampled_count >= self.rules["level_high_min_sampled"]):
            consistency = m.pct_relevant if positive else m.pct_not_relevant
            if consistency >= self.rules["level_high_min_pct"] and m.evidence_coverage >= 50:
                return "HIGH"
        if m.url_count >= self.rules["level_medium_min_urls"]:
            return "MEDIUM"
        return "LOW"

    # ----------------------------------------------------------------------------------
    # Put it all together
    # ----------------------------------------------------------------------------------
    def generate_recommendations(self) -> List[Recommendation]:
        """Run every discovery step and resolve duplicates and contradictions."""
        adds = self.discover_add_candidates()
        expands = self.discover_expand_candidates()
        removes, target_reviews, preserve_adds = self.evaluate_existing_targets()
        miss_reviews = self.discover_review_candidates()

        recs = adds + expands + removes + target_reviews + miss_reviews + preserve_adds
        recs = self._resolve_conflicts(recs)
        recs = self._dedupe(recs)
        recs = self._cap(recs)
        recs.sort(key=lambda r: (ACTION_ORDER[r.action], LEVEL_ORDER[r.level],
                                  -r.score, -r.sampled_count, r.target))
        return recs

    def _resolve_conflicts(self, recs: List[Recommendation]) -> List[Recommendation]:
        """
        Remove contradictory or redundant recommendations.

        * a target cannot be both ADDed and REMOVEd -> keep REMOVE, drop the ADD
        * a broad domain ADD is dropped when narrower section ADDs cover it
        * an ADD that is an ancestor of a REMOVE is dropped (the narrow removal wins)
        * an EXPAND is dropped when the same target, or one of its ancestors or
          descendants, is being REMOVEd (the removal supersedes the widening)
        * an ADD never repeats an existing target (that case is an EXPAND)
        """
        by_target: Dict[str, Dict[str, Recommendation]] = {}
        for r in recs:
            by_target.setdefault(r.target, {})[r.action] = r

        drop: Set[Tuple[str, str]] = set()

        for target, actions in by_target.items():
            if "ADD" in actions and "REMOVE" in actions:
                drop.add((target, "ADD"))          # REMOVE wins, it is the stronger claim
            if "ADD" in actions and "EXPAND" in actions:
                drop.add((target, "EXPAND"))       # one action per target

        # Broad domain ADD vs narrower section ADD under the same domain.
        add_targets = [r.target for r in recs if r.action == "ADD"]
        for broad in add_targets:
            if "/" not in broad:
                continue
            for narrow in add_targets:
                if narrow != broad and narrow.startswith(broad + "/"):
                    drop.add((broad, "ADD"))       # keep the narrower, safer entries

        # An ADD that contains a target we are removing is redundant: the removal
        # already changes what that subtree captures.
        remove_targets = [r.target for r in recs if r.action == "REMOVE"]
        for r in recs:
            if r.action != "ADD":
                continue
            for removed in remove_targets:
                if r.target != removed and r.target.startswith(removed + "/"):
                    continue                       # narrower ADD: this is the paired entry
                if r.target != removed and removed.startswith(r.target + "/"):
                    drop.add((r.target, "ADD"))     # broader ADD: the narrow removal wins

        # EXPAND vs REMOVE on overlapping paths.
        for r in recs:
            if r.action != "EXPAND":
                continue
            for removed in remove_targets:
                if (r.target == removed
                        or r.target.startswith(removed + "/")
                        or removed.startswith(r.target + "/")):
                    drop.add((r.target, "EXPAND"))

        # An ADD target must not be an existing target either (that case is an EXPAND).
        existing_norm = {self.normalize(t) for t in self.inputs.target_list}
        for r in recs:
            if r.action == "ADD" and r.target in existing_norm:
                drop.add((r.target, "ADD"))

        return [r for r in recs if (r.target, r.action) not in drop]

    def _dedupe(self, recs: List[Recommendation]) -> List[Recommendation]:
        """Keep the strongest row per (target, action); merge supporting URLs."""
        best: Dict[Tuple[str, str], Recommendation] = {}
        for r in recs:
            key = (r.target, r.action)
            if key not in best:
                best[key] = r
                continue
            current = best[key]
            # Prefer the row with more supporting URLs, then higher score.
            if (r.url_count, r.score, r.sampled_count) > (current.url_count, current.score,
                                                          current.sampled_count):
                best[key] = r
            else:
                current.supporting_urls = sorted(set(current.supporting_urls)
                                                 | set(r.supporting_urls))
        return list(best.values())

    def _cap(self, recs: List[Recommendation]) -> List[Recommendation]:
        """Keep the output concise: cap total rows and REVIEW rows."""
        reviews = [r for r in recs if r.action == "REVIEW"]
        others = [r for r in recs if r.action != "REVIEW"]
        if len(reviews) > self.rules["review_max_rows"]:
            reviews.sort(key=lambda r: (-r.sampled_count, -r.score, r.target))
            reviews = reviews[:int(self.rules["review_max_rows"])]
        combined = others + reviews
        if len(combined) > self.rules["max_rows"]:
            combined.sort(key=lambda r: (ACTION_ORDER[r.action], LEVEL_ORDER[r.level],
                                         -r.score, -r.sampled_count, r.target))
            combined = combined[:int(self.rules["max_rows"])]
        return combined

    # ----------------------------------------------------------------------------------
    # Lookups used by the report writer
    # ----------------------------------------------------------------------------------
    def metrics_for(self, target: str) -> Optional[CandidateMetrics]:
        return self._metrics.get(target)

    def supporting_urls(self, target: str) -> List[str]:
        return list(self._supporting.get(target, []))
