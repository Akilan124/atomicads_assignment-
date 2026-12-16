# Task 3 - Mine the misses report

Generated from the files Task 1 wrote. Every number below comes from this run.

## What was read

- miss-log URLs: 60
- sampled requests in the miss log: 2762
- scored rows used: 60
- audit records used: 60
- audit records ignored (not miss-log URLs): 61
- audit trail found: yes
- relevant pages (score >= 70): 10
- review-band pages (40-69): 7
- pages below the review band: 43
- pages we could not measure: 7

## Entries to add

Ranked by relevance first, then by traffic.

| target | level | score | miss-log URLs | sampled requests | reason |
|---|---|---|---|---|---|
| budgetmortgageblog.org/loan/preapproval-steps | page | 84 | 1 | 58 | single relevant page (score 84, 58 sampled request(s)); one page is not enough to promote the site or the section, so add this page |
| homefinancecorner.net/mortgages/down-payment | page | 82 | 1 | 70 | single relevant page (score 82, 70 sampled request(s)); one page is not enough to promote the site or the section, so add this page |
| starterhomejournal.com/new-construction/what-to-check | page | 78 | 1 | 73 | single relevant page (score 78, 73 sampled request(s)); one page is not enough to promote the site or the section, so add this page |
| smalltownhomeblog.com/buying/first-home-checklist | page | 77 | 1 | 90 | single relevant page (score 77, 90 sampled request(s)); one page is not enough to promote the site or the section, so add this page |
| backyardlivingguide.net/patio/outdoor-living | page | 74 | 1 | 47 | single relevant page (score 74, 47 sampled request(s)); one page is not enough to promote the site or the section, so add this page |
| homesandyards.net/landscaping/front-yard-design | page | 74 | 1 | 31 | single relevant page (score 74, 31 sampled request(s)); one page is not enough to promote the site or the section, so add this page |
| suburbguide.org/relocation/school-districts | page | 74 | 1 | 27 | single relevant page (score 74, 27 sampled request(s)); one page is not enough to promote the site or the section, so add this page |
| mortgagehelpdesk.org/guides/fixed-vs-adjustable | page | 73 | 1 | 68 | single relevant page (score 73, 68 sampled request(s)); one page is not enough to promote the site or the section, so add this page |
| newbuilddiary.net/floor-plans/three-bedroom-layout | page | 71 | 1 | 76 | single relevant page (score 71, 76 sampled request(s)); one page is not enough to promote the site or the section, so add this page |
| builderwatch.info/new-homes/builder-warranty | page | 70 | 1 | 22 | single relevant page (score 70, 22 sampled request(s)); one page is not enough to promote the site or the section, so add this page |

`miss-log URLs` is how many miss-log URLs the entry would match, and `sampled requests` is their traffic - the evidence behind the row. The score is the traffic-weighted mean of the scores of those URLs.

## The level of each recommendation

- site: 0
- section: 0
- page: 10

No site and no section was proposed. A site or section needs at least two certain relevant supporting pages and enough relevant traffic; uncertain or conflicting pages do not count as support. Where that evidence is missing, the safe recommendation is the page itself. A buyer who sees more certain traffic from the same domain in the next run can promote it later.

## Review queue

Pages a human has to look at: 11.
- conflicting evidence: 4
- review band (40-69): 7

The full queue is in `task3_review_queue.csv`, with `reason_for_review`, `missing_evidence` and `what_to_check` for every URL.

## Every miss-log URL

| status | pages |
|---|---|
| ADD | 10 |
| REVIEW | 11 |
| REJECT | 39 |
| COVERED | 0 |

`ADD` = the URL is the evidence for an entry we propose to add. `REVIEW` = a human has to look at it. `REJECT` = scored, not relevant, and the evidence is good enough to say so. `COVERED` = an existing entry already matches it.

## Thresholds used

The score bands come from the `scoring:` block of `config/campaign.yaml` (the same bands Task 1 and Task 2 use). The rest comes from the `task3:` block. They are **unvalidated placeholders**, chosen as conservative evidence floors but not fitted to labels. No labelled data exists, so no accuracy is claimed.

| threshold | value |
|---|---|
| scoring.relevant_min | 70 |
| scoring.review_min | 40 |
| site.max_uncertain_traffic_share | 0.3 |
| site.min_relevant_sampled_count | 50 |
| site.min_relevant_traffic_share | 0.7 |
| site.min_relevant_urls | 2 |
| section.max_uncertain_traffic_share | 0.3 |
| section.min_relevant_sampled_count | 50 |
| section.min_relevant_traffic_share | 0.7 |
| section.min_relevant_urls | 2 |

## Assumptions and limitations

- The logs hold only the **top** pages by volume, so every number here describes a biased sample of the inventory we are missing.
- A domain or a section is only added when at least two observed pages are certainly relevant and mostly relevant traffic; one relevant page is never enough to promote a whole domain.
- Task 1's final score is reused directly. A semantically relevant page is not rejected for lacking a separate lexicon term, while uncertain or conflicting pages stay in review and never support an addition.
- A page-level entry matches that page and almost nothing else, so it is precise but it does not catch the articles published there tomorrow.
- A crawl failure is uncertainty, never proof of irrelevance: those pages go to the review queue instead of being rejected.
- The traffic-weighted score of an entry describes the pages it would match, including the irrelevant ones - that is the relevance of the entry as a whole.
- A URL that looks relevant on a keyword but scores below the review band stays out of the recommendations; keyword shape is not ground truth.

## Validation

Task 3 output validation: **PASS**
