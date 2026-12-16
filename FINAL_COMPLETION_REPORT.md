# FINAL COMPLETION REPORT

**Assignment:** AtomicAds AI/ML Internship — Contextual Targeting Feedback Loop

**Repository:** `C:\Users\AKILAN\projects\atomicads\task1_relevance_reviewed\task1_relevance`

**Branch:** `main`

**Verified:** 2026-12-16

**Environment:** Python 3.11.9 · pyyaml 6.0.3 · requests 2.34.2 · beautifulsoup4 4.15.0 · lxml 6.1.1 · sentence-transformers 6.3.0 · torch 2.12.1 · numpy 2.1.1 · pytest 8.3.2

Status vocabulary: **PASS** / **PARTIAL** / **BLOCKED** / **NOT DONE**.

No reviewed labels were supplied. Therefore no accuracy, precision, recall, or production-quality claim appears here. Reported numbers are counts, traffic shares, measured local runtimes, or projections with stated assumptions.

## 1. Summary

| # | Deliverable | Status | Evidence |
|---|---|---|---|
| 1 | `outputs/scored_matches.csv` | **PASS** | Exact header; all 61 supplied match URLs exactly once; scores 0–100; reasons and re-derived `matched_target` validated |
| 2 | `outputs/scored_misses.csv` | **PASS** | Exact header; all 60 supplied miss URLs exactly once; scores 0–100; reasons validated |
| 3 | `outputs/recommendations.csv` | **PASS** | Exact assignment header; 10 lowercase `add` rows, 0 `remove`; every row traced to Task 3 audit evidence |
| 4 | Task 2 outputs | **PASS** | 50 target audit rows, 0 recommendation rows, 50 review rows; production evidence gates enforced |
| 5 | Task 3 outputs | **PASS** | 60 audit rows, exactly one per raw miss; 10 page additions, 11 reviews, 39 rejects |
| 6 | `production_loop.md` | **PASS** | Schedule, online/offline split, sampling, dedup, cache, crawl, review, drift, false negatives, rollback, cost, and latency covered |
| 7 | `writeup.md` | **PASS** | 992 words plus one table; stays within two-page scope |
| 8 | Tests | **PASS** | **492 passed**, 0 failed, 72.40 s |
| 9 | Submission validator | **PASS** | **100 checks, all PASS**, exit 0 |
| 10 | Default vs `--all` | **PASS** | Same complete pipeline; **21/21** deterministic deliverables byte-identical |
| 11 | Assignment-scale data | **NOT DONE** | Supplied files contain 50/61/60 rows, not 1,000/10,000/10,000; full-data validation unavailable |
| 12 | Reviewed labels / threshold calibration | **NOT DONE** | No labels exist; all thresholds remain explicit placeholders |

No phase is **PARTIAL** and nothing is **BLOCKED**.

## 2. Current measured results

### Task 1 scoring

| Log | Relevant | REVIEW | Irrelevant |
|---|---:|---:|---:|
| Match URLs (61) | 19 / 1,439 requests | 23 / 1,151 | 19 / 922 |
| Miss URLs (60) | 10 / 562 requests | 7 / 364 | 43 / 1,836 |

Bands remain 70–100 relevant, 40–69 REVIEW, and 0–39 irrelevant. Production fusion is weighted: `0.6 * semantic + 0.4 * lexical`. Noisy-OR and confidence-aware fusion are configurable. Logistic fusion runs only with explicit reviewed labels containing both classes; otherwise it falls back to weighted.

The committed real-model run scored 121 URLs in 3.23 s (37.5 URLs/s). Observed adjacent runs took 2.51–3.98 s; scale projections use the slower observed rate.

### Crawl

Of 121 logical URLs, **31 were crawl candidates**: 1 opaque and 30 uncertain. Results: 28 fetch failures, 3 insufficient-content responses, 0 usable pages, and 0 budget skips. Failures were 15 HTTP 404, 4 HTTP 403, 1 HTTP 405, 1 redirect-limit failure, 1 robots HTTP 301, and 6 DNS failures.

Crawler controls implemented:

- descriptive user agent;
- robots.txt checked before every hop for that hop's full origin (scheme, host, port);
- robots errors fail closed;
- at most one request/second/domain, including redirect hops and robots requests;
- response cache and 24-hour robots TTL; robots files publish atomically;
- robots-policy failures are not permanently cached as response failures;
- failures remain in audit output and never become proof of irrelevance.

No crawl produced usable content, so URL/content agreement cannot be measured. Lexical and semantic signals disagreed on 30/121 URLs. Adding domain context changed 19 bands, with mean absolute score change 8.9.

### Task 2 — match audit

All **50 targets are REVIEW**. No removal or narrowing was proposed. Production defaults require 5 URLs, 5 distinct normalized URLs, and 100 sampled requests; the supplied sample is smaller. One URL never justifies removal. Conflicts, uncertainty, mixed evidence, insufficient breadth, and unsafe narrowing all remain REVIEW.

Removals and narrowings are recommendations only. The source target list is never edited, every removal reason requires human approval, and narrowing must publish parent removal plus exactly one add row for each supported child.

