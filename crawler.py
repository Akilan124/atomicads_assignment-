"""
Crawler for Task 1.
Implements Sections 4.8, 4.9, 4.10 of the architecture:
- Two candidate groups with separate budgets
- Polite crawling with robots.txt, rate limiting, caching
- Content extraction and re-scoring
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from url_features import URLFeatures
from scorer import RelevanceScorer, ScorerAudit

# Class-name words that mark ads / cookie banners / pop-ups. Matched as WHOLE words, so a
# class such as "header" or "loaded" is never mistaken for "ad".
BOILERPLATE_WORDS = {"ad", "ads", "advert", "advertisement", "cookie", "cookies",
                     "banner", "popup", "modal", "overlay"}


def full_url(url: str) -> str:
    """Return an absolute HTTP(S) URL, normalizing the scheme's case."""
    raw = url.strip()
    scheme, separator, rest = raw.partition("://")
    if separator and scheme.lower() in ("http", "https"):
        return f"{scheme.lower()}://{rest}"
    return "https://" + raw


def url_origin(url: str) -> str:
    """Return the policy origin: scheme, host, and non-default port."""
    parsed = urlparse(full_url(url))
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower()
    if scheme not in ("http", "https") or not hostname:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return ""
    if ":" in hostname:
        hostname = f"[{hostname}]"
    default_port = 80 if scheme == "http" else 443
    authority = hostname if not port or port == default_port else f"{hostname}:{port}"
    return f"{scheme}://{authority}"


def rate_domain(url: str) -> str:
    """Return the hostname used by the conservative one-request-per-second limit."""
    parsed = urlparse(full_url(url))
    return (parsed.hostname or parsed.netloc).lower()


def _atomic_write_text(path: Path, text: str) -> None:
    """Publish complete text atomically so an interrupted write cannot be parsed."""
    temporary: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent,
                prefix=f".{path.name}.", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


def _is_boilerplate_class(class_value) -> bool:
    words = re.split(r"[^a-z0-9]+", str(class_value).lower())
    return any(w in BOILERPLATE_WORDS for w in words)


def _is_robots_policy_failure(reason: str) -> bool:
    """Return whether a failure was caused by robots/crawl policy."""
    normalized = (reason or "").lower()
    return any(marker in normalized
               for marker in ("robots", "disallowed", "crawl policy"))


@dataclass
class CrawlCandidate:
    """A URL selected for crawling."""
    url: str
    url_features: URLFeatures
    group: str  # "A" (opaque) or "B" (uncertain)
    sampled_count: int
    url_score: int
    audit: ScorerAudit


@dataclass
class CrawlResult:
    """Result of crawling a URL."""
    url: str
    status: str  # success, fetch_failed, insufficient_content
    http_status: Optional[int] = None
    final_url: Optional[str] = None
    title: str = ""
    h1: List[str] = field(default_factory=list)
    headings: List[str] = field(default_factory=list)  # h1-h3 in document order
    body_text: str = ""
    word_count: int = 0
    failure_reason: str = ""
    content_score: Optional[int] = None
    content_audit: Optional[ScorerAudit] = None
    scored_from: str = "url"  # url, crawl, crawl_failed


