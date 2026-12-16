"""
URL parsing and normalization for Task 1 relevance scoring.
Implements Section 4.2 and 4.3 of the architecture.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

from config_loader import load_config

# Resolved from this file so the code runs from any working directory.
DEFAULT_CONFIG_PATH = str(Path(__file__).resolve().parent / "config" / "campaign.yaml")

# Common URL compounds that otherwise survive as one unrelated token. These are
# tokenization rules, not relevance terms: a phrase still needs to be present in
# the lexicon before it can affect a score.
DEFAULT_COMPOUND_TOKENS = {
    "homebuyer": ("home", "buyer"),
    "homebuilder": ("home", "builder"),
    "preapproval": ("pre", "approval"),
    "prequalification": ("pre", "qualification"),
}


def resolve_positive_overrides(
    config: dict,
    normalize: Callable[[str], List[str]],
) -> List[Tuple[str, str]]:
    """Normalize overrides and reject any that cannot resolve positively."""
    override_entries: List[Tuple[str, str]] = []
    for raw_override in config.get("positive_overrides", []):
        if not isinstance(raw_override, str):
            raise ValueError("positive overrides must be phrase strings")
        tokens = normalize(raw_override)
        if not tokens:
            raise ValueError(f"positive override '{raw_override}' is empty after normalization")
        override_entries.append((raw_override, " ".join(tokens)))

    positive_keys = set()
    negative_keys = set()
    for is_negative, groups in (
        (False, config.get("positive_phrases", {})),
        (True, config.get("negative_phrases", {})),
    ):
        for data in groups.values():
            for raw in data.get("phrases", []):
                tokens = normalize(raw)
                if not tokens:
                    continue
                key = " ".join(tokens)
                (negative_keys if is_negative else positive_keys).add(key)

    unresolved = [
        raw for raw, key in override_entries
        if key not in positive_keys or key in negative_keys
    ]
    if unresolved:
        raise ValueError(
            "positive override(s) do not resolve to positive lexicon phrases: "
            + ", ".join(unresolved)
        )
    return override_entries


def parse_prototype_entries(
    entries: Iterable[object],
    kind: str,
) -> Tuple[List[str], List[str]]:
    """Parse prototype text and optional explicit topic metadata."""
    texts: List[str] = []
    topics: List[str] = []
    for entry in entries:
        if isinstance(entry, Mapping):
            text = str(entry.get("text", "")).strip()
            topic = str(entry.get("topic", "")).strip()
        elif isinstance(entry, str):
            text, topic = entry.strip(), ""
        else:
            raise ValueError(f"{kind} prototype entries must be text strings or mappings")
        if not text:
            raise ValueError(f"{kind} prototype text cannot be empty")
        texts.append(text)
        topics.append(topic)
    return texts, topics


@dataclass
class URLFeatures:
    """Extracted features from a URL."""
    original_url: str
    domain: str
    domain_words: List[str]
    path_segments: List[str]
    section_tokens: List[str]
    slug_tokens: List[str]
    all_path_tokens: List[str]
    meaningful_path_tokens: List[str]
    is_opaque: bool
    scored_text: str


class URLParser:
    """Parse and normalize URLs into meaningful tokens."""

    def __init__(self, config_path: str = DEFAULT_CONFIG_PATH, config: Optional[dict] = None):
        if config is None:
            config = load_config(config_path)
        self.config = config

        tok_config = self.config.get("tokenization", {})
        self.stop_words = set(tok_config.get("stop_words", []))
        self.keep_words = set(tok_config.get("keep_words", []))
        self.generic_tokens = set(tok_config.get("generic_tokens", []))
        self.remove_patterns = [re.compile(p) for p in tok_config.get("remove_patterns", [])]
        self.compound_tokens = self._load_compound_tokens(tok_config.get("compound_tokens", {}))
        self.opaque_threshold = self.config.get("scoring", {}).get("opaque_token_threshold", 2)
        self.include_domain = self.config.get("include_domain_in_text", True)
        self.text_template = self.config.get("text_template", "{section_tokens} {slug_tokens}. site: {domain_words}")

    @staticmethod
    def _load_compound_tokens(raw: dict) -> dict:
        """Load configured compound expansions over safe built-in defaults."""
        compounds = {key: tuple(value) for key, value in DEFAULT_COMPOUND_TOKENS.items()}
        for key, value in (raw or {}).items():
            if isinstance(value, str):
                expansion = tuple(value.lower().split())
            elif isinstance(value, (list, tuple)):
                expansion = tuple(str(part).lower() for part in value)
            else:
                expansion = ()
            compounds[str(key).lower()] = expansion
        return compounds

    def _clean_token(self, token: str, filter_generic: bool = True) -> Optional[str]:
        """Clean a single token, return None if it should be dropped."""
        if not token:
            return None

        # Check remove patterns
        for pattern in self.remove_patterns:
            if pattern.match(token):
                return None

        # Lowercase for comparison
        token_lower = token.lower()

        # Keep words never dropped
        if token_lower in self.keep_words:
            return token_lower

        # Drop stop words
        if token_lower in self.stop_words:
            return None

        # Drop generic tokens (optional, for domain words we keep them)
        if filter_generic and token_lower in self.generic_tokens:
            return None

        return token_lower

    def _expand_compound(self, token: str) -> List[str]:
        """Expand known compounds, including simple plural forms."""
        expansion = self.compound_tokens.get(token)
        if expansion is None and len(token) > 4 and token.endswith("s"):
            singular = token[:-1]
            singular_expansion = self.compound_tokens.get(singular)
            if singular_expansion:
                expansion = singular_expansion[:-1] + (singular_expansion[-1] + "s",)
        return list(expansion or (token,))

    def _clean_tokens(self, tokens: List[str], filter_generic: bool = True) -> List[str]:
        """Clean tokens, then expand known compounds."""
        cleaned: List[str] = []
        for token in tokens:
            clean = self._clean_token(token, filter_generic=filter_generic)
            if clean:
                cleaned.extend(self._expand_compound(clean))
        return cleaned

    def tokenize_text(self, text: str) -> List[str]:
        """
        Tokenize free text (a lexicon phrase or crawled title/headings) with the
        SAME cleaning as URL path tokens, so phrases and text always compare like with like.
        """
        parts = re.split(r"[^a-z0-9]+", text.lower())
        return self._clean_tokens([p for p in parts if p])

    def _split_segment(self, segment: str) -> List[str]:
        """Split a path segment on / - _ ."""
        # Split on separators
        parts = re.split(r"[/\-_\.\s]+", segment)
        return [p for p in parts if p]

    def _extract_domain_words(self, domain: str) -> List[str]:
        """Extract meaningful words from domain."""
        # Remove TLD - keep all parts except common TLDs and www
        parts = domain.split(".")
        # Keep only the main domain part (not TLD, not www)
        # Common TLDs to filter out
        tlds = {"com", "org", "net", "io", "co", "us", "edu", "gov", "uk", "ca", "au", "de", "fr", "jp", "cn", "in"}
        main_parts = [p for p in parts if p not in ("www",) and p not in tlds]
        words = []
        for part in main_parts:
            words.extend(self._split_segment(part))
        # For domain words, don't filter generic tokens (subdomains like "news" are meaningful)
        return self._clean_tokens(words, filter_generic=False)

    def parse(self, url: str) -> URLFeatures:
        """Parse a URL into features."""
        original = url.strip()

        # Add a scheme if missing for urlparse; HTTP(S) scheme case is ignored.
        scheme, separator, rest = original.partition("://")
        if separator and scheme.lower() in ("http", "https"):
            parsed = urlparse(f"{scheme.lower()}://{rest}")
        else:
            parsed = urlparse("https://" + original)

        domain = parsed.netloc.lower()
        # Remove www.
        if domain.startswith("www."):
            domain = domain[4:]

        path = parsed.path
        # Remove leading/trailing slashes
        path = path.strip("/")

        # Split path into segments
        path_segments = [s for s in path.split("/") if s] if path else []

        # Extract domain words
        domain_words = self._extract_domain_words(domain)

        # Process path segments into tokens
        all_path_tokens = []
        section_tokens = []
        slug_tokens = []

        for i, segment in enumerate(path_segments):
            seg_tokens = self._split_segment(segment)
            cleaned = self._clean_tokens(seg_tokens)
            all_path_tokens.extend(cleaned)

            if i < len(path_segments) - 1:
                section_tokens.extend(cleaned)
            else:
                slug_tokens.extend(cleaned)

        # Meaningful tokens = non-generic path tokens
        meaningful_path_tokens = [t for t in all_path_tokens if t not in self.generic_tokens]

        # Opaque check: fewer than threshold meaningful tokens in path
        is_opaque = len(meaningful_path_tokens) < self.opaque_threshold

        # Build scored text from template
        section_str = " ".join(section_tokens) if section_tokens else ""
        slug_str = " ".join(slug_tokens) if slug_tokens else ""
        domain_str = " ".join(domain_words) if domain_words else ""

        if self.include_domain:
            scored_text = self.text_template.format(
                section_tokens=section_str,
                slug_tokens=slug_str,
                domain_words=domain_str
            ).strip()
        else:
            scored_text = f"{section_str} {slug_str}".strip()

        # Clean up extra spaces
        scored_text = re.sub(r"\s+", " ", scored_text).strip()

        return URLFeatures(
            original_url=original,
            domain=domain,
            domain_words=domain_words,
            path_segments=path_segments,
            section_tokens=section_tokens,
            slug_tokens=slug_tokens,
            all_path_tokens=all_path_tokens,
            meaningful_path_tokens=meaningful_path_tokens,
            is_opaque=is_opaque,
            scored_text=scored_text
        )


def parse_url(url: str, config_path: str = DEFAULT_CONFIG_PATH) -> URLFeatures:
    """Convenience function to parse a single URL."""
    parser = URLParser(config_path)
    return parser.parse(url)


if __name__ == "__main__":
    # Quick test
    test_urls = [
        "example.com/real-estate/first-time-home-buyer-guide",
        "news.example.com/video/x8bk2a1",
        "builder.com/communities/miami/lakeside/floor-plans",
        "recipes.com/kitchen-remodel-ideas",
        "realtor.com/article/8823491",
    ]

    parser = URLParser()
    for url in test_urls:
        features = parser.parse(url)
        print(f"URL: {url}")
        print(f"  Domain: {features.domain}")
        print(f"  Domain words: {features.domain_words}")
        print(f"  Path segments: {features.path_segments}")
        print(f"  Section tokens: {features.section_tokens}")
        print(f"  Slug tokens: {features.slug_tokens}")
        print(f"  Meaningful tokens: {features.meaningful_path_tokens}")
        print(f"  Opaque: {features.is_opaque}")
        print(f"  Scored text: {features.scored_text}")
        print()