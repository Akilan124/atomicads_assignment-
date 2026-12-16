"""Matcher cache correctness and mutable-return isolation tests."""
import csv

from matcher import TargetMatcher


def _matcher(tmp_path, targets=("example.com", "example.com/buy")):
    path = tmp_path / "targets.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["target"])
        writer.writerows((target,) for target in targets)
    return TargetMatcher(str(path))


def test_repeated_match_keeps_same_result(tmp_path):
    matcher = _matcher(tmp_path)
    first = matcher.match("example.com/buy/home")
    second = matcher.match("example.com/buy/home")
    assert first == second
    assert first.matched is True
    assert first.matched_target == "example.com/buy"


def test_match_returns_independent_mutable_results(tmp_path):
    matcher = _matcher(tmp_path)
    first = matcher.match("example.com/buy/home")
    first.matched_target = "corrupted"
    first.matched = False

    second = matcher.match("example.com/buy/home")
    assert second.matched is True
    assert second.matched_target == "example.com/buy"


def test_all_matching_targets_returns_independent_lists(tmp_path):
    matcher = _matcher(tmp_path)
    first = matcher.all_matching_targets("example.com/buy/home")
    first.clear()

    second = matcher.all_matching_targets("example.com/buy/home")
    assert second == ["example.com", "example.com/buy"]


def test_cache_does_not_change_prefix_boundaries(tmp_path):
    matcher = _matcher(tmp_path)
    assert matcher.all_matching_targets("example.com/buying/home") == ["example.com"]
    assert matcher.all_matching_targets("example.community/home") == []
    assert matcher.match("example.com/buy/home").matched_target == "example.com/buy"


def test_cached_normalization_is_stable(tmp_path):
    matcher = _matcher(tmp_path)
    assert matcher.normalize("http://WWW.Example.com/Buy/") == "example.com/Buy"
    assert matcher.normalize("http://WWW.Example.com/Buy/") == "example.com/Buy"


def test_caches_are_bounded(tmp_path):
    path = tmp_path / "targets.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["target"])
        writer.writerow(["example.com"])
    matcher = TargetMatcher(str(path), cache_size=2)
    for index in range(5):
        matcher.match(f"example.com/page-{index}")
        matcher.all_matching_targets(f"example.com/page-{index}")
        matcher.normalize(f"example.com/page-{index}")

    assert len(matcher._match_cache) <= 2
    assert len(matcher._all_targets_cache) <= 2
    assert len(matcher._prefix_cache) <= 2
    assert len(matcher._normalize_cache) <= 2
    assert matcher.match("example.com/page-4").matched_target == "example.com"
