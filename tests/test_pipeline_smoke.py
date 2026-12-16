"""
End-to-end smoke test on a tiny synthetic dataset. The embedding model and the network are
replaced by fakes, so it runs offline. It checks wiring and output contracts only: it says
nothing about scoring quality.
"""
import csv
import json

import yaml
import pytest

import main
from crawler import Crawler, CrawlResult
from scorer import EmbeddingScorer
from url_features import DEFAULT_CONFIG_PATH

TARGETS = ["homes.com/buying", "foodsite.com", "mixed.com/news"]
MATCH = [("homes.com/buying/first-time-home-buyers-guide", 40),
         ("foodsite.com/recipes/chicken-soup", 30),
         ("mixed.com/news/x8bk2a1", 20),
         ("mixed.com/news/mortgage-rates-today", 10)]
MISS = [("other.com/kitchen-remodel-ideas", 25),
        ("other.com/video/123456789", 15),
        ("sports.com/nfl-scores", 5)]


def write_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def fake_score(self, text):
    pos = any(w in text for w in ("home", "mortgage", "kitchen"))
    margin = 0.3 if pos else 0.0
    return (100 if pos else 0), {"best_pos_sim": margin, "best_neg_sim": 0.0, "margin": margin,
                                 "closest_pos_prototype": "p", "closest_neg_prototype": "n"}


def fake_fetch(self, url, target):
    return CrawlResult(url=url, status="success", http_status=200, title="Mortgage rates explained",
                       h1=["Mortgage rates explained"], headings=["Mortgage rates explained"],
                       body_text="word " * 80, word_count=80, scored_from="crawl")


def test_pipeline_runs_and_outputs_are_valid(tmp_path, monkeypatch):
    monkeypatch.setattr(EmbeddingScorer, "precompute", lambda self, texts, batch_size=64: None)
    monkeypatch.setattr(EmbeddingScorer, "score", fake_score)
    monkeypatch.setattr(Crawler, "_fetch_uncached", fake_fetch)
    monkeypatch.setattr(main, "TIMINGS", {})

    data = tmp_path / "data"
    data.mkdir()
    write_csv(data / "target_list.csv", ["target"], [[t] for t in TARGETS])
    write_csv(data / "match_log.csv", ["url", "sampled_count"], MATCH)
    write_csv(data / "miss_log.csv", ["url", "sampled_count"], MISS)

    with open(DEFAULT_CONFIG_PATH) as f:
        config = yaml.safe_load(f)
    config["crawl"]["budget_total"] = 2  # fewer than the candidates, so some are skipped
    cfg_path = tmp_path / "campaign.yaml"
    cfg_path.write_text(yaml.safe_dump(config))

    out = tmp_path / "out"
    results = main.run_pipeline(str(data), str(out), str(cfg_path), str(tmp_path / "cache"))

    assert results["validation"]["valid"], results["validation"]["errors"]
    assert results["recommendation_validation"]["valid"], \
        results["recommendation_validation"]["errors"]
    for name in ("scored_matches.csv", "scored_misses.csv", "audit.jsonl", "crawl_report.json",
                 "evaluation_report.json", "review_sample.csv", "data_profile.md", "run_report.json",
                 "recommendations.csv", "task1_recommendations.csv",
                 "task1_recommendation_report.md", "task1_manifest.json",
                 "task2_manifest.json", "task3_manifest.json",
                 "final_manifest.json"):
        assert (out / name).exists(), name
    assert results["task3"]["validation"]["valid"]
    assert results["final"]["validation"]["valid"]

    # The final file keeps the assignment schema and lowercase actions.
    rec_rows = list(csv.DictReader(open(out / "recommendations.csv")))
    assert list(rec_rows[0].keys()) == ["target", "action", "level", "score", "url_count",
                                        "sampled_count", "reason"] if rec_rows else True
    assert {r["action"] for r in rec_rows} <= {"add", "remove"}

    # Task 1's legacy diagnostic file stays separate.
    task1_rows = list(csv.DictReader(open(out / "task1_recommendations.csv")))
    assert {r["action"] for r in task1_rows} <= {"ADD", "EXPAND", "REMOVE", "REVIEW"}

    rows = list(csv.DictReader(open(out / "scored_matches.csv")))
    assert [r["url"] for r in rows] == [u for u, _ in MATCH]
    assert {r["scored_from"] for r in rows + list(csv.DictReader(open(out / "scored_misses.csv")))} \
        <= {"url", "crawl", "crawl_failed"}
    assert rows[1]["score"] and int(rows[1]["score"]) <= 25  # recipe page capped

    run_report = json.loads((out / "run_report.json").read_text())
    assert run_report["matcher_data_check"]["passed"]
    assert run_report["recommendation_validation_passed"]
    assert sum(run_report["recommendation_action_counts"].values()) == len(task1_rows)
    assert sum(run_report["final_action_counts"].values()) == len(rec_rows)
    counts = run_report["crawl_status_counts"]
    assert counts["success"] == 2 and counts["skipped_budget"] >= 0
    assert sum(counts.values()) == len(MATCH) + len(MISS)

    # skipped candidates keep scored_from=url (never crawl_failed)
    audits = [json.loads(l) for l in open(out / "audit.jsonl")][1:]
    for a in audits:
        if a["crawl_status"] == "skipped_budget":
            row = next(r for r in rows + list(csv.DictReader(open(out / "scored_misses.csv")))
                       if r["url"] == a["url"])
            assert row["scored_from"] == "url"

    # A failed Task 2 stage blocks finalization and removes a stale final file.
    (out / "recommendations.csv").write_text("stale\n", encoding="utf-8")
    monkeypatch.setattr(main, "step9_match_audit", lambda *args: {
        "ran": False,
        "validation": {"valid": False, "errors": ["Task 2 failed on purpose"],
                       "warnings": []},
        "input_validation": {"valid": False, "errors": ["Task 2 failed on purpose"],
                             "warnings": []},
        "decision_counts": {}, "targets_evaluated": 0, "recommendation_count": 0,
        "review_count": 0, "audit_rows": 0, "files": [],
    })
    failed = main.run_pipeline(str(data), str(out), str(cfg_path), str(tmp_path / "cache"))
    assert not failed["final"]["validation"]["valid"]
    assert not (out / "recommendations.csv").exists()


