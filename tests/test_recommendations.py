"""
Unit tests for the recommendation engine.

All fixtures are synthetic: no network access, no dependency on the assignment
data. Every test builds a tiny project (target list + match/miss logs + scored
CSVs + audit trail) and runs the engine over it.

Run just this file:
    python -m pytest tests/test_recommendations.py -v
"""
import csv
import json
import os

import pytest

from matcher import TargetMatcher
from legacy.recommendation_data import (
    RECOMMENDATION_COLUMNS,
    UrlEvidence,
    calculate_candidate_metrics,
    load_recommendation_inputs,
)
from legacy.recommendation_outputs import validate_recommendations, write_recommendations_csv
from legacy.recommendations import RecommendationEngine


# --------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------
TEST_CONFIG = {
    "scoring": {"relevant_min": 70, "review_min": 40},
    "recommendations": {
        "relevant_min": 70,
        "review_min": 40,
        "add_min_score": 70,
        "add_min_urls_per_section": 2,
        "add_min_urls_per_domain": 3,
        "add_min_domain_sections": 2,
        "add_max_domain_not_relevant_pct": 40,
        "add_min_section_relevant_pct": 60,
        "add_max_level_depth": 2,
        "expand_min_score": 70,
        "expand_min_urls": 2,
        "expand_min_shared_depth": 1,
        "remove_min_urls": 3,
        "remove_min_negative_urls": 2,
        "remove_min_not_relevant_pct": 60,
        "remove_max_relevant_pct": 40,
        "remove_min_negative_evidence_pct": 50,
        "remove_max_opaque_pct": 40,
        "review_min_urls": 1,
        "review_max_rows": 50,
        "positive_margin_min": 0.05,
        "negative_semantic_max": 10,
        "level_high_min_urls": 3,
        "level_high_min_sampled": 50,
        "level_high_min_pct": 80,
        "level_medium_min_urls": 2,
        "max_rows": 200,
        "top_n_in_report": 15,
    },
}


def _write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for row in rows:
            writer.writerow(row)


def build_project(tmp_path, targets, match_rows, miss_rows):
    """Create a synthetic project and return (data_dir, output_dir).

    Each row is a dict:
        url, sampled_count, score, scored_from, matched_target, and optional
        audit flags: crawl_status, review_required, margin, semantic_score,
        lexical_score, caps_applied, is_opaque.
    """
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "outputs"
    data_dir.mkdir()
    output_dir.mkdir()

    _write_csv(data_dir / "target_list.csv", ["target"], [(t,) for t in targets])
    _write_csv(data_dir / "match_log.csv", ["url", "sampled_count"],
               [(r["url"], r["sampled_count"]) for r in match_rows])
    _write_csv(data_dir / "miss_log.csv", ["url", "sampled_count"],
               [(r["url"], r["sampled_count"]) for r in miss_rows])

    scored_match_rows = []
    for r in match_rows:
        scored_match_rows.append((r["url"], r["score"], r.get("scored_from", "url"),
                                  r.get("reason", "test"), r.get("matched_target", "")))
    _write_csv(output_dir / "scored_matches.csv",
               ["url", "score", "scored_from", "reason", "matched_target"], scored_match_rows)

    scored_miss_rows = []
    for r in miss_rows:
        scored_miss_rows.append((r["url"], r["score"], r.get("scored_from", "url"),
                                 r.get("reason", "test")))
    _write_csv(output_dir / "scored_misses.csv",
               ["url", "score", "scored_from", "reason"], scored_miss_rows)

    audits = [r for r in (match_rows + miss_rows) if r.get("audit", True)]
    with open(output_dir / "audit.jsonl", "w", encoding="utf-8") as f:
        f.write(json.dumps({"total_urls": len(audits)}) + "\n")
        for r in audits:
            audit = {
                "url": r["url"],
                "lexical_score": 0,
                "semantic_score": 0,
                "margin": 0.0,
                "matched_phrases": [],
                "caps_applied": [],
                "review_required": False,
                "crawl_status": "not_candidate",
                "is_opaque": False,
                "closest_pos_prototype": "positive topic",
                "closest_neg_prototype": "excluded topic",
            }
            audit.update(r.get("audit", {}) or {})
            audit["url"] = r["url"]
            f.write(json.dumps(audit) + "\n")

    return str(data_dir), str(output_dir)


def run_engine(data_dir, output_dir, config=None):
    """Load inputs and build recommendations for a synthetic project."""
    config = config or TEST_CONFIG
    matcher = TargetMatcher(os.path.join(data_dir, "target_list.csv"))
    inputs = load_recommendation_inputs(
        data_dir, output_dir,
        negative_phrases=set(),
        positive_margin_min=config["recommendations"]["positive_margin_min"],
        negative_semantic_max=config["recommendations"]["negative_semantic_max"],
    )
    engine = RecommendationEngine(config, matcher, inputs)
    return engine, engine.generate_recommendations()


