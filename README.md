# Task 1: URL-First Contextual Relevance Scoring

Implementation of the Task 1 architecture (v2.1): a URL-first hybrid scorer (phrase lexicon +
embedding margin) with exclusion caps and a small, budgeted crawl for opaque or uncertain URLs.

## Project structure

```
task1_relevance/
├── main.py              # pipeline entry point (Section 0.5 build order, with stage timings)
├── config/campaign.yaml # every tunable value: phrases, prototypes, weights, caps, bands, crawl budget
├── matcher.py           # target-list matching (normalized prefix lookup, longest match wins)
├── url_features.py      # URL parsing, tokenization, opaque flag, embedding text template
├── scorer.py            # lexicon + embedding margin + fusion/caps/overrides/conflicts
├── crawler.py           # candidate groups, budgets, robots/rate limit/cache, content extraction
├── outputs.py           # reasons, CSV/audit writers, output validation
├── evaluation.py        # distributions, agreement checks, review-sample export, domain comparison
├── recommendation_data.py    # Step 8, part 1: what we know about each URL (loading + metrics)
├── recommendation_rules.py   # Step 8, part 2: the four rules (ADD / EXPAND / REMOVE / REVIEW)
├── recommendations.py        # Step 8, part 3: the engine that runs the rules
├── recommendation_outputs.py # Step 8, part 4: writing and validating the output files
├── tests/               # unit, regression and offline end-to-end tests
├── cache/               # robots.txt and HTTP responses (created at run time)
├── outputs/             # generated files (created at run time)
├── requirements.txt
└── README.md
```

## Install and run

```bash
pip install -r requirements.txt
# put target_list.csv, match_log.csv, miss_log.csv in data/
python main.py --data-dir data --output-dir outputs
python main.py --data-dir data --output-dir outputs --profile-only   # Step 0 only
```

The first run downloads the embedding model (`sentence-transformers/all-MiniLM-L6-v2`).
Crawling makes live requests (1 request/second/domain, robots.txt respected) and caches every
response, including failures, in `cache/`.

## Outputs (written to `outputs/`)

| File | Content |
|---|---|
| `scored_matches.csv` | `url, score, scored_from, reason, matched_target` |
| `scored_misses.csv` | `url, score, scored_from, reason` |
| `audit.jsonl` | per-URL audit: lexical/semantic scores, similarities, margin, closest prototypes, matched phrases, caps, `review_required`, URL-only and content scores, `crawl_status` (`not_candidate`, `skipped_budget`, `success`, `fetch_failed`, `insufficient_content`) |
| `crawl_report.json` | per-group candidates, selected, skipped, volume covered; status and failure counts |
| `evaluation_report.json` | distributions (match vs miss), URL-vs-content agreement, lexicon-vs-embedding disagreements, path-only vs path-plus-domain comparison, examples, runtimes |
| `review_sample.csv` | seeded, stratified template for **human** labels |
| `data_profile.md` | Step 0 profile of the real CSVs |
| `recommendations.csv` | `target, action, level, score, url_count, sampled_count, reason` - target-list proposals with the evidence behind them |
| `recommendation_report.md` | how each row was derived, the rules used, the ranked list and the limitations |
| `run_report.json` | measured stage timings, matcher data check, crawl counts, validation result, recommendation counts |

## Configuration

All numbers in `config/campaign.yaml` are **initial placeholders, not validated values**: weights,
caps, bands, margin mapping, crawl budget and split, content-length limits, conflict margin. Tune them
from the real data and human-reviewed examples, and bump `config_version` when you do.

The `recommendations:` block at the bottom of the same file holds every threshold the Step 8 engine
uses (ADD / EXPAND / REMOVE / REVIEW rules, confidence levels, output limits). Change a number there
and the engine follows - no code edit needed.

## Recommendations (Step 8)

Step 8 turns the scored URLs into target-list proposals. It reads what the earlier steps already
produced (`scored_matches.csv`, `scored_misses.csv`, `audit.jsonl` plus the original logs) and makes
**no new network requests**.

| Action | Meaning |
|---|---|
| `ADD` | relevant missed traffic that the target list does not cover yet |
| `EXPAND` | an existing entry is too narrow for the traffic sitting beside it |
| `REMOVE` | an existing entry keeps bringing excluded-topic pages |
| `REVIEW` | evidence is mixed, thin or unconfirmed, so a human decides |

How a row is derived:

- `url_count` - how many input URLs back the row
- `sampled_count` - the sum of those URLs' supplied `sampled_count` (never multiplied, never invented)
- `score` - traffic-weighted mean relevance:
  `Sw = sum(s_i * w_i) / sum(w_i)`, with `w_i` = the supplied `sampled_count`.
  If no URL has a usable count, the plain mean is used and the row says so.
- `level` - **confidence in the recommendation** (HIGH / MEDIUM / LOW), not the relevance score.
  Each reason also names the granularity (`site` / `section` / `page`).

Honesty rules the engine keeps:

- traffic is never used as a relevance signal, only as a weight
- a crawl failure, insufficient content or an opaque URL can never prove irrelevance, so those rows
  cannot trigger a REMOVE
- a REMOVE is paired with a narrow ADD, so the relevant part of the entry stays in the list
- one action per target: no target is both added and removed, and no broad ADD sits next to a
  narrower ADD
- every row is backed by real input URLs, and `recommendations.csv` is re-checked against the raw
  inputs after it is written

To change the rules, open `recommendation_rules.py` - each rule lives in its own small method with a
comment saying what it does. To change a threshold, edit the `recommendations:` block in
`config/campaign.yaml`.

## Method in brief

1. **Parse**: split path on `/ - _ .`, drop IDs, dates, hashes, extensions; flag opaque URLs.
2. **Lexicon**: phrases are normalized with the same tokenizer as the text (stop words and generic
   words removed, simple plurals stripped), matched longest-first with overlap suppression,
   each distinct phrase counted once; a negative phrase wins ties.
3. **Embedding**: best positive prototype minus best negative prototype, mapped linearly to 0-100.
4. **Fusion**: `w_sem * semantic + w_lex * lexical`; a strong negative caps the score (never bypassed);
   a weak negative is bypassed only by a primary-topic override; contradictions set `review_required`;
   an opaque URL with no lexicon hit is capped at `domain_only_cap`.
5. **Crawl**: opaque URLs (group A) and URLs scoring 35-65 (group B), separate budgets ranked by
   `sampled_count`. Skipped URLs keep `scored_from=url`. Lexicon and caps use title/H1/headings
   only; the embedding also reads the body excerpt.
6. **Recommend**: group the scored URLs by target-list entry and propose ADD / EXPAND / REMOVE /
   REVIEW rows, each with its real URLs and traffic behind it.

## Tests

```bash
pytest tests/ -v
pytest tests/test_recommendations.py -v   # the recommendation engine on its own
```

Includes regression tests for each bug fixed in code review, 48 recommendation tests over synthetic
fixtures, and an offline end-to-end test with a fake embedding model and fake fetcher. These tests
check wiring and rules, **not scoring quality**: no accuracy is claimed without human-reviewed labels.

## Known limitations

- Scores are unvalidated until a reviewed label set exists; the review sample is the first step.
- Plural stripping is deliberately crude (no other morphology).
- Opaque URLs skipped by the crawl budget keep an uncertain URL score.
- US geography cannot be judged from a URL alone.
- Robots.txt fetch errors are treated as "allowed".
