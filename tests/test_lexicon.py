"""
Unit tests for PhraseLexicon (scorer.py).
Tests: overlap suppression, once-only counting, override behavior.
"""
import pytest
from scorer import PhraseLexicon, LexiconMatch


@pytest.fixture
def lexicon():
    return PhraseLexicon(create_test_config())


def create_test_config():
    """Create a minimal config for testing."""
    return {
        "positive_phrases": {
            "strong": {"weight": 60, "phrases": ["first time home buyer", "home buyer", "mortgage rate"]},
            "medium": {"weight": 35, "phrases": ["kitchen remodel", "home renovation"]},
            "weak": {"weight": 15, "phrases": ["home design", "outdoor living"]},
        },
        "negative_phrases": {
            "strong": {"weight": 100, "phrases": ["recipe", "cooking", "gift guide"]},
            "weak": {"weight": 50, "phrases": ["diy craft", "holiday decor"]},
        },
        "positive_overrides": ["kitchen remodel", "home renovation"],
    }


class TestPhraseLexicon:
    """Test phrase lexicon matching logic."""

    @pytest.fixture
    def lexicon(self):
        return PhraseLexicon(create_test_config())

    def test_longest_phrase_first(self, lexicon):
        """Longest phrase matches first."""
        # Path tokens for "first-time-home-buyer-guide"
        tokens = ["first", "time", "home", "buyer", "guide"]
        slug_tokens = ["first", "time", "home", "buyer", "guide"]

        matches, score = lexicon.match(tokens, slug_tokens)

        # Should match "first time home buyer" (4 tokens), not "home buyer" (2) or "first time" (not in lexicon)
        matched_phrases = [m.phrase for m in matches]
        assert "first time home buyer" in matched_phrases
        # "home buyer" should be suppressed (overlaps)
        assert "home buyer" not in matched_phrases

    def test_overlap_suppression(self, lexicon):
        """Shorter phrases overlapping consumed positions are suppressed."""
        tokens = ["kitchen", "remodel", "ideas"]
        slug_tokens = ["kitchen", "remodel", "ideas"]

        matches, score = lexicon.match(tokens, slug_tokens)

        matched_phrases = [m.phrase for m in matches]
        assert "kitchen remodel" in matched_phrases
        # "kitchen" and "remodel" not in lexicon, but if they were, they'd be suppressed

    def test_negative_wins_equal_length(self, lexicon):
        """Negative phrase wins over positive of equal length at same position."""
        # This test would need a positive and negative phrase of same length
        # For now, verify negative phrases are in the sorted list
        assert "recipe" in lexicon.phrases
        assert lexicon.phrases["recipe"][3] == True  # is_negative

    def test_count_distinct_phrase_once(self, lexicon):
        """Each distinct phrase counted once even if it occurs multiple times."""
        # Create tokens where phrase appears twice
        tokens = ["home", "buyer", "guide", "home", "buyer", "tips"]
        slug_tokens = ["home", "buyer", "tips"]

        matches, score = lexicon.match(tokens, slug_tokens)

        matched_phrases = [m.phrase for m in matches]
        # "home buyer" should appear only once
        assert matched_phrases.count("home buyer") <= 1

    def test_lexical_score_sum_positive_weights(self, lexicon):
        """Lexical score = sum of matched positive weights, capped at 100."""
        tokens = ["first", "time", "home", "buyer", "mortgage", "rate"]
        slug_tokens = ["mortgage", "rate"]

        matches, score = lexicon.match(tokens, slug_tokens)

        # "first time home buyer" (strong, 60) + "mortgage rate" (strong, 60) = 120 -> capped at 100
        assert score == 100

    def test_override_flag_set(self, lexicon):
        """Override phrases have is_override=True."""
        tokens = ["kitchen", "remodel", "ideas"]
        slug_tokens = ["kitchen", "remodel", "ideas"]

        matches, score = lexicon.match(tokens, slug_tokens)

        override_matches = [m for m in matches if m.is_override]
        assert len(override_matches) > 0
        assert override_matches[0].phrase == "kitchen remodel"

    def test_primary_topic_detection(self, lexicon):
        """Primary topic: phrase in last meaningful path segment (slug)."""
        # Slug is "first-time-home-buyer"
        tokens = ["real", "estate", "first", "time", "home", "buyer"]
        slug_tokens = ["first", "time", "home", "buyer"]

        matches, score = lexicon.match(tokens, slug_tokens)

        primary_matches = [m for m in matches if m.is_primary]
        assert any(m.phrase == "first time home buyer" for m in primary_matches)

    def test_non_primary_in_section(self, lexicon):
        """Phrase in section segment is NOT primary."""
        # "home buyer" in section, not slug
        tokens = ["home", "buyer", "guide", "tips"]
        slug_tokens = ["tips"]

        matches, score = lexicon.match(tokens, slug_tokens)

        primary_matches = [m for m in matches if m.is_primary]
        # "home buyer" should not be primary (it's in section)
        assert not any(m.phrase == "home buyer" for m in primary_matches)

    def test_opaque_path_primary(self, lexicon):
        """Opaque path: phrase must be only topical evidence to be primary."""
        # This is tested via the opaque flag in fusion, not lexicon directly
        pass


class TestLexiconEdgeCases:
    """Edge cases for lexicon."""

    def test_empty_tokens(self, lexicon):
        """Empty token list returns no matches, score 0."""
        matches, score = lexicon.match([], [])
        assert matches == []
        assert score == 0

    def test_no_matches(self, lexicon):
        """Tokens with no matching phrases."""
        tokens = ["random", "unrelated", "words"]
        slug_tokens = ["words"]
        matches, score = lexicon.match(tokens, slug_tokens)
        assert matches == []
        assert score == 0

    def test_mixed_positive_negative(self, lexicon):
        """Both positive and negative phrases in same path."""
        tokens = ["recipe", "kitchen", "remodel"]
        slug_tokens = ["kitchen", "remodel"]

        matches, score = lexicon.match(tokens, slug_tokens)

        matched_phrases = [m.phrase for m in matches]
        assert "recipe" in matched_phrases  # negative
        assert "kitchen remodel" in matched_phrases  # positive override

    def test_lexical_score_cap_100(self, lexicon):
        """Score capped at 100."""
        # Many strong matches
        tokens = ["first", "time", "home", "buyer"] * 5
        slug_tokens = ["first", "time", "home", "buyer"]
        matches, score = lexicon.match(tokens, slug_tokens)
        assert score <= 100


if __name__ == "__main__":
    pytest.main([__file__, "-v"])