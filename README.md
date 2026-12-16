# AtomicAds contextual targeting feedback loop

URL-first relevance scorer plus conservative target-list audit and miss-mining loop for a US homebuilder campaign.

| Task | Deliverable | Code |
|---|---|---|
| 1 | Score every logged URL; crawl only opaque or uncertain pages | `url_features.py`, `scorer.py`, `crawler.py`, `main.py` |
| 2 | Audit matched traffic; propose removals or narrowings only from strong evidence | `task2_match_audit.py`, `task2_rules.py`, `task2_outputs.py` |
| 3 | Mine missed traffic; propose additions at the broadest supported level | `task3_match_mining.py`, `task3_rules.py`, `task3_outputs.py` |
| 4 | Production loop, safeguards, monitoring, cost, and latency | `production_loop.md` |

Required two-page write-up: [`writeup.md`](writeup.md).

## Install and run

```bash
pip install -r requirements.txt
python main.py --data-dir data --output-dir outputs
```

Default command runs the complete chain: Task 1 -> Task 2 -> Task 3 -> final `recommendations.csv`. `--all` is an explicit alias for the same complete behavior.

First run downloads `sentence-transformers/all-MiniLM-L6-v2`. Crawling respects each origin's robots.txt, sends a descriptive user agent, and limits each domain to one request/second including redirect hops and robots requests. Robots files publish atomically and expire after 24 hours. Responses are cached under `cache/`.

### Individual stages

```bash
python main.py --task2-only     --data-dir data --output-dir outputs
python main.py --task3-only     --data-dir data --output-dir outputs
python main.py --finalize-only  --data-dir data --output-dir outputs
python main.py --profile-only   --data-dir data --output-dir outputs
```

Stage-only commands reuse validated Task 1 outputs; they never score, embed, or crawl. A failed refresh removes stale final output. A full run also removes stale Task 2/Task 3 artifacts before it starts.

### Validate and test

```bash
python scripts/validate_submission.py --data-dir data --output-dir outputs
python -m pytest tests/ -q --tb=short
python scripts/benchmark_performance.py --data-dir data --output-dir outputs
```

Submission validator re-reads inputs and outputs, checks exact schemas and evidence tracing, verifies the Task 1 → Task 2/Task 3 → final provenance chain, and exits nonzero on failure. Benchmark compares bounded-cache and uncached matcher paths plus indexed and unindexed Task 2 aggregation; indexed timing includes index construction.

## Project structure

```text
main.py                  complete pipeline and CLI
config_loader.py         YAML loading with nested `extends` support
input_validation.py      source-file validation; never rewrites inputs
config/
  campaign.yaml          production configuration
  campaign.sample.yaml   small-sample/test overlay
matcher.py               normalized prefix matching and bounded cache
url_features.py          URL parsing and tokenization
scorer.py                lexicon, embeddings, configurable fusion, caps
crawler.py               candidates, robots, rate limit, cache, extraction
outputs.py               Task 1 CSV/audit writers and checks
evaluation.py            distributions, sanity comparisons, review sample
legacy/                  Task 1 diagnostic recommendation engine
task2_match_audit.py     Task 2 loading and orchestration
task2_rules.py           Task 2 aggregation and decisions
task2_outputs.py         Task 2 outputs and schema checks
task3_match_mining.py    Task 3 loading and orchestration
task3_rules.py           Task 3 grouping and decisions
task3_outputs.py         Task 3 outputs and schema checks
stage_provenance.py      Task 1 through final freshness manifests
final_integration.py     atomic final recommendations.csv builder
scripts/
  validate_submission.py independent submission gate
  benchmark_performance.py reproducible local benchmark
tests/                   unit, regression, and offline end-to-end tests
data/                    supplied target_list.csv, match_log.csv, miss_log.csv
outputs/                 generated evidence and deliverables
```

## Outputs

### Assignment deliverables

| File | Content |
|---|---|
| `scored_matches.csv` | `url,score,scored_from,reason,matched_target` for all 61 match URLs |
| `scored_misses.csv` | `url,score,scored_from,reason` for all 60 miss URLs |
| `recommendations.csv` | Final `target,action,level,score,url_count,sampled_count,reason`; lowercase `add`/`remove`; Task 2 removals plus Task 3 additions |

### Task 2 evidence

