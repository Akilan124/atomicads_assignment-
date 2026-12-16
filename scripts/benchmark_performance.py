"""Reproducible matcher and Task 2 performance benchmark.

Run:
    python scripts/benchmark_performance.py --data-dir data --output-dir outputs

The comparison disables matcher caching for the baseline. It also compares
Task 2's repeated prefix scans with the indexed implementation. Every result
is a local timing measurement; no network or embedding model is used.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from matcher import TargetMatcher  # noqa: E402
from task2_rules import Task2Index, aggregate_covered  # noqa: E402


class UncachedMatcher:
    """Baseline matcher with the pre-cache lookup path, for an honest comparison."""

    def __init__(self, target_list_path: str, lowercase_path: bool = False):
        self.lowercase_path = lowercase_path
        self.target_map = {}
        self.normalized_targets = set()
        with open(target_list_path, newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                target = (row.get("target") or "").strip()
                if target:
                    normalized = self._normalize(target)
                    self.target_map[normalized] = target
                    self.normalized_targets.add(normalized)

    def _normalize(self, url: str) -> str:
        value = url.strip()
        scheme, separator, rest = value.partition("://")
        if separator and scheme.lower() in ("http", "https"):
            value = rest
        value = value.split("#", 1)[0].split("?", 1)[0]
        host, _, path = value.partition("/")
        host = host.lower()
        if host.startswith("www."):
            host = host[4:]
        if self.lowercase_path:
            path = path.lower()
        path = path.rstrip("/")
        return f"{host}/{path}" if path else host

    def normalize(self, url: str) -> str:
        return self._normalize(url)

    def _prefixes(self, url: str):
        normalized = self.normalize(url)
        parts = normalized.split("/")
        return ["/".join(parts[:index]) for index in range(1, len(parts) + 1)]

    def match(self, url: str):
        hits = [prefix for prefix in self._prefixes(url)
                if prefix in self.normalized_targets]
        if not hits:
            return None
        longest = hits[-1]
        return self.target_map[longest]

    def all_matching_targets(self, url: str):
        return [self.target_map[prefix] for prefix in self._prefixes(url)
                if prefix in self.normalized_targets]


def read_csv(path: Path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_targets(path: Path, targets):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["target"])
        writer.writerows((target,) for target in targets)


def benchmark_matcher(target_path: Path, urls, cache_size: int, repeats: int,
                      cached: bool):
    samples = []
    for _ in range(repeats):
        matcher = (TargetMatcher(str(target_path), lowercase_path=False,
                                 cache_size=cache_size)
                   if cached else UncachedMatcher(str(target_path)))
        start = time.perf_counter()
        for url in urls:
            matcher.match(url)
        samples.append(time.perf_counter() - start)
    median = statistics.median(samples)
    return {
        "seconds_median": median,
        "seconds_min": min(samples),
        "lookups_per_second": len(urls) / median,
    }


def benchmark_task2(target_path: Path, records, cache_size: int, indexed: bool,
                    cached: bool):
    matcher = (TargetMatcher(str(target_path), lowercase_path=False,
                             cache_size=cache_size)
               if cached else UncachedMatcher(str(target_path)))
    start = time.perf_counter()
    # Index construction is part of the indexed workload, not free setup.
    index = Task2Index(records, [], matcher) if indexed else None
    checksum = 0
    with target_path.open(newline="", encoding="utf-8") as handle:
        targets = [row["target"] for row in csv.DictReader(handle)]
    for target in targets:
        checksum += aggregate_covered(
            target, records, matcher, index)["url_count"]
    return {
        "seconds": time.perf_counter() - start,
        "checksum": checksum,
    }


def synthetic_workload(temp_dir: Path):
    targets = [f"site{i}.example/section{i}" for i in range(1000)]
    target_path = temp_dir / "targets.csv"
    write_targets(target_path, targets)
    records = []
    for index in range(10000):
        target = targets[index % len(targets)]
        records.append({
            "url": f"{target}/page-{index}",
            "sampled_count": 10,
            "score": 20,
            "scored_from": "url",
            "matched_target": target,
            "band": "irrelevant",
            "uncertain": False,
            "review_required": False,
            "crawl_status": "not_candidate",
            "is_opaque": False,
        })
    return target_path, records


def output_sizes(output_dir: Path):
    sizes = {}
    for name in ("scored_misses.csv", "audit.jsonl"):
        path = output_dir / name
        if name.endswith(".csv"):
            rows = len(read_csv(path))
        else:
            with path.open(encoding="utf-8") as handle:
                rows = max(0, sum(1 for line in handle if line.strip()) - 1)
        sizes[name] = {
            "bytes": path.stat().st_size,
            "rows": rows,
            "bytes_per_row": path.stat().st_size / rows if rows else None,
        }
    return sizes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--output-dir", default="outputs")
    parser.add_argument("--cache-size", type=int, default=50000)
    parser.add_argument("--json-out")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    output_dir = Path(args.output_dir)
    target_path = data_dir / "target_list.csv"
    base_match = read_csv(data_dir / "match_log.csv")
    repeated = [row["url"] for row in base_match] * 500
    unique = [f"site{i}.example/path/{i}/article-{i}" for i in range(50000)]

    result = {
        "matcher_repeated": {
            "lookups": len(repeated),
            "before_cache_disabled": benchmark_matcher(
                target_path, repeated, cache_size=0, repeats=5, cached=False),
            "after_bounded_cache": benchmark_matcher(
                target_path, repeated, cache_size=args.cache_size, repeats=5, cached=True),
        },
        "matcher_unique": {
            "lookups": len(unique),
            "before_cache_disabled": benchmark_matcher(
                target_path, unique, cache_size=0, repeats=3, cached=False),
            "after_bounded_cache": benchmark_matcher(
                target_path, unique, cache_size=args.cache_size, repeats=3, cached=True),
        },
    }

    with tempfile.TemporaryDirectory(prefix="atomicads-benchmark-") as temp:
        synthetic_path, records = synthetic_workload(Path(temp))
        result["task2_synthetic"] = {
            "targets": 1000,
            "records": 10000,
            "before_cache_disabled_no_index": benchmark_task2(
                synthetic_path, records, cache_size=0, indexed=False, cached=False),
            "after_cache_no_index": benchmark_task2(
                synthetic_path, records, cache_size=args.cache_size, indexed=False, cached=True),
            "after_cache_task2_index": benchmark_task2(
                synthetic_path, records, cache_size=args.cache_size, indexed=True, cached=True),
        }

    result["current_sizes"] = output_sizes(output_dir)
    rendered = json.dumps(result, indent=2)
    print(rendered)
    if args.json_out:
        Path(args.json_out).write_text(rendered + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
