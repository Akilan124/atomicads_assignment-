"""
Target list matcher for Task 1.
Implements Section 4.12 of the architecture: normalized prefix-set lookup.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple


@dataclass
class MatchResult:
    """Result of matching a URL against the target list."""
    matched: bool
    matched_target: Optional[str]  # Original target text (longest match)
    normalized_matched_target: Optional[str]


class TargetMatcher:
    """
    Match URLs against target list using normalized prefix lookup.
    
    Normalization (applied identically to targets and URLs):
    1. Strip whitespace
    2. Remove scheme (http://, https://)
    3. Remove leading www.
    4. Remove fragment (#...) and query (?...)
    5. Lowercase host only; keep path case as-is (configurable)
    6. Remove trailing /
    
    Matching: for a normalized URL, generate prefixes at every / boundary
    plus the whole URL. Look up in normalized target set. Longest match wins.
    """

    def __init__(self, target_list_path: str, lowercase_path: bool = False):
        self.lowercase_path = lowercase_path
        self.target_map: Dict[str, str] = {}  # normalized -> original
        self.normalized_targets: Set[str] = set()
        self._load_targets(target_list_path)

    def _normalize_host(self, host: str) -> str:
        """Normalize host: lowercase, remove www."""
        host = host.lower()
        if host.startswith("www."):
            host = host[4:]
        return host

    def _normalize(self, url: str) -> str:
        """Apply normalization rules to a URL or target."""
        s = url.strip()

        # Remove scheme
        if s.startswith("http://"):
            s = s[7:]
        elif s.startswith("https://"):
            s = s[8:]

        # Remove fragment and query first, so they cannot hide inside the host part
        s = s.split("#", 1)[0].split("?", 1)[0]

        # Split host and path
        host, _, path = s.partition("/")
        host = self._normalize_host(host)

        if self.lowercase_path:
            path = path.lower()

        # Remove trailing slashes
        path = path.rstrip("/")

        return f"{host}/{path}" if path else host

    def normalize(self, url: str) -> str:
        """Public wrapper so other modules can reuse the exact same normalization.

        The recommendation engine uses this to compare target-list entries with URLs,
        so both sides are normalized in exactly one place.
        """
        return self._normalize(url)

    def _load_targets(self, target_list_path: str) -> None:
        """Load targets from CSV, build normalized map, report duplicates."""
        with open(target_list_path, "r", newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                target = row.get("target", "").strip()
                if not target:
                    continue
                normalized = self._normalize(target)
                if normalized in self.target_map:
                    print(f"WARNING: duplicate target after normalization: "
                          f"'{self.target_map[normalized]}' and '{target}' -> keeping the first")
                    continue
                self.target_map[normalized] = target
                self.normalized_targets.add(normalized)

    def _generate_prefixes(self, normalized_url: str) -> List[str]:
        """Prefixes at every / boundary (host first), ending with the whole URL."""
        parts = normalized_url.split("/")
        return ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]

    def match(self, url: str) -> MatchResult:
        """Match a URL against the target list. The longest matching prefix wins."""
        prefixes = self._generate_prefixes(self._normalize(url))
        hits = [p for p in prefixes if p in self.normalized_targets]
        if not hits:
            return MatchResult(matched=False, matched_target=None, normalized_matched_target=None)
        longest = hits[-1]
        return MatchResult(matched=True, matched_target=self.target_map[longest],
                           normalized_matched_target=longest)

    def match_batch(self, urls: List[str]) -> List[MatchResult]:
        """Match multiple URLs."""
        return [self.match(url) for url in urls]

    def all_matching_targets(self, url: str) -> List[str]:
        """
        Every target-list entry that matches this URL as a prefix, shortest first.

        Used by Task 2 to see which entries would keep matching a URL if another
        one were removed. This method is additive: `match()` is untouched and
        still returns only the single longest match.

        With the targets "example.com" and "example.com/buy":
            all_matching_targets("example.com/buy/home") -> ["example.com", "example.com/buy"]

        The slash boundary is respected: "example.com/tech" does not match
        "example.com/technology", and "news.example.com/x" is not matched by
        "example.com".
        """
        prefixes = self._generate_prefixes(self._normalize(url))
        return [self.target_map[p] for p in prefixes if p in self.normalized_targets]


def load_targets_and_match(target_list_path: str, urls: List[str], lowercase_path: bool = False) -> List[MatchResult]:
    """Convenience function."""
    matcher = TargetMatcher(target_list_path, lowercase_path)
    return matcher.match_batch(urls)


def check_logs_against_targets(matcher: "TargetMatcher", match_urls: List[str],
                               miss_urls: List[str]) -> Dict[str, List[str]]:
    """
    Data check from Section 4.12: every match-log URL must match at least one target,
    and no miss-log URL may match any. Returns the offending URLs (empty lists = pass).
    """
    return {
        "match_urls_without_target": [u for u in match_urls if not matcher.match(u).matched],
        "miss_urls_with_target": [u for u in miss_urls if matcher.match(u).matched],
    }