| File | Content |
|---|---|
| `task2_target_audit.csv` | One row per target with traffic, URL diversity, relevance, confidence, conflict, narrowing, and retention evidence |
| `task2_recommendations.csv` | Proposed removals and atomic narrowing parent/child rows |
| `task2_review_queue.csv` | Targets needing human review, missing evidence, and review instructions |
| `task2_report.md` | Decisions, thresholds, crawl limits, and limitations |
| `task2_manifest.json` | Config, Task 1 evidence, and all Task 2 output hashes |

### Task 3 evidence

| File | Content |
|---|---|
| `task3_candidate_audit.csv` | Exactly one row per miss URL, including site/section support and decision |
| `task3_recommendations.csv` | Proposed additions in assignment schema |
| `task3_review_queue.csv` | Uncertain, conflicting, and borderline misses for review |
| `task3_report.md` | Additions, review workload, thresholds, and limitations |
| `task3_manifest.json` | Config, Task 1 evidence, and all Task 3 output hashes |

### Task 1 diagnostics

| File | Content |
|---|---|
| `audit.jsonl` | Per-URL lexical/semantic evidence, fusion, caps, conflicts, crawl status, and final score |
| `crawl_report.json` | Candidate selection, status counts, and truthful failure reasons |
| `evaluation_report.json` | Band distributions, content agreement, signal disagreement, and domain-context comparison |
| `review_sample.csv` | Seeded human-label template |
| `data_profile.md` | Input profile |
| `task1_recommendations.csv` | Legacy Task 1 diagnostics with uppercase actions; separate from final file |
| `task1_recommendation_report.md` | Task 1 diagnostic derivation and limitations |
| `task1_manifest.json` | Config, source data, and all Task 1 output hashes |
| `input_validation.json` | Source validation facts and warnings |
| `run_report.json` | Measured stage timings, crawl counts, decisions, and validation status |
| `final_manifest.json` | Final CSV hash plus Task 1/2/3 manifest hashes |

## Scoring method

1. **Parse:** preserve domain, section, and slug meaning; remove dates, IDs, hashes, and web extensions.
2. **Lexicon:** match reviewed phrases longest-first; contextual phrases override isolated terms. Generic `warranty` is not positive; `builder warranty` is.
3. **Embedding:** compare URL/page text with brief positive and negative prototypes using MiniLM.
4. **Fusion:** production default is weighted (`0.6` semantic, `0.4` lexical). Noisy-OR and confidence-aware fusion are configurable. Logistic fusion requires explicit reviewed labels with both classes; without labels it falls back to weighted.
5. **Bands:** 70–100 relevant, 40–69 REVIEW, 0–39 irrelevant. These are placeholders, not fitted thresholds.
6. **Crawl:** crawl opaque URLs and URL scores 35–65. Robots-policy failures fail closed and are not cached as permanent response failures.
7. **Task 2:** require breadth, traffic, relevance, confidence, and URL diversity before removal. `review_required` conflicts block removal/narrowing. Source target list is never edited; removals require human approval.
8. **Task 3:** semantic relevance is sufficient. Site/section promotion requires at least two distinct certain relevant pages. Uncertain or conflicting aliases remain in REVIEW.
9. **Finalize:** publish Task 2 removals and Task 3 additions together. Narrowing parent removal and every supported child addition must travel as one atomic change.

## Safety properties

- Input files are validated and never silently rewritten.
- One observed URL never justifies removal.
- Task 2 supported children require at least two distinct normalized URLs, independent of configuration.
- Uncertain or conflicting traffic is never treated as proven irrelevant.
- Narrowing must retain relevant and all potentially useful traffic; unresolved outside-child traffic stays within configured uncertainty limit.
- Normalized duplicate URLs share one Task 3 decision and cannot inflate distinct-page support.
- Every miss URL receives exactly one Task 3 audit outcome.
- Task 1's legacy diagnostic engine cannot overwrite final lowercase `recommendations.csv`.
- Task 1, Task 2, Task 3, and final manifests bind configuration, source data, upstream evidence, and stage outputs.
- Failed stages remove stale consumable output and return nonzero.
- No accuracy is claimed because no reviewed labels were supplied.

## Current sample and limitations

Supplied data contains **50 targets, 61 match URLs, and 60 miss URLs**, not assignment-scale 1,000/10,000/10,000 files. None of the 31 crawl candidates yielded usable content in the verified run. Target row 41 contains `my movingreviews.com`; validation warns and leaves source unchanged. No labels, reviewer UI, scheduler, distributed queue, response-cache TTL/backoff, or automatic rollback service exists. Production recommendations and thresholds still need human review.
