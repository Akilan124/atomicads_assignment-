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
- task 2 runtime: 0.03 s

## Decisions

| decision | targets |
|---|---|
| KEEP | 3 |
| NARROW | 0 |
| REMOVE | 5 |
| REVIEW | 42 |

Target-list entries that are mostly relevant and are kept whole: 3.

## Removals

| target | level | covered URLs | covered requests | owned elsewhere | attributed URLs | attributed requests | score |
|---|---|---|---|---|---|---|---|
| nar.realtor/research-and-statistics | section | 1 | 105 | 0 | 1 | 105 | 18 |
| newhomesource.com/resourcecenter | section | 1 | 102 | 0 | 1 | 102 | 13 |
| nahb.org/blog | section | 1 | 84 | 0 | 1 | 84 | 23 |
| realtor.com/realestateandhomes-detail | section | 1 | 78 | 0 | 1 | 78 | 5 |
| zillow.com/homes | section | 1 | 65 | 0 | 1 | 65 | 20 |

`covered` = every URL the entry matches today. `owned elsewhere` = covered URLs that a more specific entry owns, so they keep matching after a removal. `attributed` = the URLs that actually lose this match - that is the business impact of a removal.

### Single-URL evidence

5 of the 5 removal recommendations rest on a single observed URL:
- nar.realtor/research-and-statistics: 1 URL, 105 sampled request(s), score 18
- newhomesource.com/resourcecenter: 1 URL, 102 sampled request(s), score 13
- nahb.org/blog: 1 URL, 84 sampled request(s), score 23
- realtor.com/realestateandhomes-detail: 1 URL, 78 sampled request(s), score 5
- zillow.com/homes: 1 URL, 65 sampled request(s), score 20

That is thin evidence: the logs hold only the top pages by volume, so one observed URL does not mean the entry brings only that page. These rows should be confirmed before the target list is changed.

## Narrowing

No target produced a narrowing recommendation: 0 supported child section(s) were found in the whole target list. A child needs at least 2 URLs, 50 sampled requests and 70% relevant traffic.

## Review queue

Targets a human has to look at: 42.
- mixed evidence: 18
- not enough evidence: 24
- targets with candidate pages listed: 9

The full queue is in `task2_review_queue.csv`, with `reason_for_review`, `missing_evidence`, `what_to_check` and the candidate pages.

## Crawl limitations

| crawl status | URLs |
|---|---|
| fetch_failed | 26 |
| insufficient_content | 2 |
| not_candidate | 32 |
| success | 1 |

Targets with at least one URL we could not measure: 28.

A failed or skipped crawl leaves only the URL-only score. Those pages are never proof of irrelevance: the removal rule refuses to fire while too much of the traffic is unmeasurable.

## Thresholds used

All thresholds come from `config/campaign.yaml` under `task2:`. They are **unvalidated placeholders**: they were scaled to the size of the supplied logs, not fitted to labels. No labelled data exists, so no accuracy is claimed.

| threshold | value |
|---|---|
| relevant_score_min | 70 |
| review_score_min | 40 |
| min_urls | 1 |
| min_sampled_count | 50 |
| remove.max_relevant_traffic_share | 0.2 |
| remove.max_uncertain_traffic_share | 0.3 |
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
- Decisions use the **attributed** metrics (the URLs Task 1 gave the entry). Removal rows report the **covered** metrics (every URL the entry matches today), so one row's numbers all describe the same population.

## Validation

Task 2 output validation: **PASS**
