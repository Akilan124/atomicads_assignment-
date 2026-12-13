# FINAL COMPLETION REPORT

**Assignment:** AtomicAds AI/ML Internship - Contextual Targeting Feedback Loop
**Repository:** `C:\Users\AKILAN\projects\atomicads\task1_relevance_reviewed\task1_relevance`
**Branch:** `main` · 3 local commits on top of `ba87569` (the Task 1 baseline):
`277185e` (Tasks 2-4, the integration and the outputs), `4b7b3fa` (the final
report and the closed execution log), and one documentation fix. All **local and
not pushed** - `git push origin main` publishes them
**Run date:** 2026-12-13 / 2026-12-14
**Environment:** Python 3.11.9 · pyyaml 6.0.3 · requests 2.34.2 · beautifulsoup4 4.15.0 ·
lxml 6.1.1 · sentence-transformers 6.3.0 · torch 2.12.1 · numpy 2.1.1 · pytest 8.3.2 ·
pytest-cov 7.1.0

Status vocabulary: **PASS** / **PARTIAL** / **BLOCKED** / **NOT DONE**.
No accuracy is claimed anywhere: the assignment provides no labels, so every number
below is a count, a share or a measured runtime.

---

## 1. Summary

| # | Deliverable | Status | Evidence |
|---|---|---|---|
| 1 | `outputs/scored_matches.csv` - 61 rows | **PASS** | exact header, every match-log URL once, scores 0-100, reasons present, `matched_target` re-derived with the matcher |
| 2 | `outputs/scored_misses.csv` - 60 rows | **PASS** | same checks; no miss URL matches an existing target |
| 3 | `outputs/recommendations.csv` - 11 rows | **PASS** | exact header `target,action,level,score,url_count,sampled_count,reason`; actions `add`/`remove`; levels `site`/`section`/`page`; no duplicate target; equal to Task 2 removals + Task 3 additions |
| 4 | Task 2 outputs (4 files) | **PASS** | 50 audit rows (one per target), 5 recommendation rows, 42 review rows, report with the thresholds and the limitations |
| 5 | Task 3 outputs (4 files) | **PASS** | 60 audit rows (one per miss-log URL), 6 recommendation rows, 12 review rows, report with the thresholds and the limitations |
| 6 | `production_loop.md` (Task 4) | **PASS** | schedule, thresholds, human review, safeguards, measurement, cost and latency at 100M bid requests; estimates labelled; offline analysis separated from online bidding |
| 7 | `README.md` + `requirements.txt` | **PASS** | documented commands that reproduce every output |
| 8 | Write-up, at most 2 pages | **PASS** | `writeup.md`, 1,220 words + 2 tables |
| 9 | Test suite | **PASS** | **364 passed**, 0 failed, 1 third-party warning (41 s) |
| 10 | Submission gate | **PASS** | `scripts/validate_submission.py`: **77 checks, all PASS** |
| 11 | Task 1 untouched | **PASS** | Task 1 output files byte-identical to the pre-Task-2 baseline; Task 1 scoring, crawler and recommendation code unmodified |
| 12 | Stretch task (the agent) | **NOT DONE** | optional; the audit trail exists per URL and per target, but there is no agent that decides what to crawl |
| 13 | Push to `origin/main` | **NOT DONE** | deliberately left to the owner: the assignment forbids sharing the files outside the assignment, and pushing publishes them |

**No phase is PARTIAL and nothing is BLOCKED.**

---

## 2. What the run produced (measured)

### Task 1 - scoring (pre-existing, verified unchanged)

121 URLs scored: 61 match-log URLs (3,512 sampled requests), 60 miss-log URLs
(2,762 sampled requests).

| Band | Match log (URLs / traffic) | Miss log (URLs / traffic) |
|---|---|---|
| relevant (>= 70) | 12 / 896 | 6 / 324 |
| review (40-69) | 28 / 1,559 | 11 / 602 |
| below 40 | 21 / 1,057 | 43 / 1,836 |

Crawl: 40 of 121 URLs (33.1%) were candidates - 1 opaque, 39 uncertain
non-opaque, all within the 200-page budget (no URL skipped for budget).
**36 fetches failed, 3 pages had too little text, 1 succeeded** (20 x HTTP 404,
the rest DNS failures - the supplied URLs do not resolve from this machine).
Failures are recorded, never dropped, and never counted as proof of irrelevance.

Sanity checks: path-only vs path+domain changed the score on 121 compared URLs
(mean absolute change 9.2, **19 band changes**); the lexicon and the embedding
disagree on **40 of 121** URLs; the URL-vs-content agreement check has only
**1** usable pair (URL 53 -> content 29) because of the crawl failures.

### Task 2 - the match audit

50 targets: **KEEP 3 · NARROW 0 · REMOVE 5 · REVIEW 42** (24 not enough
evidence, 18 mixed). 5 recommendation rows, 42 review rows.

