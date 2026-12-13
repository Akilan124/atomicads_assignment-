# AtomicAds contextual targeting - relevance scoring and target-list feedback loop

A URL-first relevance scorer for a US-homebuilder campaign, plus the feedback
loop that turns the bid logs into target-list changes:

| Task | What it does | Where |
|---|---|---|
| **1** | score every page 0-100 from its URL, crawling only the uncertain ones | `url_features.py`, `scorer.py`, `crawler.py`, `main.py` |
| **2** | audit the matches: which target-list entries bring irrelevant pages | `task2_match_audit.py`, `task2_rules.py`, `task2_outputs.py` |
| **3** | mine the misses: which sites, sections or pages we are missing | `task3_match_mining.py`, `task3_rules.py`, `task3_outputs.py` |
| **4** | design of the production loop, safeguards and cost at scale | `production_loop.md` |

The write-up (2 pages) is in [`writeup.md`](writeup.md).

## Install and run

```bash
pip install -r requirements.txt
# put target_list.csv, match_log.csv, miss_log.csv in data/
python main.py --all --data-dir data --output-dir outputs
```

`--all` runs the whole chain: Task 1 -> Task 2 -> Task 3 -> the final
`recommendations.csv`. The first run downloads the embedding model
(`sentence-transformers/all-MiniLM-L6-v2`). Crawling makes live requests
(1 request/second/domain, robots.txt respected) and caches every response,
including failures, in `cache/`.

### The individual steps

```bash
python main.py --data-dir data --output-dir outputs                  # Task 1 only
python main.py --task2-only  --data-dir data --output-dir outputs    # Task 2 only
python main.py --task3-only  --data-dir data --output-dir outputs    # Task 3 only
python main.py --finalize-only --data-dir data --output-dir outputs  # final recommendations.csv
python main.py --profile-only --data-dir data --output-dir outputs   # Step 0 profile only
```

`--task2-only`, `--task3-only` and `--finalize-only` reuse the Task 1 output
files that are already on disk: they never score a URL, never load the
embedding model and never crawl. `--task2-only` refuses to run if the Task 1
outputs do not validate.

### Validate the submission

```bash
python scripts/validate_submission.py --data-dir data --output-dir outputs
```

Re-reads the inputs and the outputs and checks that they agree: every input URL
accounted for exactly once, exact headers, valid actions and levels, no
duplicate targets, the final file equal to Task 2 removals + Task 3 additions.
Prints PASS/FAIL per check and exits non-zero on failure.

### Tests

```bash
python -m pytest tests/ -q
```

## Project structure

```
task1_relevance/
├── main.py                  # entry point: steps 0-11, CLI flags, stage timings
├── config/campaign.yaml     # every tunable value: phrases, prototypes, weights,
│                            #   caps, bands, crawl budget, task2: and task3: thresholds
├── matcher.py               # target-list matching (normalized prefix lookup, longest wins)
├── url_features.py          # URL parsing, tokenization, opaque flag, embedding template
├── scorer.py                # lexicon + embedding margin + fusion/caps/overrides/conflicts
├── crawler.py               # candidate groups, budgets, robots/rate limit/cache, extraction
├── outputs.py               # reasons, CSV/audit writers, output validation
├── evaluation.py            # distributions, agreement checks, review-sample export
├── recommendation_data.py   # Step 8, part 1: what we know about each URL
├── recommendation_rules.py  # Step 8, part 2: the four rules (ADD / EXPAND / REMOVE / REVIEW)
├── recommendations.py       # Step 8, part 3: the engine that runs the rules
├── recommendation_outputs.py# Step 8, part 4: writing and validating the output files
├── task2_match_audit.py     # Task 2: loading, validation, orchestration
├── task2_rules.py           # Task 2: aggregation, decision rules, child discovery
├── task2_outputs.py         # Task 2: the four output files and their schema checks
├── task3_match_mining.py    # Task 3: loading, validation, orchestration
├── task3_rules.py           # Task 3: grouping, evidence thresholds, candidates, review queue
├── task3_outputs.py         # Task 3: the four output files and their schema checks
├── final_integration.py     # the combined recommendations.csv
├── scripts/
│   └── validate_submission.py  # the submission gate (PASS/FAIL per check)
├── tests/                   # unit, regression and offline end-to-end tests
├── production_loop.md       # Task 4: the loop, safeguards, measurement, cost at scale
├── writeup.md               # the 2-page write-up
├── execution_log.md         # what was run, measured and fixed, phase by phase
├── execution_status.json    # the same, machine-readable
├── cache/                   # robots.txt and HTTP responses (created at run time)
├── data/                    # target_list.csv, match_log.csv, miss_log.csv (inputs)
├── outputs/                 # generated files (the deliverables)
├── requirements.txt
└── README.md
```

## Outputs (written to `outputs/`)

### The assignment deliverables

| File | Content |
|---|---|
| `scored_matches.csv` | `url, score, scored_from, reason, matched_target` |
| `scored_misses.csv` | `url, score, scored_from, reason` |
| `recommendations.csv` | `target, action, level, score, url_count, sampled_count, reason` - **the final file**: Task 2 removals + Task 3 additions, actions `add`/`remove`, levels `site`/`section`/`page` |

### Task 2 - the match audit

