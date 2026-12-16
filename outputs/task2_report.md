# Task 2 - Match Audit report

Generated from the files Task 1 wrote. Every number below comes from this run.

## What was read

- target-list entries: 50
- match-log URLs: 61
- sampled requests in the match log: 3512
- scored rows used: 61
- audit records used: 61
- audit records ignored (not match-log URLs): 60
- audit trail found: yes

## Decisions

| decision | targets |
|---|---|
| KEEP | 0 |
| NARROW | 0 |
| REMOVE | 0 |
| REVIEW | 50 |

Target-list entries that are mostly relevant and are kept whole: 0.

## Removal candidates

Every REMOVE row is a candidate for human review. The pipeline never edits the target list, and no removal is applied without explicit human approval.

No target met the removal rule.

### Single-URL evidence

No removal recommendation rests on one observed URL. The rule requires at least two distinct measured URLs, in production and in sample/test mode.

## Narrowing

No target produced a narrowing recommendation: 0 supported child section(s) were found in the whole target list. A child needs at least 2 URLs, 50 sampled requests and 70% relevant traffic.

## Review queue

Targets a human has to look at: 50.
- not enough evidence: 50
- targets with candidate pages listed: 19

The full queue is in `task2_review_queue.csv`, with `reason_for_review`, `missing_evidence`, `what_to_check` and the candidate pages.

## Crawl limitations

| crawl status | URLs |
|---|---|
| fetch_failed | 22 |
| insufficient_content | 2 |
| not_candidate | 37 |

Targets with at least one URL we could not measure: 23.

A failed or skipped crawl leaves only the URL-only score. Those pages are never proof of irrelevance: the removal rule refuses to fire while too much of the traffic is unmeasurable.

## Thresholds used

All thresholds come from `config/campaign.yaml` under `task2:`. They are **unvalidated placeholders**, not fitted to labels. Production defaults require repeated evidence (5 URLs, 5 distinct URLs, and 100 sampled requests); the supplied sample is smaller, so it cannot exercise production removal decisions. No labelled data exists, so no accuracy is claimed.

| threshold | value |
|---|---|
| relevant_score_min | 70 |
| review_score_min | 40 |
| min_urls | 5 |
| min_distinct_urls | 5 |
| min_sampled_count | 100 |
| remove.max_relevant_traffic_share | 0.2 |
| remove.max_relevant_url_share | 0.2 |
| remove.max_uncertain_traffic_share | 0.3 |
| remove.max_uncertain_url_share | 0.3 |
| remove.min_irrelevant_traffic_share | 0.7 |
| keep.min_relevant_traffic_share | 0.7 |
| child_section.max_uncertain_traffic_share | 0.3 |
| child_section.min_parent_relevant_traffic_retained | 0.8 |
| child_section.min_relevant_traffic_share | 0.7 |
| child_section.min_sampled_count | 50 |
| child_section.min_urls | 2 |

## Assumptions and limitations

- The logs hold only the **top** pages by volume, so every number here describes a biased sample of what the target list really matches.
- Target level (site / section / page) is a heuristic: an entry with no observed URL below it is treated as a page.
- Narrowing uses one path level per run (the first segment below the entry). Deeper narrowing happens on the next run of the loop.
- Removing a parent also stops the pages under it that no supported child covers.
- A narrowing `add` row reports match-log evidence for `url_count` and `sampled_count`, because the child only re-covers URLs that already match the parent. Keep that note when Task 3 merges the two lists.
- A child that is already a target-list entry cannot appear in a parent's child list; its URLs are attributed to it.
- Scores in the CSV files are rounded half up (floor(x + 0.5)); shares are written with four decimals. An empty cell means 'no data', not zero.
- A REMOVE decision is a removal candidate, never an automatic change. Human approval is required before the target list is edited.
- A narrowing must retain at least the configured share of both relevant traffic and all potentially useful traffic. Review-band or unmeasurable pages outside the supported children stay in REVIEW rather than being silently discarded.
- Decisions use the **attributed** metrics (the URLs Task 1 gave the entry). Removal rows report the **covered** metrics (every URL the entry matches today), so one row's numbers all describe the same population.

## Validation

Task 2 output validation: **PASS**
