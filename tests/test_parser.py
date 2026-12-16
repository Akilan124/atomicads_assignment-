"""
Unit tests for URL parser (url_features.py).
Tests per Section 4.2 and 4.3 of architecture.
"""
import pytest
from url_features import URLParser, parse_url


class TestURLParser:
    """Test URL parsing and normalization."""

    @pytest.fixture
    def parser(self):
        return URLParser("config/campaign.yaml")

    def test_basic_parsing(self, parser):
        """Test basic URL parsing."""
        features = parser.parse("example.com/real-estate/first-time-home-buyer-guide")
        assert features.domain == "example.com"
        assert "real" in features.section_tokens
        assert "estate" in features.section_tokens
        assert "first" in features.slug_tokens
        assert "time" in features.slug_tokens
        assert "home" in features.slug_tokens
        assert "buyer" in features.slug_tokens
        assert "guide" in features.slug_tokens

    def test_no_scheme_www(self, parser):
        """URLs have no scheme, www, query per assignment."""
        features = parser.parse("example.com/path")
        assert features.domain == "example.com"

        features = parser.parse("www.example.com/path")
        assert features.domain == "example.com"

    def test_uppercase_scheme_is_parsed(self, parser):
        """HTTP(S) scheme case does not change the parsed host or path."""
        features = parser.parse("HTTPS://WWW.EXAMPLE.COM/Real-Estate/Guide")
        assert features.domain == "example.com"
        assert features.path_segments == ["Real-Estate", "Guide"]

    def test_subdomain_preserved(self, parser):
        """Subdomains stay distinct (Section 4.2)."""
        features = parser.parse("news.example.com/article")
        assert features.domain == "news.example.com"
        assert "news" in features.domain_words

    def test_trailing_slash_removed(self, parser):
        """Trailing slashes removed."""
        f1 = parser.parse("example.com/path/")
        f2 = parser.parse("example.com/path")
        assert f1.domain == f2.domain
        assert f1.path_segments == f2.path_segments

    def test_extensions_removed(self, parser):
        """File extensions removed from tokens."""
        features = parser.parse("example.com/article.html")
        # "html" should be removed by remove_patterns
        assert "html" not in features.all_path_tokens
        assert "html" not in features.meaningful_path_tokens
        # "article" is a generic token, so it's filtered out
        # This is expected behavior - generic tokens don't count as meaningful

    def test_dates_and_ids_removed(self, parser):
        """Dates and long numeric IDs removed."""
        features = parser.parse("example.com/2026/11/15/article-123456")
        # Years, months, days, long IDs should be filtered
        assert "2026" not in features.meaningful_path_tokens
        assert "11" not in features.meaningful_path_tokens
        assert "15" not in features.meaningful_path_tokens
        assert "123456" not in features.meaningful_path_tokens

    def test_hashes_removed(self, parser):
        """Hash-like tokens removed."""
        # Use a proper hex hash (8+ chars)
        features = parser.parse("example.com/video/a1b2c3d4")
        assert "a1b2c3d4" not in features.meaningful_path_tokens

    def test_generic_tokens_not_meaningful(self, parser):
        """Generic tokens (article, video, news, story) don't count as meaningful."""
        features = parser.parse("example.com/article/first-time-buyer")
        assert "article" not in features.meaningful_path_tokens
        assert "first" in features.meaningful_path_tokens

    def test_opaque_flag(self, parser):
        """Opaque flag: fewer than 2 meaningful path tokens."""
        # Opaque: only generic tokens
        features = parser.parse("example.com/video/x8bk2a1")
        assert features.is_opaque == True

        # Not opaque: has meaningful tokens
        features = parser.parse("example.com/real-estate/guide")
        assert features.is_opaque == False

    def test_stop_words_dropped(self, parser):
        """Stop words dropped from tokens."""
        features = parser.parse("example.com/the-best-home-for-you")
        assert "the" not in features.all_path_tokens
        assert "for" not in features.all_path_tokens
        assert "best" in features.all_path_tokens
        assert "home" in features.all_path_tokens
        assert "you" not in features.all_path_tokens

    def test_keep_words_never_dropped(self, parser):
        """Keep words (buy, sell, new, mortgage, rent) never dropped."""
        features = parser.parse("example.com/buy-new-home")
        assert "buy" in features.all_path_tokens
        assert "new" in features.all_path_tokens

    def test_scored_text_template(self, parser):
        """Scored text follows template: '{section} {slug}. site: {domain}'."""
        features = parser.parse("builder.com/communities/miami/floor-plans")
        assert "communities miami" in features.scored_text
        assert "floor plans" in features.scored_text
        assert "site: builder" in features.scored_text

    def test_opaque_scored_text(self, parser):
        """Opaque URL scored text is essentially domain."""
        features = parser.parse("example.com/video/x8bk2a1")
        # Should have domain in scored text
        assert "example" in features.scored_text or "site: example" in features.scored_text

    def test_malformed_url(self, parser):
        """Handle malformed/encoded URLs."""
        features = parser.parse("example.com/path%20with%20spaces")
        # Should not crash
        assert features.domain == "example.com"

    def test_empty_path(self, parser):
        """Handle domain-only URL."""
        features = parser.parse("example.com")
        assert features.path_segments == []
        assert features.is_opaque == True


class TestParseURLFunction:
    """Test convenience function."""

    def test_parse_url(self):
        features = parse_url("example.com/test")
        assert isinstance(features.domain, str)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])