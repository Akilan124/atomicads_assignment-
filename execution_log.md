# Execution log — AtomicAds assignment

Repo: `C:\Users\AKILAN\projects\atomicads\task1_relevance_reviewed\task1_relevance`
Branch: `main`

All numbers are measured. No accuracy claims: no reviewed labels were supplied. Earlier dated sections preserve the original Task 2/3 execution history; the final hardening section supersedes their stale counts and status.

---

## 2026-12-13 — Autonomous run started

### Context read
- Assignment PDF: `C:\Users\AKILAN\Downloads\AI_ML_Internship_Assignment_ (1).pdf` (7 pages, read with `pypdf`).
  Required deliverables: `scored_matches.csv`, `scored_misses.csv`, `recommendations.csv`
  (`target,action,level,score,url_count,sampled_count,reason`, actions `add`/`remove`, levels
  `site|section|page`), a ≤2-page write-up, README + requirements.
  Tasks 1–4 required; crawl rules: robots.txt, ≤1 req/s/domain, descriptive UA, cache every response.
  Scale for cost: ~100M bid requests, 20% matched, 80% missed.
- Repo state at start (Task 1 complete, Task 2 Phases A–E complete):
  `M config/campaign.yaml`, `M main.py`, `M matcher.py`, new: `task2_match_audit.py`,
  `task2_rules.py`, `task2_outputs.py`, `tests/test_task2_{match_audit,rules,integration}.py`.
- Task 1 baseline outputs copied to
  `C:\Users\AKILAN\AppData\Local\Temp\opencode\t1_baseline` before any further run.

### Environment
- Python 3.11.9 · pyyaml 6.0.3 · requests 2.34.2 · beautifulsoup4 4.15.0 · lxml 6.1.1 ·
  sentence-transformers 6.3.0 · torch 2.12.1 · numpy 2.1.1 · pytest 8.3.2 · pytest-cov 7.1.0
- `pypdf 7.3.1` installed (only to read the assignment PDF; not a pipeline dependency).

### Data (provided sample)
- `data/target_list.csv` 50 entries · `data/match_log.csv` 61 URLs · `data/miss_log.csv` 60 URLs.
- Miss-log score bands (from `outputs/scored_misses.csv`): relevant 6 · review 11 · below-40 43.

---

## Phase F — final Task 2 validation (real data)

### Pipeline run into `outputs/`
`python main.py --data-dir data --output-dir outputs --cache-dir cache`
- Task 1: data check PASS (0 match URLs without a target, 0 miss URLs with a target);
  output validation PASS; recommendation validation PASS.
- Task 2: 50 targets evaluated → KEEP 3 · NARROW 0 · REMOVE 5 · REVIEW 42;
  5 recommendation rows · 42 review rows; task 2 validation PASS.

### File-level validation
`scripts/validate_submission.py` (written in this phase): 42 checks at the Task 1 + Task 2 level,
all PASS. It re-reads the inputs and the outputs and checks that they agree:
every input URL exactly once in `scored_matches.csv` / `scored_misses.csv`, scores in 0..100,
valid `scored_from`, non-empty reasons, `matched_target` re-derived with the matcher, one
audit row per target, remove rows equal to the REMOVE decisions and equal to the covered
metrics, review queue = the REVIEW targets, and the report naming every single-URL removal.

### Negative controls (copies of the real outputs; the real files were never touched)
| Corrupted copy | Task 2 result | First error |
|---|---|---|
| none (unmodified copy) | ran, valid | — |
| duplicate `scored_matches.csv` row | refused | duplicate url 'realtor.com/advice/buy/...' |
| missing `scored_matches.csv` row | refused | match-log url has no scored row |
| extra `scored_matches.csv` row | refused | scored url is not in the match log |
| score 180 | refused | score out of range |
| unknown `matched_target` | refused | not in target_list.csv |
| invalid `scored_from` | refused | invalid scored_from |
| duplicate `audit.jsonl` record | refused | duplicate audit record |
| missing `audit.jsonl` record | refused | no audit record for ... |
| unknown `crawl_status` | refused | unknown crawl_status |
| `audit.jsonl` absent | ran, valid | report says the uncertain share is understated |

### Test suite and Task 1 regression
- Full suite: **274 passed** (140 Task 1 + 134 Task 2) in 37.84 s.
- Fresh run vs the baseline saved before the run:
  `scored_matches.csv`, `scored_misses.csv`, `recommendations.csv`, `recommendation_report.md`,
  `review_sample.csv`, `data_profile.md`, `crawl_report.json` **byte-identical**;
  `evaluation_report.json` identical apart from `runtimes_seconds`; `run_report.json` identical
  apart from `timings_seconds`; `audit.jsonl` identical apart from its timestamp line.
