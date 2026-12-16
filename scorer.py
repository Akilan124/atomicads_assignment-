"""Task 1 relevance scorer: weighted lexicon, embedding margin, and configurable fusion."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

import numpy as np

from config_loader import load_config
from url_features import DEFAULT_CONFIG_PATH, URLParser, parse_prototype_entries, resolve_positive_overrides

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
    closest_pos_topic: str = ""
    closest_neg_prototype: str = ""
    matched_phrases: List[LexiconMatch] = field(default_factory=list)
    caps_applied: List[str] = field(default_factory=list)
    review_required: bool = False
    url_score: int = 0
    content_score: Optional[int] = None
    crawl_status: str = "not_candidate"
    failure_reason: str = ""
    fusion_method: str = "weighted"
    fusion_method_requested: str = "weighted"
    fusion_fallback_reason: str = ""

def stem_plural(token: str) -> str:
    """Very light plural stripping (rates -> rate, buyers -> buyer). Applied to phrases AND text."""
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token

class PhraseLexicon:
    """Longest-first phrase matcher using the same normalization for text and phrases."""

    def __init__(self, config: dict, tokenizer: Optional[Callable[[str], List[str]]] = None):
        self.stem_plurals = config.get("tokenization", {}).get("stem_plurals", True)
        self._tokenize = tokenizer or (lambda text: text.lower().split())

        # normalised phrase -> (tier, weight, is_override, is_negative)
        self.phrases: Dict[str, Tuple[str, int, bool, bool]] = {}
        self._phrase_tokens: Dict[str, List[str]] = {}

        override_entries = resolve_positive_overrides(config, self._normalize)
        overrides = {key for _, key in override_entries}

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
        """Return matches and lexical score; primary_range bounds primary-topic matches."""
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
        prototype_config = config.get("prototypes", {})
        self.prototypes_pos, self.pos_prototype_topics = parse_prototype_entries(
            prototype_config.get("positive", []), "positive"
        )
        self.prototypes_neg, _ = parse_prototype_entries(
            prototype_config.get("negative", []), "negative"
        )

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
        dimension_getter = getattr(self.model, "get_embedding_dimension", None)
        if dimension_getter is None:
            dimension_getter = self.model.get_sentence_embedding_dimension
        dim = dimension_getter()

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

        best_pos_sim, closest_pos, closest_pos_topic = 0.0, "", ""
        if len(self.pos_embeddings) > 0:
            sims = self.pos_embeddings @ text_emb
            i = int(np.argmax(sims))
            best_pos_sim, closest_pos = float(sims[i]), self.prototypes_pos[i]
            closest_pos_topic = self.pos_prototype_topics[i]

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
            "closest_pos_topic": closest_pos_topic,
            "closest_neg_prototype": closest_neg,
        }

FUSION_METHOD_ALIASES = {
    "a": "weighted", "weighted": "weighted", "b": "noisy_or", "noisy_or": "noisy_or",
    "c": "confidence_aware_weighted", "confidence_aware_weighted": "confidence_aware_weighted",
    "d": "logistic", "logistic": "logistic",
}

def _normalise_fusion_method(value: Any) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", str(value or "weighted").lower()).strip("_")
    return FUSION_METHOD_ALIASES.get(key, key)

def _label_rows(config: dict) -> List[Mapping[str, Any]]:
    """Return explicitly supplied labelled examples; never generate labels."""
    scoring = config.get("scoring", {})
    candidates = (scoring.get("labels"), scoring.get("labeled_data"), config.get("labels"))
    for candidate in candidates:
        if isinstance(candidate, dict):
            candidate = candidate.get("examples")
        if isinstance(candidate, list):
            return [row for row in candidate if isinstance(row, Mapping)]
    return []

class _LogisticFusionModel:
    """Small deterministic logistic model fitted only to supplied labels."""

    def __init__(self, weights: np.ndarray):
        self.weights = weights

    @classmethod
    def fit(cls, rows: List[Mapping[str, Any]], learning_rate: float,
            iterations: int, l2: float) -> "_LogisticFusionModel":
        examples = []
        for row in rows:
            label = row.get("label", row.get("is_relevant", row.get("relevant")))
            if isinstance(label, bool):
                label = int(label)
            elif isinstance(label, str):
                label = {"relevant": 1, "irrelevant": 0}.get(label.strip().lower(), label)
            if label not in (0, 1):
                continue
            features = row.get("features")
            if features is None:
                features = (row.get("lexical_score"), row.get("semantic_score"))
            try:
                lexical, semantic = (float(features[0]), float(features[1]))
            except (TypeError, ValueError, IndexError):
                continue
            examples.append((lexical / 100.0, semantic / 100.0, int(label)))
        if len({label for _, _, label in examples}) < 2:
            raise ValueError("labeled data must contain both relevant and irrelevant examples")

        x = np.asarray([[lex, sem] for lex, sem, _ in examples], dtype=float)
        y = np.asarray([label for _, _, label in examples], dtype=float)
        design = np.column_stack((np.ones(len(x)), x))
        weights = np.zeros(design.shape[1], dtype=float)
        for _ in range(max(1, iterations)):
            logits = np.clip(design @ weights, -30.0, 30.0)
            probabilities = 1.0 / (1.0 + np.exp(-logits))
            gradient = (design.T @ (probabilities - y)) / len(x)
            gradient[1:] += l2 * weights[1:]
            weights -= learning_rate * gradient
            if not np.all(np.isfinite(weights)):
                raise ValueError("logistic fit did not converge")
        return cls(weights)

    def predict(self, lexical_score: int, semantic_score: int) -> int:
        features = np.asarray([1.0, lexical_score / 100.0, semantic_score / 100.0])
        logit = float(np.clip(features @ self.weights, -30.0, 30.0))
        return int(round(100.0 / (1.0 + np.exp(-logit))))

class FusionScorer:
    """Configurable fusion with exclusion caps, overrides, and conflict flags.

    ``scoring.fusion_method`` accepts weighted (backward-compatible default),
    noisy_or, confidence_aware_weighted, or logistic. Logistic requires explicit
    labels and otherwise falls back to weighted.
    """

    def __init__(self, config: dict):
        scoring = config.get("scoring", {})
        self.w_sem = max(0.0, float(scoring.get("w_sem", 0.6)))
        self.w_lex = max(0.0, float(scoring.get("w_lex", 0.4)))
        self.strong_cap = scoring.get("strong_cap", 25)
        self.weak_cap = scoring.get("weak_cap", 55)
        self.domain_only_cap = scoring.get("domain_only_cap", 55)

        requested_raw = scoring.get("fusion_method", config.get("fusion_method", "weighted"))
        self.requested_method = _normalise_fusion_method(requested_raw)
        self.method = self.requested_method
        self.fallback_reason = ""
        self.logistic_model: Optional[_LogisticFusionModel] = None

        if self.method not in {"weighted", "noisy_or", "confidence_aware_weighted", "logistic"}:
            self.method = "weighted"
            self.fallback_reason = f"unsupported fusion method: {requested_raw}"
        elif self.method == "logistic":
            rows = _label_rows(config)
            if not rows:
                self.method = "weighted"
                self.fallback_reason = "logistic requires explicit labeled data"
            else:
                logistic = scoring.get("logistic", {}) if isinstance(scoring.get("logistic", {}), dict) else {}
                try:
                    self.logistic_model = _LogisticFusionModel.fit(
                        rows,
                        learning_rate=float(logistic.get("learning_rate", 0.05)),
                        iterations=int(logistic.get("iterations", 1000)),
                        l2=float(logistic.get("l2", 0.01)),
                    )
                except (TypeError, ValueError) as exc:
                    self.method = "weighted"
                    self.fallback_reason = str(exc)

    @staticmethod
    def _lexical_confidence(matches: List[LexiconMatch]) -> float:
        confidence = {"strong": 1.0, "medium": 0.65, "weak": 0.35}
        return max((confidence.get(match.tier, 0.0) for match in matches
                    if not match.is_negative), default=0.0)

    def _confidence_weighted_score(self, lexical_score: int, semantic_score: int,
                                   weighted_score: float,
                                   matches: List[LexiconMatch],
                                   semantic_confidence: Optional[float]) -> float:
        sem_confidence = (max(0.0, min(1.0, semantic_score / 100.0))
                          if semantic_confidence is None
                          else max(0.0, min(1.0, semantic_confidence)))
        lex_confidence = self._lexical_confidence(matches)
        effective_weight = self.w_sem * sem_confidence + self.w_lex * lex_confidence
        if effective_weight <= 0:
            return weighted_score
        adjusted = (self.w_sem * semantic_score * sem_confidence
                    + self.w_lex * lexical_score * lex_confidence) / effective_weight
        return min(weighted_score, adjusted)

    def score(self, lexical_score: int, semantic_score: int,
              lexicon_matches: List[LexiconMatch],
              is_opaque: bool, has_path_evidence: bool,
              semantic_confidence: Optional[float] = None) -> Tuple[int, ScorerAudit]:
        """Apply configured fusion and exclusion rules."""
        audit = ScorerAudit(
            lexical_score=lexical_score,
            semantic_score=semantic_score,
            matched_phrases=lexicon_matches,
            fusion_method=self.method,
            fusion_method_requested=self.requested_method,
            fusion_fallback_reason=self.fallback_reason,
        )

        weighted_score = self.w_sem * semantic_score + self.w_lex * lexical_score
        if self.method == "noisy_or":
            semantic_probability = max(0.0, min(1.0, semantic_score / 100.0))
            lexical_probability = max(0.0, min(1.0, lexical_score / 100.0))
            score = 100.0 * (1.0 - (1.0 - semantic_probability) * (1.0 - lexical_probability))
        elif self.method == "confidence_aware_weighted":
            score = self._confidence_weighted_score(
                lexical_score, semantic_score, weighted_score,
                lexicon_matches, semantic_confidence,
            )
        elif self.method == "logistic" and self.logistic_model is not None:
            score = float(self.logistic_model.predict(lexical_score, semantic_score))
        else:
            score = weighted_score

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
            config = load_config(config_path)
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
        margin = float(emb.get("margin", 0.0))
        margin_max = max(float(getattr(self.embedding, "margin_max", 0.25)), 1e-12)
        semantic_confidence = max(0.0, min(1.0, abs(margin) / margin_max))

        final_score, audit = self.fusion.score(
            lexical_score, semantic_score, matches, is_opaque,
            has_path_evidence=len(matches) > 0,
            semantic_confidence=semantic_confidence,
        )

        audit.best_pos_sim = emb["best_pos_sim"]
        audit.best_neg_sim = emb["best_neg_sim"]
        audit.margin = emb["margin"]
        audit.closest_pos_prototype = emb["closest_pos_prototype"]
        audit.closest_pos_topic = emb.get("closest_pos_topic", "")
        audit.closest_neg_prototype = emb["closest_neg_prototype"]

        # Rule 4: positive and negative prototypes almost equally close -> flag for review
        if abs(emb["margin"]) < self.conflict_margin:
            audit.review_required = True
            audit.caps_applied.append("embedding_contradiction")

        return final_score, audit
