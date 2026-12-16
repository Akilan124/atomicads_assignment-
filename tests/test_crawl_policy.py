"""
Unit tests for crawl policy (crawler.py).
Tests per Sections 4.8, 4.9 with mocked fetcher.
"""
import pytest
import requests
import os
import tempfile
import shutil
from unittest.mock import Mock, patch, MagicMock, call
from crawler import Crawler, CrawlCandidate, CrawlResult, RobotsCache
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
    # Page-fetch tests exercise extraction and HTTP handling, not robots.txt.
    # Robots policy has dedicated tests below.
    c.robots.can_fetch = Mock(return_value=True)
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

    def test_configured_rate_cannot_exceed_one_per_second(self, temp_cache_dir):
        config = create_test_config()
        config["crawl"]["max_requests_per_second_per_domain"] = 5
        crawler = Crawler(config, cache_dir=temp_cache_dir)
        assert crawler.robots.min_interval >= 1.0

    def test_adapter_retries_are_disabled(self, crawler):
        assert crawler.session.get_adapter("https://example.com").max_retries.total == 0

    def test_robots_policy_failures_are_not_cached_permanently(self, crawler):
        failure = CrawlResult(
            url="example.com/page", status="fetch_failed",
            failure_reason="robots.txt unavailable: timeout", scored_from="crawl_failed")
        crawler._fetch_uncached = Mock(return_value=failure)

        first = crawler.fetch("example.com/page")
        second = crawler.fetch("example.com/page")

        assert first.failure_reason == second.failure_reason
        assert crawler._fetch_uncached.call_count == 2
        assert crawler.response_cache.get("example.com/page") is None

    def test_cached_success_is_rechecked_against_current_robots_policy(self, crawler):
        """A cached success cannot bypass a newly active Disallow rule."""
        url = "example.com/page"
        response = Mock()
        response.status_code = 200
        response.headers = {"Content-Type": "text/html"}
        response.url = "https://example.com/page"
        response.content = b"<html><body><main>" + b"home buyer guide " * 20 + b"</main></body></html>"
        crawler.robots.wait_for_rate_limit = Mock()
        crawler.session.get = Mock(return_value=response)

        first = crawler.fetch(url)
        assert first.status == "success"

        crawler.robots.can_fetch.return_value = False
        second = crawler.fetch(url)

        assert second.status == "fetch_failed"
        assert "robots" in second.failure_reason.lower()
        assert crawler.session.get.call_count == 1
        assert crawler.robots.can_fetch.call_count == 2
        assert crawler.response_cache.get(url).status == "success"

    def test_loaded_robots_parser_reloads_after_configured_ttl(self, temp_cache_dir):
        """An in-memory robots parser expires with the configured 24-hour TTL."""
        robots = RobotsCache(temp_cache_dir, "TestBot/1.0", ttl_seconds=86400)
        allow = Mock(status_code=200, text="User-agent: *\nAllow: /")
        disallow = Mock(status_code=200, text="User-agent: *\nDisallow: /private")
        now = 1000.0

        with patch("crawler.time.time", side_effect=lambda: now):
            with patch("crawler.requests.get", side_effect=[allow, disallow]) as mock_get:
                assert robots.can_fetch("https://example.com/public") is True
                os.utime(robots._cache_path("https://example.com"), (now, now))

                now += robots.ttl_seconds + 1
                assert robots.can_fetch("https://example.com/private") is False

        assert mock_get.call_count == 2
        assert mock_get.call_args_list[0].kwargs["headers"]["User-Agent"] == "TestBot/1.0"

    def test_legacy_robots_policy_failure_cache_is_invalidated(self, crawler):
        """A policy failure cached by an older crawler is re-evaluated."""
        url = "example.com/page"
        legacy_failure = CrawlResult(
            url=url, status="fetch_failed",
            failure_reason="Disallowed by robots.txt", scored_from="crawl_failed")
        crawler.response_cache.set(url, legacy_failure)
        cache_path = crawler.response_cache._cache_path(url)
        assert cache_path.exists()

        response = Mock()
        response.status_code = 200
        response.headers = {"Content-Type": "text/html"}
        response.url = "https://example.com/page"
        response.content = b"<html><body><main>" + b"home buyer guide " * 20 + b"</main></body></html>"

        def get_page(*args, **kwargs):
            assert not cache_path.exists()
            return response

        crawler.robots.wait_for_rate_limit = Mock()
        crawler.session.get = Mock(side_effect=get_page)

        result = crawler.fetch(url)

        assert result.status == "success"
        crawler.robots.can_fetch.assert_called_once()
        crawler.session.get.assert_called_once()
        assert crawler.response_cache.get(url).status == "success"

    def test_redirect_destination_gets_its_own_robots_check(self, crawler):
        redirect = Mock()
        redirect.status_code = 302
        redirect.headers = {"Location": "http://destination.example/page"}
        crawler.robots.can_fetch = Mock(side_effect=[True, False])
        crawler.robots.wait_for_rate_limit = Mock()
        crawler.session.get = Mock(return_value=redirect)

        response, final_url, error = crawler._get_with_policy(
            "https://origin.example/page")

        assert response is None
        assert final_url == "http://destination.example/page"
        assert "robots" in error.lower()
        assert crawler.robots.can_fetch.call_args_list == [
            call("https://origin.example/page"),
            call("http://destination.example/page"),
        ]

    def test_unavailable_robots_fails_closed(self, temp_cache_dir):
        robots = RobotsCache(temp_cache_dir, "TestBot/1.0")
        with patch("crawler.requests.get", side_effect=OSError("network down")):
            assert robots.can_fetch("https://example.com/page") is False
        assert "unavailable" in robots.failures["https://example.com"]

    def test_missing_robots_file_allows_fetch(self, temp_cache_dir):
        robots = RobotsCache(temp_cache_dir, "TestBot/1.0")
        response = Mock(status_code=404, text="")
        with patch("crawler.requests.get", return_value=response):
            assert robots.can_fetch("https://example.com/page") is True

    def test_robots_policy_is_specific_to_scheme_and_port(self, temp_cache_dir):
        robots = RobotsCache(temp_cache_dir, "TestBot/1.0")
        http_policy = Mock(
            status_code=200, text="User-agent: *\nDisallow: /private")
        https_policy = Mock(
            status_code=200, text="User-agent: *\nDisallow: /other")

        with patch("crawler.requests.get", side_effect=[http_policy, https_policy]) as mock_get:
            assert robots.can_fetch("http://example.com/private") is False
            assert robots.can_fetch("https://example.com/private") is True

        assert mock_get.call_args_list[0].args[0] == "http://example.com/robots.txt"
        assert mock_get.call_args_list[1].args[0] == "https://example.com/robots.txt"
        assert robots._cache_path("http://example.com") != robots._cache_path(
            "https://example.com")

    def test_robots_cache_is_published_atomically(self, temp_cache_dir):
        robots = RobotsCache(temp_cache_dir, "TestBot/1.0")
        response = Mock(status_code=200, text="User-agent: *\nDisallow: /")

        with patch("crawler.requests.get", return_value=response):
            with patch("crawler.os.replace", side_effect=OSError("interrupted")):
                assert robots.can_fetch("https://example.com/page") is False

        cache_path = robots._cache_path("https://example.com")
        assert not cache_path.exists()
        assert not [path for path in robots.cache_dir.iterdir()
                    if path.suffix == ".tmp"]

    def test_robots_and_page_requests_share_the_domain_rate_limit(self, temp_cache_dir):
        crawler = Crawler(create_test_config(), cache_dir=temp_cache_dir)
        crawler.scorer.embedding = FakeEmbedding()
        crawler.robots.wait_for_rate_limit = Mock()
        robots_response = Mock(
            status_code=200, text="User-agent: *\nDisallow: /private")
        page_response = Mock()
        page_response.status_code = 200
        page_response.headers = {"Content-Type": "text/html"}
        page_response.url = "https://example.com/page"
        page_response.content = (
            b"<html><body><main>" + b"home buyer guide " * 20
            + b"</main></body></html>")

        with patch("crawler.requests.get", return_value=robots_response):
            crawler.session.get = Mock(return_value=page_response)
            result = crawler.fetch("https://example.com/page")

        assert result.status == "success"
        assert crawler.robots.wait_for_rate_limit.call_args_list == [
            call("example.com"), call("example.com")]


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