### Task 3 — miss mining

Status counts: **ADD 10 · REVIEW 11 · REJECT 39 · COVERED 0**. Every raw miss URL appears exactly once in `task3_candidate_audit.csv`.

All additions are page-level. Site or section promotion requires at least two distinct, certain relevant pages; semantic relevance alone is sufficient. Uncertain or conflicting evidence cannot support an ADD. Normalized aliases share one candidate, one status, and merged uncertainty/conflict state.

Top additions:

| Target | Score | Sampled requests |
|---|---:|---:|
| `budgetmortgageblog.org/loan/preapproval-steps` | 84 | 58 |
| `homefinancecorner.net/mortgages/down-payment` | 82 | 70 |
| `starterhomejournal.com/new-construction/what-to-check` | 78 | 73 |
| `smalltownhomeblog.com/buying/first-home-checklist` | 77 | 90 |

### Final output and Task 1 diagnostics

`outputs/recommendations.csv` contains 10 Task 3 page additions and no removals. Task 1's separate diagnostic file, `outputs/task1_recommendations.csv`, contains 52 rows: ADD 11, REMOVE 1, REVIEW 40, EXPAND 0. The legacy engine lives under `legacy/` and cannot overwrite the final lowercase file.

## 3. Safety and freshness controls

- Input validation reports malformed schemas, invalid schemes/hosts, empty/duplicate targets, unexpected columns, and missing fields without rewriting source files. Row 41 warns about `my movingreviews.com`; source remains unchanged.
- Task 2 supported children have an absolute floor of two distinct normalized URLs, independent of configuration.
- Task 2 narrowing retains relevant traffic and all potentially useful/non-known-irrelevant traffic; unresolved outside-child traffic stays within the configured uncertainty limit.
- Task 3 alias groups cannot show mixed ADD/REVIEW statuses or different merged uncertainty/conflict states.
- Task 1, Task 2, Task 3, and final manifests form one provenance chain over current configuration, source data, upstream evidence, and stage outputs. Missing, modified, or stale artifacts block finalization.
- A failed or interrupted refresh removes stale final output; a full refresh also removes stale Task 2/Task 3 artifacts before reading configuration.
- Final integration enforces exact audit headers and recomputes Task 2/Task 3 recommendation metrics from evidence.
- The independent submission validator re-reads files and fails cleanly on malformed headers.

## 4. Verification performed

| Check | Result |
|---|---|
| Full test suite | **492 passed**, 0 failed, 72.40 s |
| Focused safety suites | **147 passed** across final integration, Task 2/3, validator, and pipeline smoke |
| `python scripts/validate_submission.py --data-dir data --output-dir outputs` | **100 checks PASS**, exit 0 |
| `python main.py --data-dir data --output-dir outputs` | Task 1/2/3/final PASS; 10 final adds |
| `python main.py --all --data-dir data --output-dir outputs` | Same behavior as default |
| Default vs `--all` hashes | **21/21 deterministic deliverables byte-identical**; 3 runtime/timestamp diagnostics differ |
| Performance benchmark | 1.20M repeated cached lookups/s; 96.4k unique cached lookups/s; Task 2 cached/indexed synthetic workload 0.0883 s including index construction |
| `git diff --check` | PASS |
| Source input mutation | None; only `outputs/input_validation.json` records source validation facts |

Determinism note: `audit.jsonl` differs only in its run-metadata timestamp; `evaluation_report.json` and `run_report.json` differ only in measured runtime fields. All decision and evidence files are deterministic.

## 5. Task 4 scale evidence

The production loop separates measured facts from projections. Measured evidence covers the supplied sample and local benchmark only.

Projection assumption: 100M requests/day because the assignment does not define a period. Average online load is 1,157 requests/s. Under the explicit worst case where every request is a unique URL needing offline scoring, the conservative measured scoring rate implies 913.7 CPU-hours/day; 16 ideal workers need 57.1 hours. Deduplication or more compute is mandatory.

Current output sizes imply about 104.2 GB/day (93.5 bytes/scored row + 948.4 bytes/audit record). With explicit assumptions of $0.09/CPU-hour, $0.05/GB-day, 50,000 crawl attempts/day, and 0.5 MB/page, arithmetic gives **$82.23 scoring + $5.21 storage + $1.25 transfer = $88.69/day**. These are projections, not measured provider bills.

## 6. Deliberate limitations

- Supplied data is much smaller than assignment scale.
- No reviewed labels exist; thresholds and fusion weights are not validated.
- None of 31 crawl candidates yielded usable content in the verified run.
- Response cache has no TTL/backoff; robots cache has a 24-hour TTL.
- No reviewer UI, scheduler, distributed queue, or automatic rollback service exists.
- The Python matcher is not the intended production online matcher.
- Online prefix lookup and scale infrastructure are designs, not implemented services.

## 7. Reproduce

```bash
pip install -r requirements.txt
python main.py --data-dir data --output-dir outputs
python scripts/validate_submission.py --data-dir data --output-dir outputs
python -m pytest tests/ -q --tb=short
python scripts/benchmark_performance.py --data-dir data --output-dir outputs
```