class RobotsCache:
    """robots.txt per origin (cached on disk and in memory) plus the per-domain rate limiter."""

    def __init__(self, cache_dir: Path, user_agent: str = "AtomicAds-RelevanceBot/1.0",
                 min_interval: float = 1.0, ttl_seconds: float = 86400.0):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.user_agent = user_agent
        self.min_interval = min_interval  # seconds between requests to one domain
        self.ttl_seconds = max(0.0, float(ttl_seconds))
        self.parsers: Dict[str, Optional[RobotFileParser]] = {}
        self.loaded_at: Dict[str, float] = {}
        self.last_request: Dict[str, float] = {}
        self.failures: Dict[str, str] = {}

    def _cache_path(self, origin: str) -> Path:
        return self.cache_dir / f"robots_{hashlib.md5(origin.encode()).hexdigest()}.txt"

    def can_fetch(self, url: str, user_agent: Optional[str] = None) -> bool:
        """
        Check robots.txt for the URL's exact origin.

        A missing robots file (HTTP 404/410) means no published restrictions. A
        robots request that fails or returns a server error is treated as
        unavailable and the page is not fetched: the crawler fails closed.
        """
        policy_url = full_url(url)
        origin = url_origin(policy_url)
        if not origin:
            self.failures["invalid-url"] = f"unsupported URL: {url}"
            return False

        parser = self.parsers.get(origin)
        loaded_at = self.loaded_at.get(origin)
        parser_expired = (loaded_at is None
                          or time.time() - loaded_at >= self.ttl_seconds)
        if parser is None or parser_expired:
            self._load_robots(origin)
        if origin in self.failures:
            return False
        parser = self.parsers.get(origin)
        if parser is None:
            return False
        return parser.can_fetch(user_agent or self.user_agent, policy_url)

    def failure_reason(self, url: str) -> str:
        """Explain why this URL cannot be fetched under its current policy."""
        origin = url_origin(full_url(url))
        return self.failures.get(origin, "Disallowed by robots.txt")

    def _load_robots(self, origin: str) -> None:
        self.failures.pop(origin, None)
        cache_file = self._cache_path(origin)
        parser: Optional[RobotFileParser] = RobotFileParser()

        try:
            cache_fresh = (cache_file.exists()
                           and time.time() - cache_file.stat().st_mtime <= self.ttl_seconds)
        except OSError:
            cache_fresh = False
        if cache_fresh:
            try:
                parser.parse(cache_file.read_text().splitlines())
            except (OSError, UnicodeError) as exc:
                parser = None
                self.failures[origin] = f"cached robots.txt unreadable: {exc}"
        else:
            try:
                # The robots request shares the page-request rate limiter.
                self.wait_for_rate_limit(rate_domain(origin))
                resp = requests.get(f"{origin}/robots.txt", timeout=10,
                                    headers={"User-Agent": self.user_agent},
                                    allow_redirects=False)
                if resp.status_code == 200:
                    parser.parse(resp.text.splitlines())
                    _atomic_write_text(cache_file, resp.text)
                elif resp.status_code in (404, 410):
                    # No published robots file: there are no robots restrictions.
                    parser.parse([])
                else:
                    parser = None
                    self.failures[origin] = f"robots.txt returned HTTP {resp.status_code}"
            except (requests.RequestException, OSError) as exc:
                parser = None
                self.failures[origin] = f"robots.txt unavailable: {exc}"
        self.parsers[origin] = parser
        if parser is None:
            self.loaded_at.pop(origin, None)
        else:
            self.loaded_at[origin] = time.time()

    def wait_for_rate_limit(self, domain: str) -> None:
        """Sleep so that requests to one domain are at least min_interval seconds apart."""
        wait = self.min_interval - (time.time() - self.last_request.get(domain, 0))
        if wait > 0:
            time.sleep(wait)
        self.last_request[domain] = time.time()


class ResponseCache:
    """Cache for fetch results (including failures), keyed by URL."""

    SCORING_FIELDS = ("content_score", "content_audit")  # recomputed on every run, never cached

    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _cache_path(self, url: str) -> Path:
        return self.cache_dir / f"response_{hashlib.md5(url.encode()).hexdigest()}.json"

    def get(self, url: str) -> Optional[CrawlResult]:
        path = self._cache_path(url)
        if not path.exists():
            return None
        result = CrawlResult(**json.loads(path.read_text()))
        if _is_robots_policy_failure(result.failure_reason):
            self.delete(url)
            return None
        return result

    def delete(self, url: str) -> None:
        try:
            self._cache_path(url).unlink()
        except FileNotFoundError:
            pass

    def set(self, url: str, result: CrawlResult) -> None:
        data = {k: v for k, v in result.__dict__.items() if k not in self.SCORING_FIELDS}
        self._cache_path(url).write_text(json.dumps(data))