Removals (each 100% irrelevant traffic, 0% relevant, **each resting on a single
URL** - the weakest evidence in the run, named as such in the report):

| target | sampled requests |
|---|---|
| `nar.realtor/research-and-statistics` | 105 |
| `newhomesource.com/resourcecenter` | 102 |
| `nahb.org/blog` | 84 |
| `realtor.com/realestateandhomes-detail` | 78 |
| `zillow.com/homes` | 65 |

No child section cleared the evidence bar, so no narrowing was proposed.

### Task 3 - mining the misses

60 miss-log URLs, 2,762 sampled requests: **ADD 6 · REVIEW 12 · REJECT 42 ·
COVERED 0**. Every miss-log URL appears exactly once in
`task3_candidate_audit.csv`; no URL is dropped, duplicated or silently ignored.

All six additions are **page-level** - no site and no section qualified,
because every relevant miss page sits on a domain or section with one observed
page, and one page never promotes a domain:

| target | score | sampled requests |
|---|---|---|
| `homefinancecorner.net/mortgages/down-payment` | 82 | 70 |
| `starterhomejournal.com/new-construction/what-to-check` | 78 | 73 |
| `backyardlivingguide.net/patio/outdoor-living` | 74 | 47 |
| `homesandyards.net/landscaping/front-yard-design` | 74 | 31 |
| `suburbguide.org/relocation/school-districts` | 74 | 27 |
| `newbuilddiary.net/floor-plans/three-bedroom-layout` | 71 | 76 |

The 12 review-queue URLs: 11 in the review band plus 1 that could not be read.

### The final file

`outputs/recommendations.csv`: 11 rows - 5 `remove` (Task 2 REMOVE) + 6 `add`
(Task 3 ADD). The final file is built and validated **before** any file is
touched, so a broken run destroys nothing. Task 1's own recommendation file
(48 rows, actions `ADD`/`EXPAND`/`REMOVE`/`REVIEW`) is preserved byte for byte
as `outputs/task1_recommendations.csv`.

---

## 3. Verification performed

### 3.1 Tests

| Suite | Tests | Result |
|---|---|---|
| Task 1 (pre-existing) | 140 | PASS |
| Task 2 (`test_task2_match_audit.py`, `test_task2_rules.py`, `test_task2_integration.py`) | 134 | PASS |
| Task 3 (`test_task3_rules.py`, `test_task3_integration.py`) | 66 | PASS |
| Final integration (`test_final_integration.py`) | 24 | PASS |
| **Full suite** | **364** | **364 passed, 0 failed, 41 s** |

### 3.2 Negative controls (Phase F)

Eleven corrupted copies of the real Task 1 outputs; the real files were never
touched. Every one was refused with a specific error, and the unmodified copy
ran clean: duplicate scored row, missing scored row, extra scored row, score
out of range, unknown `matched_target`, invalid `scored_from`, duplicate audit
record, missing audit record, unknown `crawl_status`, and `audit.jsonl` absent
(runs, but the report says the uncertain share is understated).

### 3.3 File-level gate

`python scripts/validate_submission.py --data-dir data --output-dir outputs`
→ **77 checks, all PASS**. It re-reads the inputs and the outputs and checks
that they agree: every input URL exactly once, exact headers, valid actions and
levels, integer numbers, non-empty reasons, no duplicate targets, remove rows
= the REMOVE decisions and equal to the covered metrics, review queues = the
REVIEW rows, the final file = Task 2 removals + Task 3 additions, and Task 1's
preserved file still using Task 1's own action names.

### 3.4 CLI paths (each run on the real data)

| Command | Result |
|---|---|
| `python main.py --all --data-dir data --output-dir outputs` | Task 1 PASS, Task 2 PASS, Task 3 PASS, final PASS; 11 final rows |
| `python main.py --task2-only ...` | PASS; changed only `task2_report.md` (its runtime line) - **all Task 1 files untouched** |
| `python main.py --task3-only ...` | PASS; **no file changed** (byte-identical re-run) |
| `python main.py --finalize-only ...` | PASS; **no file changed** (already in final format) |
| `python main.py --profile-only ...` | PASS |

### 3.5 Reproducibility and the Task 1 regression

Two independent `--all` runs into different directories:

| File | Result |
|---|---|
| `scored_matches.csv`, `scored_misses.csv`, `crawl_report.json`, `data_profile.md`, `review_sample.csv`, `recommendation_report.md`, `recommendations.csv`, `task1_recommendations.csv`, all 4 Task 2 files except the report, all 4 Task 3 files | **byte-identical** |
| `audit.jsonl` | identical except the metadata timestamp line (all 121 per-URL records identical) |
| `evaluation_report.json` | identical apart from `runtimes_seconds` |
| `run_report.json` | identical apart from `timings_seconds` |
| `task2_report.md` | differs only in its `task 2 runtime: 0.05 s` line |

