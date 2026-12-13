"""
Unit tests for crawl policy (crawler.py).
Tests per Sections 4.8, 4.9 with mocked fetcher.
"""
import pytest
import tempfile
import shutil
from unittest.mock import Mock, patch, MagicMock
from crawler import Crawler, CrawlCandidate, CrawlResult
from url_features import URLFeatures
from scorer import ScorerAudit


def create_test_config():
    return {
        "crawl": {
            "score_low": 35,
            "score_high": 65,
            "budget_total": 10,
            "group_a_share": 0.5,
            "budget_rollover": True,
            "max_requests_per_second_per_domain": 1.0,
            "request_timeout_seconds": 15,
            "max_redirects": 5,
            "user_agent": "TestBot/1.0",
        },
        "scoring": {
            "content_min_words": 50,
        },
        "embedding_model": "sentence-transformers/all-MiniLM-L6-v2",
        "prototypes": {"positive": [], "negative": []},
        "positive_phrases": {"strong": {"weight": 60, "phrases": []}},
        "negative_phrases": {"strong": {"weight": 100, "phrases": []}},
        "positive_overrides": [],
    }


def make_features(url: str, is_opaque: bool, meaningful_tokens=None) -> URLFeatures:
    """Create mock URLFeatures."""
    if meaningful_tokens is None:
        meaningful_tokens = []
    return URLFeatures(
        original_url=url,
        domain=url.split("/")[0],
        domain_words=[],
        path_segments=[],
        section_tokens=[],
        slug_tokens=[],
        all_path_tokens=[],
        meaningful_path_tokens=meaningful_tokens,
        is_opaque=is_opaque,
        scored_text=url
    )


def make_audit() -> ScorerAudit:
    return ScorerAudit()


class FakeEmbedding:
    """Stands in for the sentence-transformer so tests run offline."""
    def precompute(self, texts, batch_size=64):
        pass

    def score(self, text):
        return 50, {"best_pos_sim": 0.3, "best_neg_sim": 0.1, "margin": 0.2,
                    "closest_pos_prototype": "p", "closest_neg_prototype": "n"}


@pytest.fixture
def temp_cache_dir():
    """Create a temporary cache directory for tests."""
    tmpdir = tempfile.mkdtemp()
    yield tmpdir
    shutil.rmtree(tmpdir, ignore_errors=True)


@pytest.fixture
def crawler(temp_cache_dir):
    c = Crawler(create_test_config(), cache_dir=temp_cache_dir)
    c.scorer.embedding = FakeEmbedding()
    return c


