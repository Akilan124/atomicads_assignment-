# AtomicAds contextual targeting - write-up

**Brief:** score web pages against a US-homebuilder campaign brief, say which
target-list entries to remove, and say which sites, sections or pages to add.

**Everything below was measured on the supplied data** (50 targets, 61 match-log
URLs, 60 miss-log URLs). There are no labels, so no accuracy is claimed.

---

## 1. Scoring method, and why

A page is scored **from its URL first**, and only crawled when the URL cannot
carry the answer.

1. **Parse.** Split the path on `/ - _ .`; drop years, day/month numbers, long
   numeric IDs, hex hashes and extensions; strip simple plurals. Fewer than 2
   meaningful tokens = **opaque**.
2. **Lexicon.** The brief's phrases are matched with the same tokenizer, longest
   phrase first, one count per phrase; a negative phrase wins ties. This catches
   the literal topics (`new construction`, `floor plan`) and the traps
   (`recipe`, `celebrity`, `homes for rent`).
3. **Embedding.** The URL text (`section + slug + domain`) goes through
   `all-MiniLM-L6-v2` and is compared with 8 positive and 8 negative prototype
   sentences; the best-positive-minus-best-negative margin is mapped to 0-100.
   This catches paraphrases the lexicon misses (`first-time-homebuyer-guide`
   has no brief phrase but scores 100 semantically).
4. **Fusion and caps.** `0.6 * semantic + 0.4 * lexical`; a strong negative caps
   the score at 25, a weak one at 55 unless a primary-topic override applies,
   an opaque URL with no lexicon hit at 55. Contradictions set `review_required`.
5. **Bands.** `>= 70` relevant, `40-69` review, `< 40` not relevant - placeholders
   scaled to these logs, not fitted to labels.

Every score carries a one-line reason a buyer can read, and `scored_from`
records whether it came from the URL alone, from the page, or from a failed fetch.

## 2. Crawl rule, and how many pages were crawled

A page is fetched only when the URL is opaque (group A) or its URL-only score is
in the 35-65 band (group B). Each group gets half of a 200-page budget,
candidates are ranked by `sampled_count`, unused budget rolls over.

**In this run: 40 of 121 URLs (33%) were crawl candidates. 36 fetches failed, 3
pages had too little text, 1 succeeded.** The supplied URLs are largely not
resolvable from this machine (20 x HTTP 404, DNS failures), so the crawl
contributed almost nothing here - and that is the honest result. Failures are
never dropped: the URL-only score is kept, `scored_from=crawl_failed` is
recorded, and the page becomes **uncertain**, so it can never be evidence for a
removal.

## 3. Sanity checks (no labels needed)

| Check | Result |
|---|---|
| Bands, match log (URLs / traffic of 3,512) | 12 / 896 relevant, 28 / 1,559 review, 21 / 1,057 below 40 |
| Bands, miss log (URLs / traffic of 2,762) | 6 / 324 relevant, 11 / 602 review, 43 / 1,836 below 40 |
| Path-only vs path + domain | 121 URLs, mean absolute score change **9.2**, **19 band changes** - the domain carries real signal |
| Lexicon vs embedding | disagree on **40 of 121** URLs, mostly "no brief phrase but clearly on-topic" - why both are kept |
| URL score vs content score | only **1** page was crawled successfully (URL 53 -> content 29), so this check is effectively empty: the weakest part of the submission, and a data problem rather than a code problem |
| Keyword traps | `zillow.com/homes` (65) and `realtor.com/realestateandhomes-detail` (5) are the domain-name trap; `nahb.org/blog` (84) is a relevant-looking domain with irrelevant articles under it |

## 4. Task 2 - what to remove

50 targets audited: **KEEP 3, NARROW 0, REMOVE 5, REVIEW 42.** 42 targets go
to a human - 24 for thin evidence, 18 for mixed evidence. No child section
cleared the evidence bar, so no narrowing was proposed.