- Phase F gate: **PASS**.

---

## Task 3 — mine the misses

### What was built
- `task3_rules.py` — grouping (host / first path segment), the evidence thresholds, the
  candidate builder, the review queue. Pure functions, no file access.
- `task3_match_mining.py` — loader + validation of `miss_log.csv`, `scored_misses.csv`,
  `audit.jsonl`, `target_list.csv`; orchestration.
- `task3_outputs.py` — `task3_candidate_audit.csv`, `task3_recommendations.csv`,
  `task3_review_queue.csv`, `task3_report.md` + schema validation.
- `config/campaign.yaml` — new `task3:` block (site/section thresholds). The score bands are
  NOT repeated there: they come from the `scoring:` block, so one place changes a band.
- `main.py` — `step10_miss_mining`, `run_task3_only`, `--task3-only`.
- Tests: `tests/test_task3_rules.py` (32) + `tests/test_task3_integration.py` (34).

### Real-data run
`python main.py --task3-only --data-dir data --output-dir outputs`
- 60 miss-log URLs · 2,762 sampled requests · 60 audit records used · 61 audit records ignored
  (they are match-log URLs) · runtime 0.02 s.
- Bands: relevant 6 · review 11 · below the review band 43 · could not be measured 11.
- Statuses: **ADD 6 · REVIEW 12 · REJECT 42 · COVERED 0**. Every miss-log URL is accounted for
  exactly once in `task3_candidate_audit.csv`.
- Entries to add: 6, all at level `page` — no site and no section qualified, because every
  relevant miss page sits on a domain or in a section with a single observed page, and one page
  is never enough to promote a whole domain.
  | target | level | score | urls | sampled |
  |---|---|---|---|---|
  | homefinancecorner.net/mortgages/down-payment | page | 82 | 1 | 70 |
  | starterhomejournal.com/new-construction/what-to-check | page | 78 | 1 | 73 |
  | backyardlivingguide.net/patio/outdoor-living | page | 74 | 1 | 47 |
  | homesandyards.net/landscaping/front-yard-design | page | 74 | 1 | 31 |
  | suburbguide.org/relocation/school-districts | page | 74 | 1 | 27 |
  | newbuilddiary.net/floor-plans/three-bedroom-layout | page | 71 | 1 | 76 |
- Review queue: 12 URLs (11 in the review band + 1 unmeasurable below the band).
- Task 3 output validation: PASS.

### Bugs found and fixed during this phase
1. `candidate_reason()` used the name `swallowed` for a parameter called `swallows`
   → `NameError` on every site/section candidate. Fixed; covered by a test.
2. The ranking test expected the wrong order (traffic is the tie-breaker, not the first key).
   Test corrected — the code was right.

---

## Final integration

### What was built
- `final_integration.py` — builds the final `recommendations.csv` from the Task 2 and Task 3
  outputs, validates it, preserves Task 1's own file, writes the final file.
- `main.py` — `step11_finalize`, `--finalize-only`, `--all`.
- Tests: `tests/test_final_integration.py` (24).

### Design decisions
- The final file is written **outside** `run_pipeline`, so Task 1's own recommendation engine
  and its smoke test stay untouched. `python main.py --all` runs the whole chain.
- Task 1's own `recommendations.csv` (uppercase `ADD`/`EXPAND`/`REMOVE`/`REVIEW`, 48 rows) is
  preserved byte for byte as `outputs/task1_recommendations.csv` before the final file is
  written.
- The rows are validated **before** any file is touched: a broken run destroys nothing.
- A file that is already in the final format is not preserved again, so a second
  `--finalize-only` run cannot overwrite the preserved Task 1 file with the final file.
- Every row of both source files is carried over unfiltered, so a malformed action reaches the
  validation instead of disappearing from the file.

### Real-data run
`python main.py --finalize-only --data-dir data --output-dir outputs`
- 11 rows: 5 `remove` (Task 2 REMOVE) + 6 `add` (Task 3 ADD). Exact header, no duplicate target.
- `outputs/task1_recommendations.csv` is byte-identical to the baseline
  `recommendations.csv` (17,575 bytes).

### Bugs found and fixed during this phase
1. `final_integration.py` read `row["target"]` from `task3_candidate_audit.csv`, whose column is
   `recommended_target` → `KeyError`. Fixed.
2. `build_final_rows()` filtered the source rows by action, so a row with a wrong action was
   silently dropped instead of failing validation. Fixed: everything is carried over and the
   validator decides.