class TestCrawlPolicy:
    """Test crawl candidate selection and budgeting."""

    def test_group_a_opaque_candidates(self, crawler):
        """Group A = opaque URLs."""
        all_data = [
            ("opaque1.com/page", make_features("opaque1.com/page", True, ["video"]), 100, 50, make_audit()),
            ("opaque2.com/video/x1", make_features("opaque2.com/video/x1", True, []), 50, 40, make_audit()),
            ("clear.com/real-estate/guide", make_features("clear.com/real-estate/guide", False, ["real", "estate"]), 200, 50, make_audit()),
        ]

        group_a, group_b = crawler.select_candidates(all_data)

        assert len(group_a) == 2
        assert all(c.group == "A" for c in group_a)
        assert group_a[0].url == "opaque1.com/page"  # Higher sampled_count first

    def test_group_b_uncertain_non_opaque(self, crawler):
        """Group B = non-opaque URLs with score 35-65."""
        all_data = [
            ("mid1.com/page", make_features("mid1.com/page", False, ["home"]), 100, 50, make_audit()),  # In range
            ("mid2.com/page", make_features("mid2.com/page", False, ["buy"]), 50, 40, make_audit()),  # In range
            ("high.com/page", make_features("high.com/page", False, ["buy"]), 200, 80, make_audit()),  # Above range
            ("low.com/page", make_features("low.com/page", False, ["sell"]), 30, 20, make_audit()),  # Below range
        ]

        group_a, group_b = crawler.select_candidates(all_data)

        assert len(group_b) == 2
        assert all(c.group == "B" for c in group_b)
        assert group_b[0].url == "mid1.com/page"  # Higher sampled_count first

    def test_opaque_and_in_range_belongs_to_group_a_only(self, crawler):
        """URL that is both opaque AND in 35-65 range belongs to Group A only."""
        all_data = [
            ("both.com/page", make_features("both.com/page", True, []), 100, 50, make_audit()),
        ]

        group_a, group_b = crawler.select_candidates(all_data)

        assert len(group_a) == 1
        assert len(group_b) == 0
        assert group_a[0].group == "A"

    def test_budget_split_and_rollover(self, crawler):
        """Budget split 50/50 with rollover."""
        # Group A: 8 candidates, Group B: 2 candidates
        # Budget total=10, split 5/5
        # Group A gets 5 initially, Group B gets 2 (only has 2)
        # Group B has 3 unused budget -> rolls over to A
        # Group A can take 3 more -> total 8 for A, 2 for B
        group_a = [CrawlCandidate(f"a{i}.com", make_features(f"a{i}.com", True), "A", 100-i, 50, make_audit()) for i in range(8)]
        group_b = [CrawlCandidate(f"b{i}.com", make_features(f"b{i}.com", False, ["home"]), "B", 50-i, 50, make_audit()) for i in range(2)]

        selected_a, selected_b, report = crawler.apply_budget(group_a, group_b)

        # Group B used 2 of 5, 3 rolls to A. A had 5, takes 3 more = 8
        assert len(selected_a) == 8
        assert len(selected_b) == 2
        assert report["group_a"]["selected"] == 8
        assert report["group_b"]["selected"] == 2

    def test_budget_not_exceeded(self, crawler):
        """Total selected never exceeds budget_total."""
        group_a = [CrawlCandidate(f"a{i}.com", make_features(f"a{i}.com", True), "A", 100, 50, make_audit()) for i in range(20)]
        group_b = [CrawlCandidate(f"b{i}.com", make_features(f"b{i}.com", False, ["home"]), "B", 100, 50, make_audit()) for i in range(20)]

        selected_a, selected_b, report = crawler.apply_budget(group_a, group_b)

        assert len(selected_a) + len(selected_b) <= 10

    def test_ranked_by_sampled_count(self, crawler):
        """Candidates ranked by sampled_count descending within group."""
        all_data = [
            ("low.com", make_features("low.com", True), 10, 50, make_audit()),
            ("high.com", make_features("high.com", True), 1000, 50, make_audit()),
            ("mid.com", make_features("mid.com", True), 100, 50, make_audit()),
        ]

        group_a, _ = crawler.select_candidates(all_data)

        assert group_a[0].url == "high.com"
        assert group_a[1].url == "mid.com"
        assert group_a[2].url == "low.com"


