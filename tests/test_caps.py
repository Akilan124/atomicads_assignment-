"""
Unit tests for fusion, caps, overrides (scorer.py FusionScorer).
Tests per Section 4.6 of architecture.
"""
import pytest
from scorer import FusionScorer, LexiconMatch


def create_test_config():
    return {
        "scoring": {
            "w_sem": 0.6,
            "w_lex": 0.4,
            "strong_cap": 25,
            "weak_cap": 55,
            "domain_only_cap": 55,
        },
        "positive_phrases": {
            "strong": {"weight": 60, "phrases": ["first time home buyer", "mortgage rate"]},
            "medium": {"weight": 35, "phrases": ["kitchen remodel", "home renovation"]},
            "weak": {"weight": 15, "phrases": ["home design"]},
        },
        "negative_phrases": {
            "strong": {"weight": 100, "phrases": ["recipe", "cooking"]},
            "weak": {"weight": 50, "phrases": ["diy craft"]},
        },
        "positive_overrides": ["kitchen remodel", "home renovation"],
    }


class TestFusionScorer:
    """Test fusion and cap logic."""

    @pytest.fixture
    def fusion(self):
        return FusionScorer(create_test_config())

    @pytest.fixture
    def config(self):
        return create_test_config()

    def make_match(self, phrase, tier, weight, is_override=False, is_primary=False, is_negative=False):
        return LexiconMatch(
            phrase=phrase, tier=tier, weight=weight,
            start_pos=0, end_pos=0, is_override=is_override, is_primary=is_primary,
            is_negative=is_negative
        )

    def test_strong_negative_caps_at_strong_cap(self, fusion, config):
        """Strong negative present -> score capped at strong_cap (25)."""
        matches = [
            self.make_match("recipe", "strong", 100, is_negative=True),  # negative
            self.make_match("first time home buyer", "strong", 60),  # positive
        ]
        score, audit = fusion.score(
            lexical_score=60, semantic_score=80,
            lexicon_matches=matches,
            is_opaque=False, has_path_evidence=True
        )
        assert score == 25
        assert "strong_negative_cap_25" in audit.caps_applied

    def test_strong_negative_no_override_bypass(self, fusion, config):
        """Strong negative cap CANNOT be bypassed by any positive, including override."""
        matches = [
            self.make_match("recipe", "strong", 100, is_negative=True),  # strong negative
            self.make_match("kitchen remodel", "medium", 35, is_override=True, is_primary=True),  # override
        ]
        score, audit = fusion.score(
            lexical_score=35, semantic_score=80,
            lexicon_matches=matches,
            is_opaque=False, has_path_evidence=True
        )
        # Should still be capped at 25
        assert score == 25
        assert "strong_negative_cap_25" in audit.caps_applied

    def test_strong_negative_with_strong_positive_flags_review(self, fusion, config):
        """Strong negative + strong positive -> review_required."""
        matches = [
            self.make_match("recipe", "strong", 100, is_negative=True),
            self.make_match("first time home buyer", "strong", 60),
        ]
        score, audit = fusion.score(
            lexical_score=60, semantic_score=80,
            lexicon_matches=matches,
            is_opaque=False, has_path_evidence=True
        )
        assert audit.review_required == True
        assert "conflict_strong_pos_vs_strong_neg" in audit.caps_applied

    def test_weak_negative_caps_at_weak_cap(self, fusion, config):
        """Weak negative (no strong) -> score capped at weak_cap (55)."""
        matches = [
            self.make_match("diy craft", "weak", 50, is_negative=True),  # weak negative
            self.make_match("home design", "weak", 15),  # positive
        ]
        # Base = 0.6*90 + 0.4*15 = 54 + 6 = 60 -> capped at 55
        score, audit = fusion.score(
            lexical_score=15, semantic_score=90,
            lexicon_matches=matches,
            is_opaque=False, has_path_evidence=True
        )
        assert score == 55
        assert "weak_negative_cap_55" in audit.caps_applied

    def test_weak_negative_primary_override_bypasses(self, fusion, config):
        """Weak negative + primary-topic override -> NO cap."""
        matches = [
            self.make_match("diy craft", "weak", 50, is_negative=True),  # weak negative
            self.make_match("kitchen remodel", "medium", 35, is_override=True, is_primary=True),  # primary override
        ]
        score, audit = fusion.score(
            lexical_score=35, semantic_score=80,
            lexicon_matches=matches,
            is_opaque=False, has_path_evidence=True
        )
        # Base = 0.6*80 + 0.4*35 = 48 + 14 = 62, no cap
        assert score == 62
        assert "weak_negative_bypassed_by_primary_override" in audit.caps_applied

    def test_weak_negative_non_primary_override_capped(self, fusion, config):
        """Weak negative + non-primary override -> still capped."""
        matches = [
            self.make_match("diy craft", "weak", 50, is_negative=True),
            self.make_match("kitchen remodel", "medium", 35, is_override=True, is_primary=False),  # NOT primary
        ]
        score, audit = fusion.score(
            lexical_score=35, semantic_score=80,
            lexicon_matches=matches,
            is_opaque=False, has_path_evidence=True
        )
        assert score == 55
        assert "weak_negative_cap_55" in audit.caps_applied
        assert audit.review_required == True
        assert "conflict_weak_neg_with_pos_evidence" in audit.caps_applied

    def test_weak_negative_strong_positive_flags_review(self, fusion, config):
        """Weak negative + strong positive (non-override) -> capped + review."""
        matches = [
            self.make_match("diy craft", "weak", 50, is_negative=True),
            self.make_match("first time home buyer", "strong", 60),  # strong positive
        ]
        score, audit = fusion.score(
            lexical_score=60, semantic_score=80,
            lexicon_matches=matches,
            is_opaque=False, has_path_evidence=True
        )
        assert score == 55
        assert audit.review_required == True

    def test_no_negative_no_cap(self, fusion, config):
        """No negative evidence -> score = base."""
        matches = [
            self.make_match("first time home buyer", "strong", 60),
            self.make_match("mortgage rate", "strong", 60),
        ]
        score, audit = fusion.score(
            lexical_score=100, semantic_score=90,
            lexicon_matches=matches,
            is_opaque=False, has_path_evidence=True
        )
        # Base = 0.6*90 + 0.4*100 = 54 + 40 = 94
        assert score == 94
        assert len(audit.caps_applied) == 0

    def test_domain_only_cap_opaque_no_path_evidence(self, fusion, config):
        """Opaque URL with no lexicon hit -> domain_only_cap (55)."""
        matches = []  # No lexicon hits
        score, audit = fusion.score(
            lexical_score=0, semantic_score=80,
            lexicon_matches=matches,
            is_opaque=True, has_path_evidence=False
        )
        # Base = 0.6*80 + 0 = 48, capped at 55 -> 48 (not capped since 48 < 55)
        # But if semantic was higher...
        score2, audit2 = fusion.score(
            lexical_score=0, semantic_score=100,
            lexicon_matches=matches,
            is_opaque=True, has_path_evidence=False
        )
        # Base = 60, capped at 55
        assert score2 == 55
        assert "domain_only_cap_55" in audit2.caps_applied

    def test_domain_only_not_opaque_no_cap(self, fusion, config):
        """Non-opaque URL with no lexicon hit -> no domain_only_cap."""
        matches = []
        score, audit = fusion.score(
            lexical_score=0, semantic_score=100,
            lexicon_matches=matches,
            is_opaque=False, has_path_evidence=False
        )
        assert score == 60  # base = 0.6*100
        assert "domain_only_cap_55" not in audit.caps_applied

    def test_score_clipped_0_100(self, fusion, config):
        """Final score clipped to 0-100."""
        matches = [self.make_match("first time home buyer", "strong", 60)]
        score, audit = fusion.score(
            lexical_score=100, semantic_score=100,
            lexicon_matches=matches,
            is_opaque=False, has_path_evidence=True
        )
        assert score == 100

        # Negative base
        score, audit = fusion.score(
            lexical_score=0, semantic_score=0,
            lexicon_matches=[],
            is_opaque=False, has_path_evidence=True
        )
        assert score == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])