3. A failing run deleted `recommendations.csv` (Task 1's file) before it had been preserved.
   Fixed: validate first, preserve second, write third; a failed run now leaves every file
   exactly as it was.

---

## Test suite after Task 3 + integration
**364 passed** (140 Task 1 + 134 Task 2 + 32 Task 3 rules + 34 Task 3 integration +
24 final integration) in 41.01 s.

`scripts/validate_submission.py` now covers Task 1, Task 2, Task 3 and the final file:
**77 checks, all PASS**.

---

## Task 4 — the production loop

`production_loop.md` written (the deliverable for Task 4). It covers the six
required areas — schedule, thresholds, human review, safeguards, measurement,
cost and latency — and separates the offline analysis from the online bidding
path (the score never runs in the bid request; the ad server keeps doing one
prefix lookup against a published list).

Measured numbers used in it (measured in this run, on this machine):

| Quantity | Value | How |
|---|---|---|
| prefix lookups | 190,000/s on one core | 12,200 lookups in 0.064 s |
| URL-first scoring | 58.8 URLs/s per core | 60 URLs in 1.020 s, warm model |
| crawl candidates | 40 of 121 URLs (33.1%) | `crawl_report.json` |
| scored CSV row | 153 bytes | 9,199 bytes / 60 rows |
| audit record | 809 bytes | 97,904 bytes / 121 records |
| distinct URLs / hosts / requests in the sample | 121 / 104 / 6,274 | the three input CSVs |
| requests per URL | 51.9 | 6,274 / 121 |

Everything else in the document is labelled an estimate and the arithmetic is
shown. Two production guards are marked **not implemented** (a cache TTL and a
failure back-off) because implementing them would mean changing Task 1's
crawler, which had to stay untouched. The review workload is estimated at ~2
hours a week (54 review items at ~2 minutes).

---

## Documentation

| File | Content |
|---|---|
| `README.md` | rewritten: what the project does, the commands, every output file, the config blocks, the method, the honesty rules, the known limitations |
| `requirements.txt` | unchanged dependency set (Tasks 2/3/4 add no dependency); the tested versions and a note on `pypdf` |
| `writeup.md` | the 2-page write-up: method, crawl rule and counts, sanity checks, Task 2 and 3 findings, the loop, cost at scale, what failed, what another week would buy. 1,220 words + 2 tables |
| `FINAL_COMPLETION_REPORT.md` | the final report, with the PASS / PARTIAL / BLOCKED / NOT DONE vocabulary |
| `execution_log.md` / `execution_status.json` | this run, phase by phase |

---

## Final testing

| Check | Result |
|---|---|
| Full test suite | **364 passed**, 0 failed, 41 s |
| `scripts/validate_submission.py` | **77 checks, all PASS** |
| `python main.py --all` (real data) | Task 1 PASS, Task 2 PASS, Task 3 PASS, final PASS; 11 final rows; 23 s wall clock |
| `python main.py --task2-only` | PASS; changed only `task2_report.md` (runtime line); every Task 1 file untouched |
| `python main.py --task3-only` | PASS; no file changed |
| `python main.py --finalize-only` | PASS; no file changed |
| Two independent `--all` runs | 15 of 19 files byte-identical; `audit.jsonl` differs only in its timestamp line (121 records identical), `evaluation_report.json` / `run_report.json` only in their runtime fields, `task2_report.md` only in its runtime line |
| Task 1 regression vs the pre-Task-2 baseline | `scored_matches.csv`, `scored_misses.csv`, `recommendation_report.md`, `review_sample.csv`, `data_profile.md`, `crawl_report.json` byte-identical; `task1_recommendations.csv` byte-identical to the baseline `recommendations.csv`; the two JSON reports identical apart from runtime fields |
| Hard-coded local paths | none in any code file (only in the run records, where the path is the subject) |
| New dependencies | none |
| Input CSVs | unmodified |

### Final safety-hardening phase — 2026-12-14 to 2026-12-16

#### Correctness and freshness changes

- Added configurable Task 1 fusion with explicit-label-only logistic fallback.
- Moved obsolete recommendation engine under `legacy/`; final lowercase
  `recommendations.csv` cannot be overwritten by Task 1 diagnostics.
- Added production Task 2 gates: 5 URLs, 5 distinct URLs, 100 sampled requests,
  absolute two-distinct-child floor, conflict blocking, retention checks, and
  atomic parent/child narrowing rows.
- Reworked Task 3 around final Task 1 scores, semantic-only relevance, certain
  page-level support, normalized alias merging, and exact-once audit coverage.
- Added Task 1, Task 2, Task 3, and final manifests bound to config, source
  data, upstream evidence, and every stage output. Finalization rejects stale,
  missing, or modified artifacts.
- Final integration now requires exact audit headers and recomputes Task 2/3
  recommendation metrics from audit evidence.
- Independent validator fails cleanly on malformed headers and checks manifest
  freshness.
- Crawler invalidates legacy cached robots-policy failures while retaining
  non-policy failures; rate limit covers redirects and robots requests.
- Robots policy is keyed and fetched by full origin; cached robots files publish
  atomically so interrupted writes cannot create permissive policy.
- Independent Task 3 validation now folds normalized aliases exactly like the
  runtime path; uppercase HTTP(S) schemes normalize consistently end-to-end.
- Full refresh invalidates stale downstream artifacts before configuration load;
  any failed required stage blocks and removes final output.

#### Independent review findings closed

| Finding | Resolution |
|---|---|
| Review queue and report files were not manifest-bound | All Task 2/Task 3 outputs now hashed; Task 2 runtime line removed for determinism |
| Invalid UTF-8 final file survived preparation | Unicode errors caught; final file removed in `finally` |
| Task 1 diagnostic header was not checked | Exact header checked before action access |
| Alias group could contain mixed ADD/REVIEW rows | One status and merged uncertainty/conflict state enforced in runtime, final, and independent validation |
| Modified, missing, or tampered stage manifests could look current | Validator re-hashes source/config/upstream evidence and stage outputs; regression covers changed Task 1 evidence, missing Task 1 provenance, changed final output, and tampered final manifest |
| Independent Task 3 validator could reject valid aliases or drop alias traffic | Validator reuses alias-aware metric recomputation; page and section alias regressions cover merged traffic, weighted score, and distinct-page count |
| Robots policy used HTTPS for HTTP origins and shared scheme-blind cache keys | Policy and cache now use full origin; redirect-hop and HTTP/HTTPS separation regressions added |
| Interrupted robots cache write could expose incomplete permissive rules | Cache files publish through atomic replace; failed publication fails closed without replacing prior policy |
| Uppercase HTTP(S) scheme passed validation but parsed incorrectly | Matcher, URL parser, crawler, and profile checks now treat scheme case consistently |
| Indexed Task 2 benchmark excluded index construction | Timed workload now includes index construction; published figure labeled accordingly |
| Raw-string duplicate checks allowed two spellings of one recommendation | Task 3, final runtime, and independent final validation now compare normalized targets; regressions cover page aliases and final duplicates |

#### Final generated evidence

- Task 1 diagnostics: ADD 11 · REMOVE 1 · REVIEW 40 · EXPAND 0.
- Task 2: REVIEW 50 · recommendations 0 · review queue 50.
- Task 3: ADD 10 · REVIEW 11 · REJECT 39 · COVERED 0.
- Final file: add 10 · remove 0.
- Score bands: matches 19 relevant / 23 review / 19 irrelevant; misses
  10 / 7 / 43. Traffic: matches 1,439 / 1,151 / 922; misses 562 / 364 / 1,836.
- Crawl: 31 candidates; 28 fetch failures, 3 insufficient content, 0 success.
- Committed real-model scoring run: 121 URLs in 3.23 s (37.5 URLs/s); observed adjacent runs 2.51–3.98 s.

#### Final verification

| Check | Result |
|---|---|
| Full suite | **492 passed**, 0 failed, 72.40 s |
| Focused safety suites | **147 passed** |
| Submission validator | **100 checks PASS**, exit 0 |
| Default pipeline | Task 1/2/3/final PASS |
| `--all` pipeline | Same behavior as default |
| Deterministic output comparison | **21/21 byte-identical**; 3 runtime/timestamp diagnostics differ |
| Benchmark | 1.20M repeated cached/s; 96.4k unique cached/s; Task 2 cached/indexed 0.0883 s including index construction |
| `git diff --check` | PASS |
| Source input mutation | None |

---

## Final status

| Phase | Status |
|---|---|
| Task 1 scoring and crawl policy | PASS |
| Task 2 audit | PASS |
| Task 3 miss mining | PASS |
| Task 4 production loop | PASS |
| Final integration and freshness | PASS |
| Documentation | PASS |
| Final testing and submission gate | PASS |
| Assignment-scale data validation | NOT DONE (files not supplied) |
| Reviewed-label calibration | NOT DONE (no labels supplied) |
| Stretch task (the agent) | NOT DONE (optional) |

Commit and publication state are tracked in `execution_status.json` and Git history.