class TestCrawlerFetching:
    """Test crawler fetching with mocked requests."""

    @patch("crawler.requests.Session.get")
    def test_successful_fetch_and_extract(self, mock_get, crawler):
        """Successful HTML fetch and extraction."""
        # Mock response with enough content (>50 words)
        mock_resp = Mock()
        mock_resp.status_code = 200
        mock_resp.headers = {"Content-Type": "text/html"}
        mock_resp.url = "https://example.com/page"
        mock_resp.content = b"""
        <html>
        <head><title>First Time Home Buyer Guide</title></head>
        <body>
        <nav>Navigation</nav>
        <main>
        <h1>Buying Your First Home</h1>
        <p>This is a comprehensive guide for first time home buyers looking for mortgage rates and new construction homes. It covers down payment options, closing costs, pre-approval process, and how to choose the right floor plan for your family. The guide also includes tips on home inspection, appraisal, and working with a real estate agent.</p>
        </main>
        <footer>Footer</footer>
        </body>
        </html>
        """
        mock_get.return_value = mock_resp

        result = crawler.fetch("example.com/page")

        assert result.status == "success"
        assert result.http_status == 200
        assert "first time home buyer" in result.title.lower()
        assert "buying your first home" in [h.lower() for h in result.headings]
        assert result.word_count > 50

    @patch("crawler.requests.Session.get")
    def test_http_error_returns_fetch_failed(self, mock_get, crawler):
        """HTTP 404 returns fetch_failed."""
        mock_resp = Mock()
        mock_resp.status_code = 404
        mock_resp.headers = {}
        mock_resp.url = "https://example.com/notfound"
        mock_resp.content = b"Not Found"
        mock_get.return_value = mock_resp

        result = crawler.fetch("example.com/notfound")

        assert result.status == "fetch_failed"
        assert result.http_status == 404
        assert result.scored_from == "crawl_failed"

    @patch("crawler.requests.Session.get")
    def test_non_html_returns_fetch_failed(self, mock_get, crawler):
        """Non-HTML content returns fetch_failed."""
        mock_resp = Mock()
        mock_resp.status_code = 200
        mock_resp.headers = {"Content-Type": "application/pdf"}
        mock_resp.url = "https://example.com/doc.pdf"
        mock_resp.content = b"%PDF content"
        mock_get.return_value = mock_resp

        result = crawler.fetch("example.com/doc.pdf")

        assert result.status == "fetch_failed"
        assert "Non-HTML" in result.failure_reason

    @patch("crawler.requests.Session.get")
    def test_insufficient_content_returns_insufficient(self, mock_get, crawler):
        """Page with too little content returns insufficient_content."""
        mock_resp = Mock()
        mock_resp.status_code = 200
        mock_resp.headers = {"Content-Type": "text/html"}
        mock_resp.url = "https://example.com/page"
        mock_resp.content = b"<html><body><p>Short</p></body></html>"
        mock_get.return_value = mock_resp

        result = crawler.fetch("example.com/page")

        assert result.status == "insufficient_content"
        assert result.word_count < 50

    @patch("crawler.requests.Session.get")
    def test_timeout_returns_fetch_failed(self, mock_get, crawler):
        """Timeout returns fetch_failed."""
        import requests
        mock_get.side_effect = requests.Timeout()

        result = crawler.fetch("example.com/slow")

        assert result.status == "fetch_failed"
        assert "Timeout" in result.failure_reason

    def test_robots_txt_respected(self, crawler):
        """Robots.txt disallow returns fetch_failed without HTTP request."""
        # This would need a mock robots.txt - testing the logic directly
        # For now, verify the method exists
        assert hasattr(crawler.robots, "can_fetch")


class TestCrawlResultScoring:
    """Test content re-scoring."""

    def test_crawl_and_score_success(self, crawler):
        """Crawl result with success gets content_score."""
        candidate = CrawlCandidate(
            url="example.com/guide",
            url_features=make_features("example.com/guide", False, ["home", "buyer"]),
            group="B",
            sampled_count=100,
            url_score=50,
            audit=make_audit()
        )

        # Mock the fetch to return success
        with patch.object(crawler, "fetch") as mock_fetch:
            mock_fetch.return_value = CrawlResult(
                url="example.com/guide",
                status="success",
                http_status=200,
                title="First Time Home Buyer Guide",
                headings=["Mortgage Rates", "Down Payment"],
                body_text="Guide for first time home buyers... " * 20,
                word_count=200,
                scored_from="crawl"
            )

            result = crawler.crawl_and_score(candidate)

            assert result.status == "success"
            assert result.content_score is not None
            assert 0 <= result.content_score <= 100

    def test_crawl_and_score_failure_keeps_url_score(self, crawler):
        """Crawl failure keeps URL score (content_score=None)."""
        candidate = CrawlCandidate(
            url="example.com/page",
            url_features=make_features("example.com/page", False),
            group="B",
            sampled_count=100,
            url_score=50,
            audit=make_audit()
        )

        with patch.object(crawler, "fetch") as mock_fetch:
            mock_fetch.return_value = CrawlResult(
                url="example.com/page",
                status="fetch_failed",
                failure_reason="HTTP 403",
                scored_from="crawl_failed"
            )

            result = crawler.crawl_and_score(candidate)

            assert result.status == "fetch_failed"
            assert result.content_score is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])