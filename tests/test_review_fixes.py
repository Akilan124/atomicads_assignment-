"""
Regression tests for the code-review fixes. Each test pins a bug that existed before.
"""
import csv
import tempfile
import time
from pathlib import Path
from urllib.robotparser import RobotFileParser

import pytest
import yaml

from crawler import Crawler, CrawlResult, RobotsCache, _is_boilerplate_class
from main import final_result
from matcher import TargetMatcher
from outputs import build_reason, validate_outputs
from scorer import FusionScorer, LexiconMatch, RelevanceScorer, ScorerAudit
from url_features import DEFAULT_CONFIG_PATH, parse_url


@pytest.fixture(scope="module")
def config():
    with open(DEFAULT_CONFIG_PATH) as f:
        return yaml.safe_load(f)


@pytest.fixture(scope="module")
def scorer(config):
    return RelevanceScorer(config=config)


def lex(scorer, url):
    f = scorer.parser.parse(url)
    return scorer.lexicon.match(f.meaningful_path_tokens, f.slug_tokens)


# ---- lexicon ---------------------------------------------------------------------------------
class TestLexiconFixes:
    def test_phrase_with_stop_word_can_match(self, scorer):
        """'move in ready' contains a stop word; it must still match 'move-in-ready-homes'."""
        matches, _ = lex(scorer, "a.com/move-in-ready-homes")
        assert any(m.phrase == "move ready" for m in matches)

    def test_phrase_with_generic_word_can_match(self, scorer):
        """'real estate news' loses 'news' (generic); it must still match."""
        matches, _ = lex(scorer, "a.com/real-estate-news-today")
        assert any(m.phrase == "real estate" for m in matches)

    def test_plurals_match_singular_phrases(self, scorer):
        matches, score = lex(scorer, "a.com/mortgage-rates-today")
        assert [m.phrase for m in matches] == ["mortgage rate"] and score == 60

    def test_negative_wins_tie_on_equal_length(self):
        cfg = {"positive_phrases": {"strong": {"weight": 60, "phrases": ["alpha beta"]}},
               "negative_phrases": {"strong": {"weight": 100, "phrases": ["beta gamma"]}}}
        from scorer import PhraseLexicon
        matches, _ = PhraseLexicon(cfg).match(["alpha", "beta", "gamma"], ["alpha", "beta", "gamma"])
        assert [m.phrase for m in matches] == ["beta gamma"]

    def test_slug_phrase_is_primary_section_phrase_is_not(self, scorer):
        matches, _ = lex(scorer, "a.com/kitchen-remodel/gift-ideas")
        km = next(m for m in matches if m.phrase == "kitchen remodel")
        assert km.is_primary is False
        matches, _ = lex(scorer, "a.com/blog/kitchen-remodel-ideas")
        assert next(m for m in matches if m.phrase == "kitchen remodel").is_primary is True


# ---- fusion ----------------------------------------------------------------------------------
class TestFusionFixes:
    def test_recipe_with_override_is_capped_and_flagged(self, scorer):
        """The architecture example: recipes/kitchen-remodel-ideas -> cap 25 AND review flag."""
        features = parse_url("a.com/recipes/kitchen-remodel-ideas")
        matches, lexical = scorer.lexicon.match(features.meaningful_path_tokens, features.slug_tokens)
        score, audit = scorer.fusion.score(lexical, 90, matches, False, True)
        assert score == 25 and audit.review_required

    def test_domain_only_cap_not_applied_to_crawled_pages(self, scorer):
        """After a successful crawl the opaque-URL cap must not limit the content score."""
        opaque = parse_url("a.com/article/8823491")
        assert opaque.is_opaque

        class Emb:
            def score(self, text):
                return 100, {"best_pos_sim": .5, "best_neg_sim": 0, "margin": .5,
                             "closest_pos_prototype": "p", "closest_neg_prototype": ""}
        original = scorer.embedding
        scorer.embedding = Emb()
        try:
            url_score, _ = scorer.score_url(opaque)
            content_score, _ = scorer.score_url(opaque, is_crawl=True, title="Plain title",
                                                headings=["Plain"], body_text="text " * 60)
        finally:
            scorer.embedding = original
        assert url_score <= 55                           # URL-only: capped at domain_only_cap
        assert content_score == 60                       # 0.6 * 100, uncapped

    def test_crawl_primary_topic_is_title_or_h1_not_end_of_headings(self, scorer):
        class Emb:
            def score(self, text):
                return 50, {"best_pos_sim": .3, "best_neg_sim": 0, "margin": .3,
                            "closest_pos_prototype": "", "closest_neg_prototype": ""}
        original = scorer.embedding
        scorer.embedding = Emb()
        try:
            f = parse_url("a.com/x")
            _, in_h1 = scorer.score_url(f, True, title="Kitchen remodel ideas", headings=["Kitchen remodel ideas"],
                                        h1=["Kitchen remodel ideas"], body_text="w " * 60)
            _, in_h3 = scorer.score_url(f, True, title="Ideas", headings=["Ideas", "Kitchen remodel"],
                                        h1=["Ideas"], body_text="w " * 60)
        finally:
            scorer.embedding = original
        assert next(m for m in in_h1.matched_phrases if m.phrase == "kitchen remodel").is_primary
        assert not next(m for m in in_h3.matched_phrases if m.phrase == "kitchen remodel").is_primary

    def test_phrase_cannot_span_title_and_heading(self, scorer):
        class Emb:
            def score(self, text):
                return 50, {"best_pos_sim": .3, "best_neg_sim": 0, "margin": .3,
                            "closest_pos_prototype": "", "closest_neg_prototype": ""}
        original = scorer.embedding
        scorer.embedding = Emb()
        try:
            _, audit = scorer.score_url(parse_url("a.com/x"), True, title="Best home",
                                        headings=["Best home", "Buyer tips"], h1=[], body_text="w " * 60)
        finally:
            scorer.embedding = original
        assert not any(m.phrase == "home buyer" for m in audit.matched_phrases)