def actions(recs):
    return {(r.action, r.target) for r in recs}


def find(recs, target, action=None):
    for r in recs:
        if r.target == target and (action is None or r.action == action):
            return r
    return None


def positive_audit():
    return {"semantic_score": 90, "margin": 0.3, "lexical_score": 60,
            "matched_phrases": [{"phrase": "new construction", "weight": 60, "tier": "strong"}]}


def excluded_audit():
    return {"semantic_score": 0, "margin": -0.3, "lexical_score": 0,
            "caps_applied": ["strong_negative_cap_25"]}


# --------------------------------------------------------------------------------------
# Weighted mean and traffic handling
# --------------------------------------------------------------------------------------
class TestWeightedMean:
    def test_weighted_mean_matches_formula(self, tmp_path):
        """S_w = sum(s_i * w_i) / sum(w_i) with w_i = sampled_count."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["news.example.com"],
            match_rows=[{"url": "news.example.com/a", "sampled_count": 100,
                         "score": 80, "matched_target": "news.example.com",
                         "audit": positive_audit()},
                        {"url": "news.example.com/b", "sampled_count": 50,
                         "score": 20, "matched_target": "news.example.com",
                         "audit": {"semantic_score": 20, "margin": -0.2,
                                   "caps_applied": ["strong_negative_cap_25"]}}],
            miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        review = find(recs, "news.example.com", "REVIEW")
        assert review is not None
        # (80*100 + 20*50) / 150 = 60
        assert review.score == 60
        assert review.url_count == 2

    def test_missing_sampled_count_falls_back_to_plain_mean(self, tmp_path):
        """No usable traffic value -> plain mean, and the reason says so."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["news.example.com"],
            match_rows=[{"url": "news.example.com/a", "sampled_count": "",
                         "score": 80, "matched_target": "news.example.com",
                         "audit": positive_audit()},
                        {"url": "news.example.com/b", "sampled_count": "",
                         "score": 20, "matched_target": "news.example.com",
                         "audit": {"semantic_score": 20, "margin": -0.2,
                                   "caps_applied": ["strong_negative_cap_25"]}}],
            miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        review = find(recs, "news.example.com", "REVIEW")
        assert review is not None
        assert review.score == 50            # (80 + 20) / 2
        assert "unweighted mean used" in review.reason

    def test_invalid_sampled_count_falls_back(self, tmp_path):
        """A URL without a usable sampled_count carries no traffic weight."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["news.example.com"],
            match_rows=[{"url": "news.example.com/a", "sampled_count": "not-a-number",
                         "score": 80, "matched_target": "news.example.com",
                         "audit": positive_audit()},
                        {"url": "news.example.com/b", "sampled_count": 20,
                         "score": 20, "matched_target": "news.example.com",
                         "audit": {"semantic_score": 20, "margin": -0.2,
                                   "caps_applied": ["strong_negative_cap_25"]}}],
            miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        review = find(recs, "news.example.com", "REVIEW")
        # only URL b has a usable weight (20): (20*20) / 20 = 20
        assert review is not None
        assert review.score == 20
        assert review.sampled_count == 20
        assert "carry no traffic weight" in review.reason

    def test_sampled_count_is_never_multiplied_by_ten(self, tmp_path):
        """sampled_count is reported as supplied, never scaled."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["news.example.com"],
            match_rows=[{"url": "news.example.com/a", "sampled_count": 7,
                         "score": 80, "matched_target": "news.example.com",
                         "audit": positive_audit()},
                        {"url": "news.example.com/b", "sampled_count": 3,
                         "score": 20, "matched_target": "news.example.com",
                         "audit": {"semantic_score": 20, "margin": -0.2,
                                   "caps_applied": ["strong_negative_cap_25"]}}],
            miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        review = find(recs, "news.example.com", "REVIEW")
        assert review is not None
        assert review.sampled_count == 10
        assert review.sampled_count != 100

    def test_sampled_count_is_summed_over_its_urls(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["news.example.com"],
            match_rows=[{"url": "news.example.com/a", "sampled_count": 11,
                         "score": 80, "matched_target": "news.example.com",
                         "audit": positive_audit()},
                        {"url": "news.example.com/b", "sampled_count": 29,
                         "score": 20, "matched_target": "news.example.com",
                         "audit": {"semantic_score": 20, "margin": -0.2,
                                   "caps_applied": ["strong_negative_cap_25"]}}],
            miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        review = find(recs, "news.example.com", "REVIEW")
        assert review is not None
        assert review.sampled_count == 40
        assert review.url_count == 2


# --------------------------------------------------------------------------------------
# ADD
# --------------------------------------------------------------------------------------
class TestAdd:
    def test_add_section_when_relevant_urls_share_a_section(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["other.com"],
            match_rows=[],
            miss_rows=[
                {"url": "newsite.com/guides/first-home", "sampled_count": 40,
                 "score": 85, "audit": positive_audit()},
                {"url": "newsite.com/guides/mortgage-basics", "sampled_count": 35,
                 "score": 80, "audit": positive_audit()},
            ])
        engine, recs = run_engine(data_dir, output_dir)
        add = find(recs, "newsite.com/guides")
        assert add is not None and add.action == "ADD"
        assert add.url_count == 2
        assert add.sampled_count == 75
        assert add.score == 83  # (85*40 + 80*35) / 75

    def test_add_page_when_only_one_relevant_url(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["other.com"],
            match_rows=[],
            miss_rows=[{"url": "newsite.com/guides/first-home", "sampled_count": 40,
                        "score": 85, "audit": positive_audit()}])
        engine, recs = run_engine(data_dir, output_dir)
        add = find(recs, "newsite.com/guides/first-home")
        assert add is not None and add.action == "ADD"
        assert add.url_count == 1

    def test_add_site_when_no_section_can_be_justified(self, tmp_path):
        """Three relevant pages in three different sections: the site entry is the
        narrowest level with enough support, so it is proposed."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["other.com"],
            match_rows=[],
            miss_rows=[
                {"url": "newsite.com/buy/first-home", "sampled_count": 40, "score": 85,
                 "audit": positive_audit()},
                {"url": "newsite.com/guides/mortgage", "sampled_count": 30, "score": 78,
                 "audit": positive_audit()},
                {"url": "newsite.com/floorplans/open-plan", "sampled_count": 20, "score": 75,
                 "audit": positive_audit()},
            ])
        engine, recs = run_engine(data_dir, output_dir)
        add = find(recs, "newsite.com")
        assert add is not None and add.action == "ADD"
        assert add.url_count == 3

    def test_sections_are_preferred_over_the_whole_site(self, tmp_path):
        """When a section entry can be justified, the site entry is not proposed."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["other.com"],
            match_rows=[],
            miss_rows=[
                {"url": "newsite.com/guides/first-home", "sampled_count": 40, "score": 85,
                 "audit": positive_audit()},
                {"url": "newsite.com/guides/mortgage", "sampled_count": 30, "score": 78,
                 "audit": positive_audit()},
                {"url": "newsite.com/floorplans/open-plan", "sampled_count": 20, "score": 75,
                 "audit": positive_audit()},
            ])
        engine, recs = run_engine(data_dir, output_dir)
        assert find(recs, "newsite.com") is None
        section = find(recs, "newsite.com/guides")
        assert section is not None and section.action == "ADD"

    def test_no_add_when_section_is_mixed_with_irrelevant_pages(self, tmp_path):
        """A section whose pages are mostly irrelevant is not promoted; pages are added."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["other.com"],
            match_rows=[],
            miss_rows=[
                {"url": "newsite.com/guides/first-home", "sampled_count": 40, "score": 85,
                 "audit": positive_audit()},
                {"url": "newsite.com/guides/recipe-of-the-week", "sampled_count": 30, "score": 5,
                 "audit": excluded_audit()},
                {"url": "newsite.com/guides/celebrity-gossip", "sampled_count": 30, "score": 5,
                 "audit": excluded_audit()},
            ])
        engine, recs = run_engine(data_dir, output_dir)
        assert find(recs, "newsite.com/guides") is None
        page = find(recs, "newsite.com/guides/first-home")
        assert page is not None and page.action == "ADD"

    def test_no_add_for_an_already_covered_target(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["newsite.com/guides"],
            match_rows=[],
            miss_rows=[{"url": "newsite.com/guides/first-home", "sampled_count": 40,
                        "score": 85, "audit": positive_audit()},
                       {"url": "newsite.com/guides/mortgage", "sampled_count": 40,
                        "score": 85, "audit": positive_audit()}])
        engine, recs = run_engine(data_dir, output_dir)
        assert find(recs, "newsite.com/guides", "ADD") is None
        assert find(recs, "newsite.com/guides/first-home", "ADD") is None

    def test_no_broad_domain_add_when_a_section_add_exists(self, tmp_path):
        """A domain ADD and a section ADD under it must not both appear."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["other.com"],
            match_rows=[],
            miss_rows=[
                {"url": "newsite.com/guides/first-home", "sampled_count": 40, "score": 85,
                 "audit": positive_audit()},
                {"url": "newsite.com/guides/mortgage", "sampled_count": 40, "score": 85,
                 "audit": positive_audit()},
                {"url": "newsite.com/buying/first-home", "sampled_count": 40, "score": 85,
                 "audit": positive_audit()},
                {"url": "newsite.com/buying/mortgage", "sampled_count": 40, "score": 85,
                 "audit": positive_audit()},
            ])
        engine, recs = run_engine(data_dir, output_dir)
        adds = [r for r in recs if r.action == "ADD"]
        targets_added = {r.target for r in adds}
        assert "newsite.com" not in targets_added
        assert targets_added  # narrower entries are present instead

    def test_slash_boundary_is_respected(self, tmp_path):
        """real-estate must not capture real-estate-agents."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["site.com/real-estate"],
            match_rows=[{"url": "site.com/real-estate/agents-list", "sampled_count": 10,
                         "score": 5, "matched_target": "site.com/real-estate",
                         "audit": excluded_audit()}],
            miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        # The URL really matched site.com/real-estate (slash boundary), and because the
        # entry brought in excluded-topic traffic it is reviewed, not silently kept.
        review = find(recs, "site.com/real-estate", "REVIEW")
        assert review is not None
        assert "site.com/real-estate-agents" not in {r.target for r in recs}

    def test_subdomains_are_separate_sites(self, tmp_path):
        """news.example.com is not covered by example.com."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["example.com"],
            match_rows=[],
            miss_rows=[{"url": "news.example.com/first-home", "sampled_count": 40,
                        "score": 85, "audit": positive_audit()},
                       {"url": "news.example.com/mortgage", "sampled_count": 40,
                        "score": 85, "audit": positive_audit()}])
        engine, recs = run_engine(data_dir, output_dir)
        assert find(recs, "news.example.com", "ADD") is None   # covered by example.com? no
        assert find(recs, "example.com", "ADD") is None


