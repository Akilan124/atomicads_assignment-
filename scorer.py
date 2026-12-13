"""
Relevance scorer for Task 1.
Implements Sections 4.4, 4.5, 4.6 of the architecture:
- Weighted phrase lexicon (longest-first, overlap-suppressed, each phrase once)
- Embedding margin (best positive prototype minus best negative prototype)
- Fusion, exclusion caps, primary-topic overrides, conflict flags
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
import yaml

from url_features import URLParser, DEFAULT_CONFIG_PATH

try:
    from sentence_transformers import SentenceTransformer
    HAS_ST = True
except ImportError:
    HAS_ST = False
    SentenceTransformer = object  # type: ignore

SEGMENT_BREAK = "|"  # inserted between title / each heading so a phrase cannot span them


@dataclass
class LexiconMatch:
    """A matched phrase from the lexicon."""
    phrase: str
    tier: str  # strong, medium, weak
    weight: int
    start_pos: int
    end_pos: int
    is_override: bool = False
    is_primary: bool = False
    is_negative: bool = False


@dataclass
class ScorerAudit:
    """Audit fields for a scored URL."""
    lexical_score: int = 0
    semantic_score: int = 0
    best_pos_sim: float = 0.0
    best_neg_sim: float = 0.0
    margin: float = 0.0
    closest_pos_prototype: str = ""
    closest_neg_prototype: str = ""
    matched_phrases: List[LexiconMatch] = field(default_factory=list)
    caps_applied: List[str] = field(default_factory=list)
    review_required: bool = False
    url_score: int = 0
    content_score: Optional[int] = None
    crawl_status: str = "not_candidate"
    failure_reason: str = ""


def stem_plural(token: str) -> str:
    """Very light plural stripping (rates -> rate, buyers -> buyer). Applied to phrases AND text."""
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


class PhraseLexicon:
    """
    Weighted phrase lexicon with longest-first matching and overlap suppression (Section 4.4).

    Phrases are normalised with the same tokenizer as the text they are matched against
    (stop words and generic tokens removed, plurals stripped), so a phrase such as
    "move in ready" can actually match the URL tokens "move", "ready".
    """

    def __init__(self, config: dict, tokenizer: Optional[Callable[[str], List[str]]] = None):
        self.stem_plurals = config.get("tokenization", {}).get("stem_plurals", True)
        self._tokenize = tokenizer or (lambda text: text.lower().split())

        # normalised phrase -> (tier, weight, is_override, is_negative)
        self.phrases: Dict[str, Tuple[str, int, bool, bool]] = {}
        self._phrase_tokens: Dict[str, List[str]] = {}

        overrides = {" ".join(self._normalize(p)) for p in config.get("positive_overrides", [])}

        for is_negative, groups in ((False, config.get("positive_phrases", {})),
                                    (True, config.get("negative_phrases", {}))):
            for tier, data in groups.items():
                weight = data.get("weight", 0)
                for raw in data.get("phrases", []):
                    tokens = self._normalize(raw)
                    if not tokens:
                        print(f"WARNING: lexicon phrase '{raw}' is empty after cleaning; ignored")
                        continue
                    if len(raw.split()) > 1 and len(tokens) == 1:
                        print(f"WARNING: lexicon phrase '{raw}' reduces to the single token '{tokens[0]}'")
                    key = " ".join(tokens)
                    existing = self.phrases.get(key)
                    if existing and existing[3] and not is_negative:
                        print(f"WARNING: phrase '{raw}' clashes with a negative phrase; negative kept")
                        continue
                    self.phrases[key] = (tier, weight, (key in overrides) and not is_negative, is_negative)
                    self._phrase_tokens[key] = tokens

        # Longest first (by token count); on equal length a negative phrase goes first so it wins ties
        self.sorted_phrases = sorted(
            self.phrases,
            key=lambda p: (-len(self._phrase_tokens[p]), not self.phrases[p][3], -len(p), p),
        )

    def _normalize(self, text: str) -> List[str]:
        tokens = self._tokenize(text)
        return [stem_plural(t) for t in tokens] if self.stem_plurals else list(tokens)

    def match(self, path_tokens: List[str], slug_tokens: Optional[List[str]] = None,
              primary_range: Optional[Tuple[int, int]] = None) -> Tuple[List[LexiconMatch], int]:
        """
        Match phrases against cleaned tokens. Returns (matches, lexical_score).

        primary_range = (lo, hi): a match is "primary" when it lies entirely inside tokens[lo:hi].
        If not given, the primary region is the slug (the last len(slug_tokens) tokens).
        """
        tokens = [stem_plural(t) for t in path_tokens] if self.stem_plurals else list(path_tokens)

        if primary_range is None:
            n_slug = len(slug_tokens) if slug_tokens else 0
            primary_range = (len(tokens) - n_slug, len(tokens)) if n_slug else (0, 0)
        lo, hi = primary_range

        matches: List[LexiconMatch] = []
        consumed = set()  # token positions already used by a longer phrase

        for phrase in self.sorted_phrases:
            ptoks = self._phrase_tokens[phrase]
            size = len(ptoks)
            for start in range(len(tokens) - size + 1):
                if tokens[start:start + size] != ptoks:
                    continue
                positions = set(range(start, start + size))
                if positions & consumed:
                    continue  # a longer phrase already owns these tokens
                tier, weight, is_override, is_negative = self.phrases[phrase]
                matches.append(LexiconMatch(
                    phrase=phrase, tier=tier, weight=weight,
                    start_pos=start, end_pos=start + size - 1,
                    is_override=is_override, is_negative=is_negative,
                    is_primary=(lo <= start and start + size <= hi),
                ))
                consumed |= positions
                break  # each distinct phrase counts once

        # Opaque slug: a phrase counts as primary only if it is the only topical evidence in the path
        if primary_range == (0, 0) and len(matches) == 1:
            matches[0].is_primary = True

        lexical_score = min(100, sum(m.weight for m in matches if not m.is_negative))
        return matches, lexical_score


class EmbeddingScorer:
    """Embedding margin scorer (Section 4.5)."""

    def __init__(self, config: dict):
        self.model_name = config.get("embedding_model", "sentence-transformers/all-MiniLM-L6-v2")
        self.prototypes_pos = config.get("prototypes", {}).get("positive", [])
        self.prototypes_neg = config.get("prototypes", {}).get("negative", [])

        self.model: Optional["SentenceTransformer"] = None
        self.pos_embeddings: Optional[np.ndarray] = None
        self.neg_embeddings: Optional[np.ndarray] = None
        self._text_cache: Dict[str, np.ndarray] = {}

        scoring = config.get("scoring", {})
        self.margin_min = scoring.get("margin_min", 0.0)
        self.margin_max = scoring.get("margin_max", 0.25)

    def load_model(self) -> None:
        """Load the embedding model and embed the prototypes once."""
        if not HAS_ST:
            raise RuntimeError("sentence-transformers not installed. Run: pip install sentence-transformers")
        self.model = SentenceTransformer(self.model_name)
        dim = self.model.get_sentence_embedding_dimension()

        def embed(sentences: List[str]) -> np.ndarray:
            if not sentences:
                return np.zeros((0, dim))
            return self.model.encode(sentences, normalize_embeddings=True)

        self.pos_embeddings = embed(self.prototypes_pos)
        self.neg_embeddings = embed(self.prototypes_neg)

    def precompute(self, texts: List[str], batch_size: int = 64) -> None:
        """Embed all unique texts in batches (much faster than one call per URL)."""
        if self.model is None:
            self.load_model()
        todo = [t for t in dict.fromkeys(texts) if t not in self._text_cache]
        if not todo:
            return
        vectors = self.model.encode(todo, normalize_embeddings=True, batch_size=batch_size)
        self._text_cache.update(zip(todo, vectors))

    def _embed(self, text: str) -> np.ndarray:
        if text not in self._text_cache:
            self.precompute([text])
        return self._text_cache[text]

    def score(self, scored_text: str) -> Tuple[int, Dict]:
        """Returns (semantic_score, audit_dict) for one text."""
        if self.model is None:
            self.load_model()
        text_emb = self._embed(scored_text)

        best_pos_sim, closest_pos = 0.0, ""
        if len(self.pos_embeddings) > 0:
            sims = self.pos_embeddings @ text_emb
            i = int(np.argmax(sims))
            best_pos_sim, closest_pos = float(sims[i]), self.prototypes_pos[i]

        best_neg_sim, closest_neg = 0.0, ""
        if len(self.neg_embeddings) > 0:
            sims = self.neg_embeddings @ text_emb
            i = int(np.argmax(sims))
            best_neg_sim, closest_neg = float(sims[i]), self.prototypes_neg[i]

        margin = best_pos_sim - best_neg_sim

        # Linear map margin -> 0..100 (placeholder, refit from reviewed labels)
        span = self.margin_max - self.margin_min
        semantic_score = int(round(100 * min(1.0, max(0.0, (margin - self.margin_min) / span))))

        return semantic_score, {
            "best_pos_sim": best_pos_sim,
            "best_neg_sim": best_neg_sim,
            "margin": margin,
            "closest_pos_prototype": closest_pos,
            "closest_neg_prototype": closest_neg,
        }


class FusionScorer:
    """Fusion, exclusion caps, primary-topic overrides, conflict flags (Section 4.6)."""

    def __init__(self, config: dict):
        scoring = config.get("scoring", {})
        self.w_sem = scoring.get("w_sem", 0.6)
        self.w_lex = scoring.get("w_lex", 0.4)
        self.strong_cap = scoring.get("strong_cap", 25)
        self.weak_cap = scoring.get("weak_cap", 55)
        self.domain_only_cap = scoring.get("domain_only_cap", 55)

    def score(self, lexical_score: int, semantic_score: int,
              lexicon_matches: List[LexiconMatch],
              is_opaque: bool, has_path_evidence: bool) -> Tuple[int, ScorerAudit]:
        """Apply fusion and rules 1-3 and 5. Returns (final_score, audit)."""
        audit = ScorerAudit(lexical_score=lexical_score, semantic_score=semantic_score,
                            matched_phrases=lexicon_matches)

        score = self.w_sem * semantic_score + self.w_lex * lexical_score

        neg_strong = [m for m in lexicon_matches if m.is_negative and m.tier == "strong"]
        neg_weak = [m for m in lexicon_matches if m.is_negative and m.tier != "strong"]
        pos_strong = [m for m in lexicon_matches if not m.is_negative and m.tier == "strong"]
        overrides = [m for m in lexicon_matches if m.is_override]

        if neg_strong:
            # Rule 1: no positive evidence, override included, can bypass a strong negative
            score = min(score, self.strong_cap)
            audit.caps_applied.append(f"strong_negative_cap_{self.strong_cap}")
            if pos_strong or overrides:  # contradictory evidence goes to a human
                audit.review_required = True
                audit.caps_applied.append("conflict_strong_pos_vs_strong_neg")
        elif neg_weak:
            # Rule 2: only a PRIMARY-topic override can bypass a weak negative
            if any(m.is_primary for m in overrides):
                audit.caps_applied.append("weak_negative_bypassed_by_primary_override")
            else:
                score = min(score, self.weak_cap)
                audit.caps_applied.append(f"weak_negative_cap_{self.weak_cap}")
                if overrides or pos_strong:
                    audit.review_required = True
                    audit.caps_applied.append("conflict_weak_neg_with_pos_evidence")

        # Rule 5: the domain alone never lifts a URL out of the review band
        if is_opaque and not has_path_evidence:
            score = min(score, self.domain_only_cap)
            audit.caps_applied.append(f"domain_only_cap_{self.domain_only_cap}")

        audit.url_score = int(round(max(0, min(100, score))))
        return audit.url_score, audit


class RelevanceScorer:
    """Main scorer combining lexicon, embedding and fusion."""

    def __init__(self, config_path: str = DEFAULT_CONFIG_PATH, config: Optional[dict] = None):
        if config is None:
            with open(config_path, "r") as f:
                config = yaml.safe_load(f)
        self.config = config

        scoring = config.get("scoring", {})
        self.conflict_margin = scoring.get("conflict_margin", 0.05)
        self.content_max_words = scoring.get("content_max_words", 300)

        self.parser = URLParser(config=config)  # shared tokenizer for phrases and crawled text
        self.lexicon = PhraseLexicon(config, tokenizer=self.parser.tokenize_text)
        self.embedding = EmbeddingScorer(config)
        self.fusion = FusionScorer(config)

    def score_url(self, url_features, is_crawl: bool = False, title: str = "",
                  headings: Optional[List[str]] = None, body_text: str = "",
                  h1: Optional[List[str]] = None) -> Tuple[int, ScorerAudit]:
        """
        Score a URL (URL-only) or a crawled page (Section 4.10).

        Crawled evidence split: lexicon, caps and overrides see title and headings only;
        the embedding also sees an excerpt of the body text.
        """
        headings = headings or []

        if is_crawl:
            tokenize = self.parser.tokenize_text

            def with_breaks(texts: List[str]) -> List[str]:
                """Tokens of each text, followed by a break so no phrase spans two headings."""
                out: List[str] = []
                for text in texts:
                    out += tokenize(text) + [SEGMENT_BREAK]
                return out

            title_t, h1_t = with_breaks([title]), with_breaks(h1 or [])
            lexicon_tokens = title_t + h1_t + with_breaks(headings)
            primary_range = (0, len(title_t) + len(h1_t))  # primary topic = title or H1
            body_excerpt = " ".join(body_text.split()[:self.content_max_words])
            semantic_text = " ".join([title] + headings + [body_excerpt])
            is_opaque = False  # the domain-only cap is a URL-only rule
            matches, lexical_score = self.lexicon.match(lexicon_tokens, primary_range=primary_range)
        else:
            semantic_text = url_features.scored_text
            is_opaque = url_features.is_opaque
            matches, lexical_score = self.lexicon.match(url_features.meaningful_path_tokens,
                                                        url_features.slug_tokens)

        semantic_score, emb = self.embedding.score(semantic_text)

        final_score, audit = self.fusion.score(lexical_score, semantic_score, matches,
                                               is_opaque, has_path_evidence=len(matches) > 0)

        audit.best_pos_sim = emb["best_pos_sim"]
        audit.best_neg_sim = emb["best_neg_sim"]
        audit.margin = emb["margin"]
        audit.closest_pos_prototype = emb["closest_pos_prototype"]
        audit.closest_neg_prototype = emb["closest_neg_prototype"]

        # Rule 4: positive and negative prototypes almost equally close -> flag for review
        if abs(emb["margin"]) < self.conflict_margin:
            audit.review_required = True
            audit.caps_applied.append("embedding_contradiction")

        return final_score, audit


if __name__ == "__main__":
    from url_features import parse_url

    test_url = "example.com/real-estate/first-time-home-buyer-guide"
    scorer = RelevanceScorer()
    score, audit = scorer.score_url(parse_url(test_url))
    print(f"URL: {test_url}\nScore: {score}\nLexical: {audit.lexical_score}  Semantic: {audit.semantic_score}")
    print(f"Margin: {audit.margin:.4f}\nMatches: {[m.phrase for m in audit.matched_phrases]}")
    print(f"Caps: {audit.caps_applied}\nReview: {audit.review_required}")