# ---- crawler ---------------------------------------------------------------------------------
class TestCrawlerFixes:
    def test_robots_rules_apply_with_full_url(self, tmp_path):
        """A scheme-less URL made every Disallow rule miss; the crawler now passes a full URL."""
        rc = RobotsCache(tmp_path)
        rp = RobotFileParser()
        rp.parse(["User-agent: *", "Disallow: /private"])
        rc.parsers["https://example.com"] = rp
        rc.loaded_at["https://example.com"] = time.time()
        assert rc.can_fetch("https://example.com/private/x") is False
        assert rc.can_fetch("https://example.com/public/x") is True

    def test_rate_limit_interval_is_inverse_of_rate(self, tmp_path):
        crawler = Crawler({"crawl": {"max_requests_per_second_per_domain": 0.5}}, str(tmp_path))
        assert crawler.robots.min_interval == pytest.approx(2.0)

    def test_boilerplate_class_matches_whole_words_only(self):
        assert _is_boilerplate_class("ad-slot") and _is_boilerplate_class(["sidebar", "ads"])
        assert not _is_boilerplate_class(["page-wrapper", "loaded"])
        assert not _is_boilerplate_class("site-header lead heading")

    def test_extraction_keeps_article_content_and_article_h1(self):
        html = (b"<html><head><title>T</title></head><body><header><nav>menu</nav></header>"
                b"<div class='page-wrapper loaded'><article><header><h1>Kitchen Remodel</h1></header>"
                b"<p class='lead'>" + b"word " * 60 + b"</p><div class='ad-slot'>BUY NOW</div></article></div>"
                b"<footer>f</footer></body></html>")
        title, h1, headings, body = Crawler.extract_content(html)
        assert h1 == ["Kitchen Remodel"] and len(body.split()) >= 60 and "BUY NOW" not in body

    def test_cache_never_stores_scoring_fields(self, tmp_path):
        crawler = Crawler({"crawl": {}}, str(tmp_path))
        r = CrawlResult(url="a.com/x", status="success", content_score=80, content_audit=ScorerAudit())
        crawler.response_cache.set("a.com/x", r)  # would raise if the audit were serialised
        assert crawler.response_cache.get("a.com/x").content_score is None


# ---- matcher / outputs -----------------------------------------------------------------------
def test_matcher_ignores_query_and_fragment_on_host(tmp_path):
    f = tmp_path / "t.csv"
    f.write_text("target\na.com\nb.com/news\n")
    m = TargetMatcher(str(f))
    assert m.match("a.com?x=1").matched_target == "a.com"
    assert m.match("a.com#top").matched_target == "a.com"
    assert m.match("b.com/news/x?y#z").matched_target == "b.com/news"
    assert not m.match("b.com/news-extra").matched


def test_skipped_budget_keeps_scored_from_url():
    score, scored_from, _, status = final_result(50, ScorerAudit(), None, skipped=True)
    assert (scored_from, status) == ("url", "skipped_budget")


def test_failed_crawl_statuses_map_to_crawl_failed_but_stay_distinct():
    for status in ("fetch_failed", "insufficient_content"):
        r = CrawlResult(url="a.com/x", status=status)
        score, scored_from, _, crawl_status = final_result(42, ScorerAudit(), r, skipped=False)
        assert (score, scored_from, crawl_status) == (42, "crawl_failed", status)


def test_reason_does_not_list_negative_phrase_as_matched():
    audit = ScorerAudit(matched_phrases=[
        LexiconMatch("recipe", "strong", 100, 0, 0, is_negative=True),
        LexiconMatch("kitchen remodel", "medium", 35, 1, 2)],
        caps_applied=["strong_negative_cap_25"], review_required=True)
    reason = build_reason(audit)
    assert 'matched "kitchen remodel"' in reason and 'excluded topic "recipe"' in reason
    assert "conflicting evidence" in reason


def test_validation_detects_duplicates_and_missing(tmp_path):
    def write(name, rows, fields):
        p = tmp_path / name
        with open(p, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)
        return str(p)
    fields = ["url", "score", "scored_from", "reason", "matched_target"]
    good = {"url": "a.com/1", "score": 50, "scored_from": "url", "reason": "r", "matched_target": "a.com"}
    out_m = write("m.csv", [good, good], fields)                       # duplicate row
    out_x = write("x.csv", [], ["url", "score", "scored_from", "reason"])  # missing URL
    log_m = write("lm.csv", [{"url": "a.com/1", "sampled_count": 1}], ["url", "sampled_count"])
    log_x = write("lx.csv", [{"url": "b.com/1", "sampled_count": 1}], ["url", "sampled_count"])
    report = validate_outputs(out_m, out_x, log_m, log_x)
    assert not report["valid"] and any("duplicate" in e for e in report["errors"])