# --------------------------------------------------------------------------------------
# EXPAND
# --------------------------------------------------------------------------------------
class TestExpand:
    def test_expand_when_relevant_sibling_under_an_uncovered_parent(self, tmp_path):
        """example.com/buy is too narrow: example.com/sell holds relevant traffic."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["example.com/buy"],
            match_rows=[],
            miss_rows=[
                {"url": "example.com/sell/new-home", "sampled_count": 40, "score": 85,
                 "audit": positive_audit()},
                {"url": "example.com/sell/listing-tips", "sampled_count": 30, "score": 80,
                 "audit": positive_audit()},
            ])
        engine, recs = run_engine(data_dir, output_dir)
        expand = find(recs, "example.com/buy", "EXPAND")
        assert expand is not None
        assert "widen example.com/buy to example.com" in expand.reason
        assert expand.url_count == 2

    def test_no_expand_when_the_parent_is_already_covered(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["example.com", "example.com/buy"],
            match_rows=[],
            miss_rows=[
                {"url": "example.com/sell/new-home", "sampled_count": 40, "score": 85,
                 "audit": positive_audit()},
                {"url": "example.com/sell/listing-tips", "sampled_count": 30, "score": 80,
                 "audit": positive_audit()},
            ])
        engine, recs = run_engine(data_dir, output_dir)
        assert find(recs, "example.com/buy", "EXPAND") is None

    def test_no_expand_with_a_single_relevant_url(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["example.com/buy"],
            match_rows=[],
            miss_rows=[{"url": "example.com/sell/new-home", "sampled_count": 40, "score": 85,
                        "audit": positive_audit()}])
        engine, recs = run_engine(data_dir, output_dir)
        assert find(recs, "example.com/buy", "EXPAND") is None

    def test_no_expand_when_the_parent_traffic_is_mostly_irrelevant(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["example.com/buy"],
            match_rows=[],
            miss_rows=[
                {"url": "example.com/sell/new-home", "sampled_count": 10, "score": 85,
                 "audit": positive_audit()},
                {"url": "example.com/sell/recipe", "sampled_count": 50, "score": 5,
                 "audit": excluded_audit()},
                {"url": "example.com/sell/celebrity-news", "sampled_count": 50, "score": 5,
                 "audit": excluded_audit()},
            ])
        engine, recs = run_engine(data_dir, output_dir)
        assert find(recs, "example.com/buy", "EXPAND") is None


# --------------------------------------------------------------------------------------
# REMOVE
# --------------------------------------------------------------------------------------
class TestRemove:
    def _mixed_project(self, tmp_path, **overrides):
        """A broad target with one relevant page and two clearly excluded pages."""
        rows = [
            {"url": "blog.example.com/new-construction-guide", "sampled_count": 50,
             "score": 85, "matched_target": "blog.example.com", "audit": positive_audit()},
            {"url": "blog.example.com/celebrity-gossip", "sampled_count": 40,
             "score": 5, "matched_target": "blog.example.com", "audit": excluded_audit()},
            {"url": "blog.example.com/gift-guide-roundup", "sampled_count": 30,
             "score": 3, "matched_target": "blog.example.com", "audit": excluded_audit()},
        ]
        rows[0].update(overrides)
        data_dir, output_dir = build_project(
            tmp_path, targets=["blog.example.com"], match_rows=rows, miss_rows=[])
        return data_dir, output_dir

    def test_remove_when_repeated_excluded_topic_evidence(self, tmp_path):
        data_dir, output_dir = self._mixed_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        remove = find(recs, "blog.example.com", "REMOVE")
        assert remove is not None
        assert remove.url_count == 3
        assert remove.sampled_count == 120

    def test_remove_is_paired_with_a_narrow_add(self, tmp_path):
        """Removing a broad entry keeps its relevant part in the list."""
        data_dir, output_dir = self._mixed_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        remove = find(recs, "blog.example.com", "REMOVE")
        assert remove is not None
        paired = find(recs, "blog.example.com/new-construction-guide", "ADD")
        assert paired is not None
        assert "keeps the relevant part of blog.example.com" in paired.reason
        assert "blog.example.com/new-construction-guide" in remove.reason

    def test_no_remove_when_the_broad_entry_still_has_relevant_traffic(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["blog.example.com"],
            match_rows=[
                {"url": "blog.example.com/new-construction-guide", "sampled_count": 50,
                 "score": 85, "matched_target": "blog.example.com", "audit": positive_audit()},
                {"url": "blog.example.com/floor-plans", "sampled_count": 40,
                 "score": 80, "matched_target": "blog.example.com", "audit": positive_audit()},
                {"url": "blog.example.com/celebrity-gossip", "sampled_count": 30,
                 "score": 5, "matched_target": "blog.example.com", "audit": excluded_audit()},
            ],
            miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        assert find(recs, "blog.example.com", "REMOVE") is None
        assert find(recs, "blog.example.com", "REVIEW") is not None

    def test_no_remove_when_the_only_low_urls_failed_to_crawl(self, tmp_path):
        """A crawl failure is not evidence of irrelevance."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["blog.example.com"],
            match_rows=[
                {"url": "blog.example.com/a", "sampled_count": 50, "score": 80,
                 "matched_target": "blog.example.com", "audit": positive_audit()},
                {"url": "blog.example.com/b", "sampled_count": 40, "score": 5,
                 "scored_from": "crawl_failed", "matched_target": "blog.example.com",
                 "audit": {"crawl_status": "fetch_failed", "semantic_score": 0,
                           "margin": -0.3, "caps_applied": ["strong_negative_cap_25"]}},
                {"url": "blog.example.com/c", "sampled_count": 40, "score": 4,
                 "scored_from": "crawl_failed", "matched_target": "blog.example.com",
                 "audit": {"crawl_status": "insufficient_content", "semantic_score": 0,
                           "margin": -0.3, "caps_applied": ["strong_negative_cap_25"]}},
            ],
            miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        assert find(recs, "blog.example.com", "REMOVE") is None
        review = find(recs, "blog.example.com", "REVIEW")
        assert review is not None
        assert "crawl failure" in review.reason

    def test_no_remove_when_the_low_urls_are_opaque(self, tmp_path):
        """An opaque URL cannot prove irrelevance either."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["blog.example.com"],
            match_rows=[
                {"url": "blog.example.com/a", "sampled_count": 50, "score": 80,
                 "matched_target": "blog.example.com", "audit": positive_audit()},
                {"url": "blog.example.com/video/x8bk2a1", "sampled_count": 40, "score": 5,
                 "matched_target": "blog.example.com",
                 "audit": {"is_opaque": True, "semantic_score": 0, "margin": -0.3,
                           "caps_applied": ["strong_negative_cap_25"]}},
                {"url": "blog.example.com/article/8823491", "sampled_count": 40, "score": 4,
                 "matched_target": "blog.example.com",
                 "audit": {"is_opaque": True, "semantic_score": 0, "margin": -0.3,
                           "caps_applied": ["strong_negative_cap_25"]}},
            ],
            miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        assert find(recs, "blog.example.com", "REMOVE") is None

    def test_no_remove_with_too_few_measured_urls(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["blog.example.com"],
            match_rows=[
                {"url": "blog.example.com/a", "sampled_count": 50, "score": 5,
                 "matched_target": "blog.example.com", "audit": excluded_audit()},
                {"url": "blog.example.com/b", "sampled_count": 40, "score": 4,
                 "matched_target": "blog.example.com", "audit": excluded_audit()},
            ],
            miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        assert find(recs, "blog.example.com", "REMOVE") is None
        assert find(recs, "blog.example.com", "REVIEW") is not None

    def test_no_remove_when_a_page_still_shows_a_positive_signal(self, tmp_path):
        """A weakly positive page blocks the removal; a human decides."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["blog.example.com"],
            match_rows=[
                {"url": "blog.example.com/new-construction-guide", "sampled_count": 50,
                 "score": 85, "matched_target": "blog.example.com", "audit": positive_audit()},
                {"url": "blog.example.com/celebrity-gossip", "sampled_count": 40,
                 "score": 5, "matched_target": "blog.example.com", "audit": excluded_audit()},
                {"url": "blog.example.com/mortgage-preapproval", "sampled_count": 30,
                 "score": 32, "matched_target": "blog.example.com",
                 "audit": {"semantic_score": 54, "margin": 0.135, "lexical_score": 0}},
            ],
            miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        assert find(recs, "blog.example.com", "REMOVE") is None
        review = find(recs, "blog.example.com", "REVIEW")
        assert review is not None
        assert "positive topic signal" in review.reason