The five removals, each 100% irrelevant traffic and 0% relevant:
`nar.realtor/research-and-statistics` (105 requests),
`newhomesource.com/resourcecenter` (102), `nahb.org/blog` (84),
`realtor.com/realestateandhomes-detail` (78), `zillow.com/homes` (65).
**Each rests on a single URL** - the weakest evidence here, and the report names
all five as such. A buyer should look at one page before removing a section.

## 5. Task 3 - what to add

60 miss-log URLs, 2,762 requests: **ADD 6, REVIEW 12, REJECT 42**, every URL
accounted for exactly once. The six additions are all **page-level**
(`homefinancecorner.net/mortgages/down-payment` 82,
`starterhomejournal.com/new-construction/what-to-check` 78,
`backyardlivingguide.net/patio/outdoor-living` 74,
`homesandyards.net/landscaping/front-yard-design` 74,
`suburbguide.org/relocation/school-districts` 74,
`newbuilddiary.net/floor-plans/three-bedroom-layout` 71).

**No site and no section was proposed, and that is the point:** every relevant
miss page sits on a domain or section with one observed page. Promoting a whole
domain on one page is how false additions happen, so one page never promotes a
domain. Twelve pages (11 unreadable, 1 in the review band) go to the queue, not
to the list.

`outputs/recommendations.csv` holds the 5 removals and the 6 additions in the
assignment schema (`target,action,level,score,url_count,sampled_count,reason`).
Task 1's own recommendation file is preserved verbatim as
`outputs/task1_recommendations.csv`.

## 6. The loop in production (full detail in `production_loop.md`)

Nightly: score the new URLs, crawl a budgeted slice, mine the misses. Weekly:
audit every target, put the changes in front of a buyer, publish. Monthly:
re-tune the thresholds from the buyer's decisions - the first real labels this
project will have.

**The score never runs in the bid path.** The ad server keeps doing what it
does today - one in-memory prefix lookup (190,000/s on one core, measured) -
against a published target list. Nothing goes live without a human: removals
and site/section additions need senior approval, page additions can be batch
approved. Safeguards: a change-set cap (50 adds, 25 removes, <= 5% of matched
traffic per publish), a 30-day re-audit with expiry, a versioned brief stamped
on every entry, one-command rollback. Crawling: cache every response, respect
robots.txt, 1 request/s/domain, budget ordered by traffic.

## 7. Cost at scale (estimates; the arithmetic is in `production_loop.md`)

At the brief's scale - 100M bid requests per period, 20% matched, 80% missed:
online matching is ~526 core-seconds in total (~0.15 core-hours, measured
lookup rate); offline scoring is ~9.1 core-hours per period at the measured
58.8 URLs/s/core; crawling is rationed by budget (50,000 pages/day is ~4.2
core-hours, ~7.5 GB). Total ~13.5 core-hours and ~7.5 GB per day, roughly
**$1/day** of on-demand compute and bandwidth. The loop is cheap next to the
media it touches; the expensive things are the buyer's ~2 review-hours a week
and the risk of a wrong removal.

## 8. What failed, and what another week would buy

**What failed:** 36 of 40 crawls failed, so the URL-vs-content agreement check
is nearly empty - the biggest hole in this submission. The supplied logs are a
curated slice (top pages per host), so the scale estimates are optimistic. The
crawl cache never expires, so a long-running service would need a TTL and a
failure back-off. With no labels, every threshold is a placeholder.

**With another week:** (1) get 50-100 human labels on the review sample and
refit the bands, caps and margin mapping - that turns the placeholders into
measurements; (2) re-run the crawl against URLs that resolve, to fill the
URL-vs-content agreement table; (3) build the review UI, because the review
decisions are the label set; (4) add the cache TTL, the failure back-off and
the versioned target-list publisher; (5) a stretch agent that decides what is
worth crawling and writes its own audit trail.