| File | Content |
|---|---|
| `task2_target_audit.csv` | one row per target: decision (KEEP/NARROW/REMOVE/REVIEW), level, the covered and attributed metrics, the child sections found |
| `task2_recommendations.csv` | the proposed removals and narrowings, in the assignment schema |
| `task2_review_queue.csv` | one row per target a human must look at, with what evidence is missing and what to check |
| `task2_report.md` | the decisions, the thresholds used, the single-URL removals, the crawl limitations |

### Task 3 - the miss mining

| File | Content |
|---|---|
| `task3_candidate_audit.csv` | one row per miss-log URL: score, band, site and section metrics, the decision (ADD/REVIEW/REJECT/COVERED) and the reason |
| `task3_recommendations.csv` | the proposed additions, in the assignment schema |
| `task3_review_queue.csv` | one row per URL a human must look at, with what evidence is missing and what to check |
| `task3_report.md` | the entries to add, the review queue, the thresholds used, the assumptions and the limitations |

### Task 1 - the scoring run

| File | Content |
|---|---|
| `audit.jsonl` | per-URL audit: lexical/semantic scores, similarities, margin, closest prototypes, matched phrases, caps, `review_required`, URL-only and content scores, `crawl_status` |
| `crawl_report.json` | per-group candidates, selected, skipped, volume covered; status and failure counts |
| `evaluation_report.json` | distributions (match vs miss), URL-vs-content agreement, lexicon-vs-embedding disagreements, path-only vs path-plus-domain comparison, examples, runtimes |
| `review_sample.csv` | seeded, stratified template for **human** labels |
| `data_profile.md` | Step 0 profile of the real CSVs |
| `recommendation_report.md` | how each Task 1 recommendation row was derived, the rules used, the ranked list, the limitations |
| `run_report.json` | measured stage timings, matcher data check, crawl counts, validation results |
| `task1_recommendations.csv` | Task 1's own recommendation file, preserved verbatim before the final file is written (actions `ADD`/`EXPAND`/`REMOVE`/`REVIEW`, 48 rows) |

## Configuration

All numbers in `config/campaign.yaml` are **initial placeholders, not validated
values**: weights, caps, bands, margin mapping, crawl budget and split,
content-length limits, conflict margin. Tune them from the real data and
human-reviewed examples, and bump `config_version` when you do.

Three blocks hold thresholds:

- `scoring:` - the bands (70 / 40) and the fusion and cap values. Shared by
  Tasks 1, 2 and 3, so there is one place to change a band.
- `recommendations:` - the Task 1 engine (ADD / EXPAND / REMOVE / REVIEW rules,
  confidence levels, output limits).
- `task2:` and `task3:` - the audit and the miss-mining thresholds. The score
  bands are **not** repeated there: they come from `scoring:`, so Task 3 and
  Task 1 always agree on what "relevant" means.

Change a number there and the engine follows - no code edit needed.

## Method in brief

1. **Parse**: split path on `/ - _ .`, drop IDs, dates, hashes, extensions; flag
   opaque URLs.
2. **Lexicon**: phrases are normalized with the same tokenizer as the text (stop
   words and generic words removed, simple plurals stripped), matched
   longest-first with overlap suppression, each distinct phrase counted once; a
   negative phrase wins ties.
3. **Embedding**: best positive prototype minus best negative prototype, mapped
   linearly to 0-100.
4. **Fusion**: `w_sem * semantic + w_lex * lexical`; a strong negative caps the
   score (never bypassed); a weak negative is bypassed only by a primary-topic
   override; contradictions set `review_required`; an opaque URL with no lexicon
   hit is capped at `domain_only_cap`.
5. **Crawl**: opaque URLs (group A) and URLs scoring 35-65 (group B), separate
   budgets ranked by `sampled_count`. Skipped URLs keep `scored_from=url`.
   Lexicon and caps use title/H1/headings only; the embedding also reads the
   body excerpt.
6. **Recommend (Task 1)**: group the scored URLs by target-list entry and propose
   ADD / EXPAND / REMOVE / REVIEW rows, each with its real URLs and traffic.
7. **Audit (Task 2)**: per target, aggregate the traffic it matches, apply the
   KEEP / NARROW / REMOVE / REVIEW rules, and write the audit, the
   recommendations, the review queue and the report.
8. **Mine (Task 3)**: group the missed URLs by site and section, apply the same
   kind of evidence rules, and propose the broadest level the evidence supports.
9. **Combine**: the final `recommendations.csv` is Task 2's removals plus Task 3's
   additions, with Task 1's own file preserved next to it.

## Honesty rules the code keeps

- traffic is never used as a relevance signal, only as a weight
- a crawl failure, insufficient content or an opaque URL can never prove
  irrelevance: uncertain URLs go to the review queue, never to a removal
- one page never promotes a site or a section
- an entry that already exists, or is already covered by an existing entry, is
  never proposed again
- every row in every output file is backed by real input URLs, and every file
  is re-read and checked against its schema after it is written
- a broken run writes nothing and destroys nothing
- no accuracy is claimed: there are no labels

## Known limitations

- Scores are unvalidated until a reviewed label set exists; the review sample is
  the first step.
- 36 of 40 crawls failed on the supplied data (the URLs do not resolve from
  this machine), so the URL-vs-content agreement check is nearly empty.
- The supplied logs are a curated slice (top pages per host), so the cost
  estimates in `production_loop.md` are optimistic.
- Plural stripping is deliberately crude (no other morphology).
- Opaque URLs skipped by the crawl budget keep an uncertain URL score.
- US geography cannot be judged from a URL alone.
- Robots.txt fetch errors are treated as "allowed".