def test_pipeline_invalidates_downstream_artifacts_before_config_load(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    stale_files = (
        "recommendations.csv",
        "task1_manifest.json",
        "final_manifest.json",
        "task2_recommendations.csv",
        "task2_manifest.json",
        "task3_recommendations.csv",
        "task3_manifest.json",
    )
    for name in stale_files:
        (out / name).write_text("stale\n", encoding="utf-8")

    with pytest.raises(FileNotFoundError):
        main.run_pipeline(str(tmp_path / "data"), str(out),
                          str(tmp_path / "missing.yaml"), str(tmp_path / "cache"))

    assert all(not (out / name).exists() for name in stale_files)


def test_failed_task1_recommendation_stage_blocks_final_output(tmp_path, monkeypatch):
    monkeypatch.setattr(EmbeddingScorer, "precompute", lambda self, texts, batch_size=64: None)
    monkeypatch.setattr(EmbeddingScorer, "score", fake_score)
    monkeypatch.setattr(Crawler, "_fetch_uncached", fake_fetch)
    monkeypatch.setattr(main, "TIMINGS", {})

    data = tmp_path / "data"
    data.mkdir()
    write_csv(data / "target_list.csv", ["target"], [[t] for t in TARGETS])
    write_csv(data / "match_log.csv", ["url", "sampled_count"], MATCH)
    write_csv(data / "miss_log.csv", ["url", "sampled_count"], MISS)

    with open(DEFAULT_CONFIG_PATH) as f:
        config = yaml.safe_load(f)
    cfg_path = tmp_path / "campaign.yaml"
    cfg_path.write_text(yaml.safe_dump(config))

    monkeypatch.setattr(main, "step8_recommendations", lambda *args: {
        "recommendations": [],
        "recommendation_validation": {
            "valid": False,
            "errors": ["Task 1 recommendation validation failed on purpose"],
            "warnings": [],
        },
    })

    out = tmp_path / "out"
    results = main.run_pipeline(str(data), str(out), str(cfg_path), str(tmp_path / "cache"))

    assert not results["recommendation_validation"]["valid"]
    assert not results["final"]["validation"]["valid"]
    assert not (out / "recommendations.csv").exists()
    assert not (out / "task1_manifest.json").exists()
    assert not main.pipeline_succeeded(results)


def test_cli_returns_nonzero_when_a_pipeline_stage_fails(monkeypatch):
    monkeypatch.setattr(main, "run_pipeline", lambda *args, **kwargs: {
        "validation": {"valid": True},
        "recommendation_validation": {"valid": True},
        "task2": {"validation": {"valid": False}},
        "task3": {"validation": {"valid": True}},
        "final": {"validation": {"valid": False}},
    })
    assert main.main([]) == 1
