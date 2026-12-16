"""Offline regressions for Task 1 review fixes.

No test in this file uses the network or loads an embedding model.
"""
from __future__ import annotations

import copy

import numpy as np
import pytest
import yaml

from outputs import REVIEWER_TOPICS, build_reason, infer_topics
from scorer import FusionScorer, LexiconMatch, RelevanceScorer, ScorerAudit
from url_features import DEFAULT_CONFIG_PATH


@pytest.fixture(scope="module")
def campaign_config():
    with open(DEFAULT_CONFIG_PATH, "r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


PRODUCTION_PROTOTYPE_TOPICS = (
    "New construction",
    "New construction",
    "Mortgage",
    "Home buying",
    "Home improvement",
    "Home improvement",
    "Home buying",
    "Housing market",
)


@pytest.fixture(scope="module")
def variant_config(campaign_config):
    """Config with the reviewed phrase variants the lead will add."""
    config = copy.deepcopy(campaign_config)
    strong = config["positive_phrases"]["strong"]
    strong["phrases"].extend([
        "homebuyer",
        "first time buyer",
        "preapproval",
        "pre-approval",
        "mortgage prequalification",
    ])
    config["positive_phrases"]["medium"]["phrases"].extend([
        "homeowner",
        "builder warranty",
        "first home checklist",
        "fixed vs adjustable",
        "housing affordability",
    ])
    config.setdefault("scoring", {})["fusion_method"] = "weighted"
    return config


def test_every_configured_override_resolves_as_primary_positive_match(campaign_config):
    scorer = RelevanceScorer(config=campaign_config)

    for override in campaign_config["positive_overrides"]:
        key = " ".join(scorer.parser.tokenize_text(override))
        assert key in scorer.lexicon.phrases
        tier, weight, is_override, is_negative = scorer.lexicon.phrases[key]
        assert tier
        assert weight > 0
        assert is_override
        assert not is_negative

        slug = "-".join(override.lower().split())
        features = scorer.parser.parse(f"a.com/{slug}")
        matches, _ = scorer.lexicon.match(features.meaningful_path_tokens, features.slug_tokens)
        match = next(match for match in matches if match.phrase == key)
        assert match.is_override
        assert match.is_primary


def test_unresolvable_override_fails_scorer_startup(campaign_config):
    config = copy.deepcopy(campaign_config)
    config["positive_overrides"].append("configured but absent positive phrase")

    with pytest.raises(ValueError, match="positive override"):
        RelevanceScorer(config=config)


def test_all_production_prototypes_use_explicit_reviewer_topics(campaign_config):
    entries = campaign_config["prototypes"]["positive"]
    assert len(entries) == len(PRODUCTION_PROTOTYPE_TOPICS)
    scorer = RelevanceScorer(config=campaign_config)
    texts = [entry["text"] for entry in entries]

    class OneHotModel:
        def encode(self, sentences, **kwargs):
            return np.asarray([
                [1.0 if sentence == text else 0.0 for text in texts]
                for sentence in sentences
            ])

    scorer.embedding.model = OneHotModel()
    scorer.embedding.pos_embeddings = np.eye(len(texts))
    scorer.embedding.neg_embeddings = np.zeros((1, len(texts)))

    for entry, expected_topic in zip(entries, PRODUCTION_PROTOTYPE_TOPICS):
        assert entry["topic"] == expected_topic
        assert expected_topic in REVIEWER_TOPICS
        index = scorer.embedding.prototypes_pos.index(entry["text"])
        assert scorer.embedding.pos_prototype_topics[index] == expected_topic
        _, embedding_audit = scorer.embedding.score(entry["text"])
        assert embedding_audit["closest_pos_topic"] == expected_topic

        audit = ScorerAudit(
            url_score=80,
            semantic_score=80,
            closest_pos_prototype=entry["text"],
            closest_pos_topic=expected_topic,
        )
        assert infer_topics(audit) == [expected_topic]


def test_mortgage_prototype_topic_uses_explicit_metadata(campaign_config):
    scorer = RelevanceScorer(config=campaign_config)
    prototype = next(
        text for text in scorer.embedding.prototypes_pos
        if "mortgage options" in text.lower()
    )
    index = scorer.embedding.prototypes_pos.index(prototype)
    topic = scorer.embedding.pos_prototype_topics[index]

    audit = ScorerAudit(
        url_score=80,
        semantic_score=80,
        closest_pos_prototype=prototype,
        closest_pos_topic=topic,
    )
    assert topic == "Mortgage"
    assert infer_topics(audit) == ["Mortgage"]


class OfflineEmbedding:
    """Deterministic embedding stand-in; no model or network required."""

    margin_max = 0.25

    DOMAIN_SCORES = {
        "smalltownhomeblog.com": (50, "This page provides a guide to the home buying process", "Home buying"),
        "mortgagehelpdesk.org": (50, "This page explains mortgage options and financing", "Mortgage"),
        "budgetmortgageblog.org": (50, "This page explains mortgage options and financing", "Mortgage"),
        "nar realtor": (80, "This page discusses housing market trends and home pricing", "Housing market"),
        "nahb": (80, "This page discusses housing market trends and home pricing", "Housing market"),
        "newhomesource": (80, "This page shows new construction homes for sale", "New construction"),
        "builderwatch.info": (50, "This page shows new construction homes for sale", "New construction"),
        "realtor.com": (50, "This page provides a guide to the home buying process", "Home buying"),
        "zillow.com": (80, "This page explains mortgage options and financing", "Mortgage"),
    }

    def score(self, scored_text):
        semantic_score, prototype, topic = (
            50, "This page provides a guide to the home buying process", "Home buying"
        )
        for domain, values in self.DOMAIN_SCORES.items():
            if domain in scored_text:
                semantic_score, prototype, topic = values
                break
        margin = semantic_score / 400.0
        return semantic_score, {
            "best_pos_sim": 0.8,
            "best_neg_sim": 0.8 - margin,
            "margin": margin,
            "closest_pos_prototype": prototype,
            "closest_pos_topic": topic,
            "closest_neg_prototype": "",
        }


@pytest.mark.parametrize(
    ("url", "expected_topic"),
    [
        ("smalltownhomeblog.com/buying/first-home-checklist", "Home buying"),
        ("mortgagehelpdesk.org/guides/fixed-vs-adjustable", "Mortgage"),
        ("budgetmortgageblog.org/loan/preapproval-steps", "Mortgage"),
        ("nar.realtor/research-and-statistics", "Housing market"),
        ("nahb.org/blog", "Housing market"),
        ("newhomesource.com/resourcecenter", "New construction"),
        ("builderwatch.info/new-homes/builder-warranty", "New construction"),
        ("realtor.com/advice/buy/first-time-homebuyer-guide", "Home buying"),
        ("zillow.com/learn/mortgage-preapproval", "Mortgage"),
    ],
)
def test_named_examples_are_deterministic_and_offline(variant_config, url, expected_topic):
    scorer = RelevanceScorer(config=variant_config)
    scorer.embedding = OfflineEmbedding()
    features = scorer.parser.parse(url)

    score, audit = scorer.score_url(features)
    reason = build_reason(audit)
    repeat_score, repeat_audit = scorer.score_url(features)
    repeat_reason = build_reason(repeat_audit)

    assert score >= 40
    assert expected_topic in infer_topics(audit)
    assert expected_topic in reason
    assert "This page" not in reason
    assert len(reason) <= 240
    assert (repeat_score, repeat_reason) == (score, reason)


@pytest.mark.parametrize(
    ("url", "expected_phrase"),
    [
        ("a.com/homebuyer-guide", "home buyer"),
        ("a.com/home-buyer-guide", "home buyer"),
        ("a.com/preapproval", "pre approval"),
        ("a.com/pre-approval", "pre approval"),
        ("a.com/pre approval", "pre approval"),
        ("a.com/homeowner", "homeowner"),
        ("a.com/first-time-buyer", "first time buyer"),
        ("a.com/mortgage-prequalification", "mortgage pre qualification"),
        ("a.com/new-construction", "new construction"),
        ("a.com/builder-warranty", "builder warranty"),
        ("a.com/housing-affordability", "housing affordability"),
        ("a.com/housing-market", "housing market"),
    ],
)
def test_lexicon_and_tokenization_variants(variant_config, url, expected_phrase):
    scorer = RelevanceScorer(config=variant_config)
    features = scorer.parser.parse(url)
    matches, _ = scorer.lexicon.match(features.meaningful_path_tokens, features.slug_tokens)
    assert expected_phrase in {match.phrase for match in matches}


def test_contextual_phrase_precedes_generic_warranty(variant_config):
    config = copy.deepcopy(variant_config)
    config["positive_phrases"] = {
        "strong": {"weight": 60, "phrases": ["builder warranty"]},
        "medium": {"weight": 35, "phrases": []},
        "weak": {"weight": 15, "phrases": ["warranty"]},
    }
    config["positive_overrides"] = []
    scorer = RelevanceScorer(config=config)
    features = scorer.parser.parse("a.com/builder-warranty")
    matches, lexical_score = scorer.lexicon.match(
        features.meaningful_path_tokens, features.slug_tokens
    )

    assert [match.phrase for match in matches] == ["builder warranty"]
    assert lexical_score == 60


def test_variants_do_not_create_broad_single_token_terms(variant_config):
    scorer = RelevanceScorer(config=variant_config)
    for url in ("a.com/buyer", "a.com/home", "a.com/mortgage", "a.com/construction"):
        features = scorer.parser.parse(url)
        matches, lexical_score = scorer.lexicon.match(
            features.meaningful_path_tokens, features.slug_tokens
        )
        assert matches == []
        assert lexical_score == 0


def fusion_config(method=None, labels=None):
    config = {
        "scoring": {
            "w_sem": 0.6,
            "w_lex": 0.4,
            "strong_cap": 25,
            "weak_cap": 55,
            "domain_only_cap": 55,
        }
    }
    if method is not None:
        config["scoring"]["fusion_method"] = method
    if labels is not None:
        config["scoring"]["labels"] = labels
    return config


def test_fusion_method_defaults_to_backward_compatible_weighted():
    fusion = FusionScorer(fusion_config())
    score, audit = fusion.score(40, 50, [], False, False)
    assert score == 46
    assert audit.fusion_method == "weighted"


def test_weighted_fusion_uses_configured_weights():
    fusion = FusionScorer(fusion_config("weighted"))
    score, audit = fusion.score(40, 50, [], False, False)
    assert score == 46
    assert audit.fusion_method == "weighted"


def test_noisy_or_fusion_is_explicitly_configurable():
    fusion = FusionScorer(fusion_config("noisy_or"))
    score, audit = fusion.score(40, 50, [], False, False)
    assert score == 70
    assert audit.fusion_method == "noisy_or"


def test_confidence_aware_weighted_cannot_inflate_weighted_score():
    fusion = FusionScorer(fusion_config("confidence_aware_weighted"))
    match = LexiconMatch("home buyer", "strong", 40, 0, 1)
    score, audit = fusion.score(40, 50, [match], False, True)
    assert score <= 46
    assert audit.fusion_method == "confidence_aware_weighted"


def test_logistic_without_labels_falls_back_without_fabricating_labels():
    fusion = FusionScorer(fusion_config("logistic"))
    score, audit = fusion.score(40, 50, [], False, False)
    assert score == 46
    assert audit.fusion_method == "weighted"
    assert audit.fusion_method_requested == "logistic"
    assert "labeled data" in audit.fusion_fallback_reason


def test_logistic_uses_only_explicit_label_rows():
    labels = [
        {"lexical_score": 0, "semantic_score": 0, "label": 0},
        {"lexical_score": 100, "semantic_score": 100, "label": 1},
        {"lexical_score": 0, "semantic_score": 100, "label": 0},
        {"lexical_score": 100, "semantic_score": 0, "label": 0},
    ]
    fusion = FusionScorer(fusion_config("logistic", labels))
    score, audit = fusion.score(40, 50, [], False, False)
    assert 0 <= score <= 100
    assert audit.fusion_method == "logistic"
    assert not audit.fusion_fallback_reason


def test_homeowner_maps_to_home_improvement_topic():
    audit = ScorerAudit(
        url_score=50,
        matched_phrases=[LexiconMatch("homeowner", "medium", 35, 0, 0)],
    )
    assert infer_topics(audit) == ["Home improvement"]


def test_low_score_reason_does_not_borrow_misleading_semantic_topic():
    audit = ScorerAudit(
        url_score=10,
        semantic_score=10,
        closest_pos_prototype="This page explains mortgage options and financing",
        closest_pos_topic="Mortgage",
    )
    reason = build_reason(audit)
    assert "Mortgage" not in reason
    assert "This page" not in reason
    assert "no clear topic" in reason


def test_reason_uses_only_short_reviewer_topics():
    audit = ScorerAudit(
        url_score=80,
        semantic_score=80,
        closest_pos_prototype="This page explains mortgage options and financing",
        closest_pos_topic="Mortgage",
    )
    reason = build_reason(audit)
    assert reason == "URL: topic: Mortgage"
    assert "This page" not in reason
    assert len(reason) < 100