# --------------------------------------------------------------------------------------
# REVIEW
# --------------------------------------------------------------------------------------
class TestReview:
    def test_review_for_mixed_evidence(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["blog.example.com"],
            match_rows=[
                {"url": "blog.example.com/new-construction", "sampled_count": 50, "score": 85,
                 "matched_target": "blog.example.com", "audit": positive_audit()},
                {"url": "blog.example.com/celebrity-gossip", "sampled_count": 40, "score": 5,
                 "matched_target": "blog.example.com", "audit": excluded_audit()},
            ],
            miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        review = find(recs, "blog.example.com", "REVIEW")
        assert review is not None
        assert "mixed relevant and irrelevant traffic" in review.reason
        assert "no automatic change recommended" in review.reason

    def test_review_for_a_missed_url_in_the_review_band(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["other.com"],
            match_rows=[],
            miss_rows=[{"url": "newsite.com/guides/maybe", "sampled_count": 30, "score": 55,
                        "scored_from": "crawl_failed",
                        "audit": {"crawl_status": "fetch_failed", "semantic_score": 55,
                                  "margin": 0.1}}])
        engine, recs = run_engine(data_dir, output_dir)
        review = find(recs, "newsite.com/guides/maybe", "REVIEW")
        assert review is not None
        assert "needs a human look" in review.reason
        assert review.level == "LOW"

    def test_review_rows_do_not_change_the_target_list(self, tmp_path):
        """A REVIEW row never also produces ADD or REMOVE for the same target."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["blog.example.com"],
            match_rows=[
                {"url": "blog.example.com/a", "sampled_count": 50, "score": 85,
                 "matched_target": "blog.example.com", "audit": positive_audit()},
                {"url": "blog.example.com/b", "sampled_count": 40, "score": 5,
                 "matched_target": "blog.example.com", "audit": excluded_audit()},
            ],
            miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        for target in {r.target for r in recs if r.action == "REVIEW"}:
            assert find(recs, target, "ADD") is None
            assert find(recs, target, "REMOVE") is None


# --------------------------------------------------------------------------------------
# Levels
# --------------------------------------------------------------------------------------
class TestLevels:
    def test_level_reflects_evidence_strength_not_the_score(self, tmp_path):
        """One URL with a high score is LOW; three consistent URLs are MEDIUM/HIGH."""
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["other.com"],
            match_rows=[],
            miss_rows=[
                {"url": "newsite.com/a", "sampled_count": 10, "score": 95,
                 "audit": positive_audit()},
            ])
        engine, recs = run_engine(data_dir, output_dir)
        one = find(recs, "newsite.com/a")
        assert one.score == 95
        assert one.level == "LOW"

    def test_high_level_needs_volume_consistency_and_crawl_evidence(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["other.com"],
            match_rows=[],
            miss_rows=[
                {"url": "newsite.com/guides/a", "sampled_count": 40, "score": 90,
                 "scored_from": "crawl", "audit": {"semantic_score": 90, "margin": 0.4,
                                                   "crawl_status": "success"}},
                {"url": "newsite.com/guides/b", "sampled_count": 40, "score": 88,
                 "scored_from": "crawl", "audit": {"semantic_score": 88, "margin": 0.4,
                                                   "crawl_status": "success"}},
                {"url": "newsite.com/guides/c", "sampled_count": 40, "score": 92,
                 "scored_from": "crawl", "audit": {"semantic_score": 92, "margin": 0.4,
                                                   "crawl_status": "success"}},
            ])
        engine, recs = run_engine(data_dir, output_dir)
        add = find(recs, "newsite.com/guides")
        assert add is not None
        assert add.level == "HIGH"

    def test_levels_are_always_valid(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path,
            targets=["blog.example.com"],
            match_rows=[
                {"url": "blog.example.com/a", "sampled_count": 50, "score": 85,
                 "matched_target": "blog.example.com", "audit": positive_audit()},
                {"url": "blog.example.com/b", "sampled_count": 40, "score": 5,
                 "matched_target": "blog.example.com", "audit": excluded_audit()},
            ],
            miss_rows=[{"url": "newsite.com/x", "sampled_count": 10, "score": 30,
                        "audit": excluded_audit()}])
        engine, recs = run_engine(data_dir, output_dir)
        assert recs
        for r in recs:
            assert r.level in ("HIGH", "MEDIUM", "LOW")
            assert r.action in ("ADD", "EXPAND", "REMOVE", "REVIEW")


# --------------------------------------------------------------------------------------
# Output file and validation
# --------------------------------------------------------------------------------------
class TestOutputAndValidation:
    def _sample_project(self, tmp_path):
        return build_project(
            tmp_path,
            targets=["blog.example.com", "other.com"],
            match_rows=[
                {"url": "blog.example.com/new-construction-guide", "sampled_count": 50,
                 "score": 85, "matched_target": "blog.example.com", "audit": positive_audit()},
                {"url": "blog.example.com/celebrity-gossip", "sampled_count": 40,
                 "score": 5, "matched_target": "blog.example.com", "audit": excluded_audit()},
                {"url": "blog.example.com/gift-guide-roundup", "sampled_count": 30,
                 "score": 3, "matched_target": "blog.example.com", "audit": excluded_audit()},
            ],
            miss_rows=[{"url": "newsite.com/guides/first-home", "sampled_count": 40,
                        "score": 85, "audit": positive_audit()}])

    def test_csv_has_the_exact_columns_in_order(self, tmp_path):
        data_dir, output_dir = self._sample_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        path = os.path.join(output_dir, "recommendations.csv")
        write_recommendations_csv(recs, path)
        with open(path, newline="", encoding="utf-8") as f:
            header = next(csv.reader(f))
        assert header == RECOMMENDATION_COLUMNS
        assert header == ["target", "action", "level", "score", "url_count",
                          "sampled_count", "reason"]

    def test_empty_output_still_has_headers(self, tmp_path):
        data_dir, output_dir = build_project(
            tmp_path, targets=["other.com"], match_rows=[], miss_rows=[])
        engine, recs = run_engine(data_dir, output_dir)
        assert recs == []
        path = os.path.join(output_dir, "recommendations.csv")
        write_recommendations_csv(recs, path)
        with open(path, newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        assert rows == [RECOMMENDATION_COLUMNS]

    def test_validation_passes_for_a_generated_file(self, tmp_path):
        data_dir, output_dir = self._sample_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        path = os.path.join(output_dir, "recommendations.csv")
        write_recommendations_csv(recs, path)
        report = validate_recommendations(path, engine.inputs)
        assert report["valid"], report["errors"]
        assert report["stats"]["rows"] == len(recs)

    def test_validation_detects_an_invalid_action(self, tmp_path):
        data_dir, output_dir = self._sample_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        path = os.path.join(output_dir, "recommendations.csv")
        write_recommendations_csv(recs, path)
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["other.com", "DELETE", "HIGH", 80, 1, 10, "nope"])
        report = validate_recommendations(path, engine.inputs)
        assert not report["valid"]
        assert any("invalid action" in e for e in report["errors"])

    def test_validation_detects_an_untraceable_target(self, tmp_path):
        data_dir, output_dir = self._sample_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        path = os.path.join(output_dir, "recommendations.csv")
        write_recommendations_csv(recs, path)
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["invented-site.com/never-seen", "ADD", "LOW", 80, 1, 10, "nope"])
        report = validate_recommendations(path, engine.inputs)
        assert not report["valid"]
        assert any("not traceable" in e for e in report["errors"])

    def test_validation_detects_duplicate_target_action(self, tmp_path):
        data_dir, output_dir = self._sample_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        path = os.path.join(output_dir, "recommendations.csv")
        write_recommendations_csv(recs, path)
        first = recs[0]
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([first.target, first.action, first.level, first.score,
                             first.url_count, first.sampled_count, "duplicate"])
        report = validate_recommendations(path, engine.inputs)
        assert not report["valid"]
        assert any("duplicate" in e for e in report["errors"])

    def test_validation_rejects_invented_traffic(self, tmp_path):
        data_dir, output_dir = self._sample_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        path = os.path.join(output_dir, "recommendations.csv")
        write_recommendations_csv(recs, path)
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["newsite.com/guides/first-home", "ADD", "LOW", 85, 1,
                             999999, "invented traffic"])
        report = validate_recommendations(path, engine.inputs)
        assert not report["valid"]
        assert any("exceeds the total supplied traffic" in e for e in report["errors"])

    def test_validation_detects_an_add_for_an_already_covered_target(self, tmp_path):
        data_dir, output_dir = self._sample_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        path = os.path.join(output_dir, "recommendations.csv")
        write_recommendations_csv(recs, path)
        # "other.com" stays in the target list, so adding a path under it is redundant.
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["other.com/some-section", "ADD", "LOW", 85, 1,
                             10, "already covered"])
        report = validate_recommendations(path, engine.inputs)
        assert not report["valid"]
        assert any("already covered" in e for e in report["errors"])

    def test_validation_detects_conflicting_actions_for_one_target(self, tmp_path):
        data_dir, output_dir = self._sample_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        path = os.path.join(output_dir, "recommendations.csv")
        write_recommendations_csv(recs, path)
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["blog.example.com", "ADD", "LOW", 85, 1, 10, "conflicting"])
        report = validate_recommendations(path, engine.inputs)
        assert not report["valid"]
        assert any("conflicting actions" in e for e in report["errors"])

    def test_validation_recomputes_the_weighted_mean(self, tmp_path):
        """The stored score must equal the documented formula over the supporting URLs."""
        data_dir, output_dir = self._sample_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        path = os.path.join(output_dir, "recommendations.csv")
        write_recommendations_csv(recs, path)
        support = {r.target: r.supporting_urls for r in recs}
        report = validate_recommendations(path, engine.inputs, support)
        assert report["valid"], report["errors"]

        # Break the score and the check must catch it.
        rows = list(csv.DictReader(open(path, newline="", encoding="utf-8")))
        rows[0]["score"] = "1"
        _write_csv(path, RECOMMENDATION_COLUMNS,
                   [[r[c] for c in RECOMMENDATION_COLUMNS] for r in rows])
        report = validate_recommendations(path, engine.inputs, support)
        assert not report["valid"]
        assert any("traffic-weighted mean" in e for e in report["errors"])


# --------------------------------------------------------------------------------------
# Cross-cutting guarantees
# --------------------------------------------------------------------------------------
class TestGuarantees:
    def _mixed_project(self, tmp_path):
        return build_project(
            tmp_path,
            targets=["blog.example.com", "example.com/buy", "other.com"],
            match_rows=[
                {"url": "blog.example.com/new-construction-guide", "sampled_count": 50,
                 "score": 85, "matched_target": "blog.example.com", "audit": positive_audit()},
                {"url": "blog.example.com/celebrity-gossip", "sampled_count": 40,
                 "score": 5, "matched_target": "blog.example.com", "audit": excluded_audit()},
                {"url": "blog.example.com/gift-guide-roundup", "sampled_count": 30,
                 "score": 3, "matched_target": "blog.example.com", "audit": excluded_audit()},
            ],
            miss_rows=[
                {"url": "example.com/sell/new-home", "sampled_count": 40, "score": 85,
                 "audit": positive_audit()},
                {"url": "example.com/sell/listing-tips", "sampled_count": 30, "score": 80,
                 "audit": positive_audit()},
                {"url": "newsite.com/guides/first-home", "sampled_count": 20, "score": 85,
                 "audit": positive_audit()},
            ])

    def test_no_target_has_two_different_actions(self, tmp_path):
        data_dir, output_dir = self._mixed_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        seen = {}
        for r in recs:
            seen.setdefault(r.target, set()).add(r.action)
        for target, acts in seen.items():
            assert len(acts) == 1, (target, acts)

    def test_no_simultaneous_add_and_remove(self, tmp_path):
        data_dir, output_dir = self._mixed_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        adds = {r.target for r in recs if r.action == "ADD"}
        removes = {r.target for r in recs if r.action == "REMOVE"}
        assert not (adds & removes)

    def test_every_recommendation_is_traceable_to_real_input_urls(self, tmp_path):
        data_dir, output_dir = self._mixed_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        real_urls = set(engine.inputs.all_urls)
        for r in recs:
            assert r.supporting_urls, r.target
            for u in r.supporting_urls:
                assert u in real_urls
            if r.action == "ADD":
                assert any(u == r.target or u.startswith(r.target + "/") for u in real_urls)
            if r.action == "REMOVE":
                assert r.target in engine.inputs.target_list

    def test_no_fabricated_traffic(self, tmp_path):
        data_dir, output_dir = self._mixed_project(tmp_path)
        engine, recs = run_engine(data_dir, output_dir)
        total_input = sum(u.sampled_count for u in engine.inputs.all_urls.values()
                           if u.sampled_count is not None)
        for r in recs:
            assert r.sampled_count <= total_input
            support_sum = sum(u.sampled_count for u in engine.inputs.all_urls.values()
                              if u.url in r.supporting_urls and u.sampled_count is not None)
            assert r.sampled_count == support_sum

    def test_recommendations_are_deterministic(self, tmp_path):
        data_dir, output_dir = self._mixed_project(tmp_path)
        _, first = run_engine(data_dir, output_dir)
        _, second = run_engine(data_dir, output_dir)
        assert [(r.target, r.action, r.level, r.score) for r in first] == \
               [(r.target, r.action, r.level, r.score) for r in second]


# --------------------------------------------------------------------------------------
# Metric helper
# --------------------------------------------------------------------------------------
class TestMetrics:
    def test_metrics_use_the_original_sampled_count_as_weight(self):
        urls = [
            UrlEvidence(url="a.com/1", score=100, scored_from="url", sampled_count=10),
            UrlEvidence(url="a.com/2", score=0, scored_from="url", sampled_count=90),
        ]
        m = calculate_candidate_metrics("a.com", urls, 70, 40)
        assert m.url_count == 2
        assert m.sampled_count == 100
        assert m.weighted_mean_score == 10.0      # (100*10 + 0*90) / 100
        assert m.mean_score == 50.0
        assert m.pct_relevant == 50.0
        assert m.pct_not_relevant == 50.0
        assert m.weight_fallback is False

    def test_metrics_fall_back_when_no_weight_is_usable(self):
        urls = [
            UrlEvidence(url="a.com/1", score=100, scored_from="url", sampled_count=None),
            UrlEvidence(url="a.com/2", score=0, scored_from="url", sampled_count=None),
        ]
        m = calculate_candidate_metrics("a.com", urls, 70, 40)
        assert m.weight_fallback is True
        assert m.weighted_mean_score == 50.0