class Crawler:
    """Polite crawler with caching and rate limiting."""

    def __init__(self, config: dict, cache_dir: str = "cache", scorer: Optional[RelevanceScorer] = None):
        self.config = config
        crawl_config = config.get("crawl", {})
        self.user_agent = crawl_config.get("user_agent", "AtomicAds-RelevanceBot/1.0")
        self.timeout = crawl_config.get("request_timeout_seconds", 15)
        rate = crawl_config.get("max_requests_per_second_per_domain", 1.0)
        # The assignment's hard cap is one request/second/domain. Configuration
        # may slow the crawler down, but it can never raise that cap.
        rate = min(1.0, max(0.01, float(rate)))
        self.min_words = config.get("scoring", {}).get("content_min_words", 50)

        cache_path = Path(cache_dir)
        self.robots = RobotsCache(
            cache_path / "robots", self.user_agent, min_interval=1.0 / rate,
            ttl_seconds=crawl_config.get("robots_cache_ttl_seconds", 86400))
        self.response_cache = ResponseCache(cache_path / "responses")
        # Reuse the pipeline's scorer so the embedding model is loaded only once
        self.scorer = scorer or RelevanceScorer(config=config)

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": self.user_agent})
        self.session.max_redirects = crawl_config.get("max_redirects", 5)
        # Retries are handled by the caller if needed. Adapter-level retries
        # would bypass the per-domain rate limiter, so they stay disabled.
        adapter = requests.adapters.HTTPAdapter(max_retries=0, pool_connections=10, pool_maxsize=10)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    # ---- candidate selection (Section 4.8) -------------------------------------------------

    def select_candidates(self, all_urls: List[Tuple[str, URLFeatures, int, int, ScorerAudit]]
                          ) -> Tuple[List[CrawlCandidate], List[CrawlCandidate]]:
        """
        Group A = opaque URLs. Group B = non-opaque URLs scoring in [score_low, score_high].
        A URL that is both opaque and in the band belongs to group A only.
        Each group is ranked by sampled_count, highest first.
        """
        score_low = self.config["crawl"]["score_low"]
        score_high = self.config["crawl"]["score_high"]
        group_a: List[CrawlCandidate] = []
        group_b: List[CrawlCandidate] = []

        for url, features, sampled_count, url_score, audit in all_urls:
            if features.is_opaque:
                group_a.append(CrawlCandidate(url, features, "A", sampled_count, url_score, audit))
            elif score_low <= url_score <= score_high:
                group_b.append(CrawlCandidate(url, features, "B", sampled_count, url_score, audit))

        group_a.sort(key=lambda c: c.sampled_count, reverse=True)
        group_b.sort(key=lambda c: c.sampled_count, reverse=True)
        return group_a, group_b

    def apply_budget(self, group_a: List[CrawlCandidate], group_b: List[CrawlCandidate]
                     ) -> Tuple[List[CrawlCandidate], List[CrawlCandidate], Dict]:
        """Split the budget between groups; unused budget of one group rolls over to the other."""
        crawl = self.config["crawl"]
        budget_total = crawl["budget_total"]
        budget_a = int(budget_total * crawl["group_a_share"])
        budget_b = budget_total - budget_a

        n_a = min(len(group_a), budget_a)
        n_b = min(len(group_b), budget_b)

        if crawl.get("budget_rollover", True):
            spare_b, spare_a = budget_b - n_b, budget_a - n_a
            n_a = min(len(group_a), n_a + spare_b)  # B's unused budget goes to A
            n_b = min(len(group_b), n_b + spare_a)  # A's unused budget goes to B

        selected_a, selected_b = group_a[:n_a], group_b[:n_b]

        def summary(group, selected):
            return {
                "candidates": len(group),
                "selected": len(selected),
                "skipped_budget": len(group) - len(selected),
                "candidate_sampled_count": sum(c.sampled_count for c in group),
                "selected_sampled_count": sum(c.sampled_count for c in selected),
            }

        report = {
            "group_a": summary(group_a, selected_a),
            "group_b": summary(group_b, selected_b),
            "total_budget": budget_total,
            "budget_a": budget_a,
            "budget_b": budget_b,
        }
        return selected_a, selected_b, report

    # ---- fetching (Section 4.9) ------------------------------------------------------------

    @staticmethod
    def extract_content(html: bytes) -> Tuple[str, List[str], List[str], str]:
        """Return (title, h1_list, headings_h1_to_h3, main_text) with boilerplate removed."""
        soup = BeautifulSoup(html, "html.parser")

        for tag in soup(["nav", "footer", "aside", "script", "style", "noscript"]):
            tag.decompose()
        # Site headers go; a <header> inside an article/main usually holds the article's H1
        for tag in soup.find_all("header"):
            if tag.find_parent(["article", "main"]) is None:
                tag.decompose()
        for tag in soup.find_all(class_=_is_boilerplate_class):
            tag.decompose()

        title = soup.title.get_text(strip=True) if soup.title else ""
        h1 = [h.get_text(strip=True) for h in soup.find_all("h1") if h.get_text(strip=True)]
        headings = [h.get_text(strip=True) for h in soup.find_all(["h1", "h2", "h3"])
                    if h.get_text(strip=True)]

        main = (soup.find("main") or soup.find("article")
                or soup.find("div", class_=lambda x: x and "content" in str(x).lower()) or soup.body)
        text = (main or soup).get_text(separator=" ", strip=True)
        return title, h1, headings, " ".join(text.split())

    def _failed(self, url: str, reason: str, http_status: Optional[int] = None,
                final_url: Optional[str] = None) -> CrawlResult:
        return CrawlResult(url=url, status="fetch_failed", http_status=http_status, final_url=final_url,
                           failure_reason=reason, scored_from="crawl_failed")

    def _cached_policy_failure(self, url: str, cached: CrawlResult) -> Optional[CrawlResult]:
        """Return a policy failure when a cached success is no longer allowed."""
        targets = [full_url(url)]
        if cached.final_url:
            final_target = full_url(cached.final_url)
            if final_target != targets[0]:
                targets.append(final_target)

        for target in targets:
            if not url_origin(target):
                continue
            if not self.robots.can_fetch(target):
                return self._failed(url, self.robots.failure_reason(target))
        return None

    def fetch(self, url: str) -> CrawlResult:
        """Fetch one URL with cache, robots.txt and rate limit.

        HTTP/network failures are cached. Robots-policy failures are not: an
        unavailable policy or a changed Disallow rule must be re-evaluated on
        the next run instead of becoming a permanent negative cache entry.
        """
        cached = self.response_cache.get(url)
        if cached:
            if cached.status == "success":
                policy_failure = self._cached_policy_failure(url, cached)
                if policy_failure is not None:
                    return policy_failure
            return cached

        target = full_url(url)
        result = self._fetch_uncached(url, target)
        if not _is_robots_policy_failure(result.failure_reason):
            self.response_cache.set(url, result)
        return result

    def _get_with_policy(self, target: str):
        """GET one URL, applying robots and rate limits to every redirect hop."""
        current = target
        redirects = 0
        max_redirects = max(0, int(self.config.get("crawl", {}).get("max_redirects", 5)))
        redirect_codes = {301, 302, 303, 307, 308}

        while True:
            parsed = urlparse(current)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                return None, current, f"Unsupported redirect URL: {current}"
            domain = rate_domain(current)
            if not self.robots.can_fetch(current):
                return None, current, self.robots.failure_reason(current)

            self.robots.wait_for_rate_limit(domain)
            resp = self.session.get(current, timeout=self.timeout,
                                    allow_redirects=False)
            if resp.status_code not in redirect_codes:
                return resp, current, None

            location = resp.headers.get("Location")
            if not location:
                return None, current, "Redirect response without Location header"
            if redirects >= max_redirects:
                return None, current, "Too many redirects"
            current = urljoin(current, location)
            redirects += 1

    def _fetch_uncached(self, url: str, target: str) -> CrawlResult:
        try:
            resp, final_target, policy_error = self._get_with_policy(target)
        except requests.Timeout:
            return self._failed(url, "Timeout")
        except requests.TooManyRedirects:
            return self._failed(url, "Too many redirects")
        except requests.RequestException as e:
            return self._failed(url, str(e))

        if resp is None:
            return self._failed(url, policy_error or "Fetch blocked by crawl policy")
        if resp.status_code >= 400:
            return self._failed(url, f"HTTP {resp.status_code}", resp.status_code,
                                resp.url or final_target)
        content_type = resp.headers.get("Content-Type", "")
        if "text/html" not in content_type:
            return self._failed(url, f"Non-HTML content: {content_type}",
                                resp.status_code, resp.url or final_target)

        title, h1, headings, body_text = self.extract_content(resp.content)
        word_count = len(body_text.split())
        common = dict(url=url, http_status=resp.status_code,
                      final_url=resp.url or final_target, title=title, h1=h1,
                      headings=headings, body_text=body_text, word_count=word_count)

        if word_count < self.min_words:
            return CrawlResult(status="insufficient_content", scored_from="crawl_failed",
                               failure_reason=f"Insufficient content: {word_count} words", **common)
        return CrawlResult(status="success", scored_from="crawl", **common)

    def crawl_and_score(self, candidate: CrawlCandidate) -> CrawlResult:
        """Fetch and, on success, re-score the page content."""
        result = self.fetch(candidate.url)
        if result.status == "success":
            result.content_score, result.content_audit = self.scorer.score_url(
                candidate.url_features, is_crawl=True, title=result.title,
                headings=result.headings, body_text=result.body_text, h1=result.h1)
        return result


if __name__ == "__main__":
    print("Crawler module - used by main.py")