Against the **pre-Task-2 baseline** saved before this work started:
`scored_matches.csv`, `scored_misses.csv`, `recommendation_report.md`,
`review_sample.csv`, `data_profile.md`, `crawl_report.json` byte-identical;
`task1_recommendations.csv` byte-identical to the baseline
`recommendations.csv`; `evaluation_report.json` and `run_report.json` identical
apart from the runtime fields. **Task 1's behaviour did not change.**

### 3.6 Other checks

- No hard-coded local path in any code file (only in the run records, where the
  path is the subject).
- No new dependency: Tasks 2, 3 and the integration add nothing to
  `requirements.txt`.
- The three original input CSVs were never modified.

---

## 4. Bugs found and fixed in this run

| # | Bug | Where | Fix |
|---|---|---|---|
| 1 | `candidate_reason()` used `swallowed` for a parameter named `swallows` -> `NameError` on every site/section candidate | `task3_rules.py` | renamed; covered by a test |
| 2 | The final builder read `row["target"]` from the Task 3 audit, whose column is `recommended_target` -> `KeyError`, the finalization crashed | `final_integration.py` | read the right column |
| 3 | The final builder filtered source rows by action, so a row with a wrong action was silently dropped instead of failing validation | `final_integration.py` | carry every row over; the validator decides |
| 4 | A failing finalization deleted `recommendations.csv` (Task 1's file) before it had been preserved | `final_integration.py` | validate first, preserve second, write third; a failed run now leaves every file as it was |
| 5 | A second `--finalize-only` run would overwrite the preserved Task 1 file with the final file | `final_integration.py` | a file already in the final format is not preserved again |
| 6 | `task3_report.md` contained a runtime line, so two identical runs produced different reports | `task3_outputs.py` | the runtime line was removed; the report is now byte-reproducible |

---

## 5. What is deliberately not done, and why

| Item | Status | Why |
|---|---|---|
| Push to `origin/main` | **NOT DONE** | The assignment forbids sharing the files outside the assignment and pushing publishes them. One command finishes it: `git push origin main`. |
| Stretch task (an agent that decides what to crawl and writes its own reasoning trail) | **NOT DONE** | Optional. The per-URL and per-target audit trails are the foundation it would build on, and the cost of doing it badly (an agent that silently drops pages) is higher than the cost of not doing it. |
| A cache TTL and a failure back-off in the crawler | **NOT DONE** | The assignment's rule ("cache every response so you never fetch a page twice") is met by the cache as shipped. Adding a TTL touches Task 1's crawler, which had to stay untouched. Both gaps are named in `production_loop.md` §4 with the status of every guard. |
| A real crawl with working URLs | **NOT DONE** | The supplied URLs do not resolve from this machine (20 x HTTP 404, the rest DNS failures). The consequence - the URL-vs-content agreement check has 1 usable pair - is stated in the write-up and in `evaluation_report.json` rather than hidden. |
| Thresholds fitted to labels | **NOT DONE** | No labels exist. Every threshold is a placeholder, labelled as such in the config, the reports and the write-up. The monthly re-tune from the buyer's review decisions is the plan to fix this. |

---

## 6. How to reproduce

```bash
pip install -r requirements.txt
python main.py --all --data-dir data --output-dir outputs   # every deliverable
python scripts/validate_submission.py --data-dir data --output-dir outputs
python -m pytest tests/ -q
```

Runtime on this machine: the full chain takes ~23 s wall clock (model load +
~3.6 s of scoring for 121 URLs + the crawl attempts + the writes). The first
run downloads `all-MiniLM-L6-v2`.

---

## 7. Honest notes

- **No accuracy numbers exist.** The assignment provides no labels, so the
  reports and this document report counts, shares and measured runtimes, and
  nothing else. The thresholds are placeholders.
- **The five removals rest on one URL each.** They are the strongest
  recommendation in the file and the weakest evidence behind it. A buyer should
  open one page before removing a section. The report names all five.
- **The six additions are page-level on purpose.** Promoting a domain on one
  observed page is how false additions happen.
- **The crawl contributed almost nothing here** (1 successful fetch of 40
  attempts), so the content half of the scorer is barely exercised by this
  data.
- **The scale estimates are optimistic.** The supplied logs are a curated slice
  (the top pages per host), so the distinct-URL count at full scale is higher
  than the estimate in `production_loop.md` §6.
- **The loop is not automated end to end.** The code runs the whole chain in
  one command; the nightly/weekly schedule, the review UI and the versioned
  publisher are the design in `production_loop.md`, not code in this repository.
  Every guard in that document is marked as *code* (enforced here) or *policy*
  (to be configured at publish time).
