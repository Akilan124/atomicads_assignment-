# Production feedback loop (Task 4)

## Scope and evidence labels

This document separates three things:

- **Measured**: current repository outputs and local benchmarks.
- **Implemented**: behaviour present in this repository.
- **Production design / projection**: proposed service controls or arithmetic under stated assumptions.

Measured evidence comes from the supplied **50-target, 61-match-URL, 60-miss-URL** sample. The assignment describes 1,000/10,000/10,000 files and roughly 100M bid requests, but those full files are not present. No full-data validation or accuracy claim is possible.

## 1. Online and offline split

### Online hot path (designed)

For each bid request, use a compiled in-memory prefix trie over the published target list. Matching remains slash-boundary aware; longest/specific target is retained for attribution. Online work performs no embedding, crawl, or model inference. Target-list publication swaps an immutable pointer, so in-flight bids keep a consistent version.

The Python matcher is suitable for offline auditing, not the production request path. Local benchmark: **1.20M repeated lookups/s** with the bounded cache, but **96.4k unique lookups/s**. The cache sped repeated traffic by 9.1x over the uncached 132.7k/s baseline, but made unique-only traffic about 1.55x slower than the uncached 149.1k/s baseline. Cache policy must follow measured traffic repetition rather than assume a universal win. A compiled service must be benchmarked separately before production.

### Offline feedback loop (implemented pipeline)

1. Validate source files without rewriting them.
2. Parse, normalize, and deduplicate logged URLs.
3. Score URL text with lexicon + MiniLM + configured fusion.
4. Crawl only opaque or uncertain URLs.
5. Aggregate final page scores by target and traffic.
6. Produce Task 2 removal/narrowing proposals and Task 3 addition proposals.
7. Require human approval and publish a new target-list version.

`python main.py --data-dir data --output-dir outputs` runs Task 1, Task 2, Task 3, and final integration. A failed stage exits nonzero and removes stale final output.

## 2. Schedule

**Production design:** run ingestion and scoring continuously or hourly; run aggregation daily; review high-impact changes daily; publish approved versions daily or weekly. Crawling is budgeted per run, never unbounded. A weekly backfill handles low-volume URLs and sampled false-negative checks.

The current repository is a one-command batch pipeline, not a scheduler, reviewer UI, or automatic publisher.

## 3. Scoring and crawl policy

### Scoring (implemented)

- URL parsing retains domain, section, and slug meaning while dropping dates, IDs, hashes, and configured web extensions.
- Lexicon matches longest phrases first. Contextual phrases override isolated tokens; generic `warranty` is not a positive phrase, while `builder warranty` is.
- `sentence-transformers/all-MiniLM-L6-v2` compares URL/page text with brief prototypes.
- Production fusion: `0.6 * semantic + 0.4 * lexical`, with exclusion caps and conflict flags.
- Noisy-OR, confidence-aware weighting, and logistic fusion are configurable. Logistic is available only with explicit reviewed labels containing both relevant and irrelevant classes; otherwise it falls back to weighted.
- Bands: 70–100 relevant, 40–69 REVIEW, 0–39 irrelevant.

### Crawl trigger (implemented)

Crawl when the URL is opaque or its URL-only score is 35–65. Separate budgets cover opaque and uncertain groups. Crawled pages are cleaned and rescored from title, headings, and a bounded body excerpt.

### Politeness and caching (implemented)

- descriptive user agent: `AtomicAds-RelevanceBot/1.0 (+https://atomicads.ai/bot)`;
- at most one request/second/domain, including redirect hops and robots requests;
- robots.txt checked before every hop for that hop's full origin (scheme, host, port);
- robots errors fail closed; robots cache TTL is 24 hours and files publish atomically;
- response cache avoids fetching a URL twice;
- HTTP/network failures are cached, while robots-policy failures are not permanently cached;
- failures retain URL-only score, are marked uncertain, and appear in audit output.

**Not implemented:** response-cache TTL/backoff and a distributed crawler scheduler. These are production requirements, not current capabilities.

## 4. Decision thresholds

### Task 2 (implemented)

Production defaults require:

- at least 5 observed URLs;
- at least 5 distinct normalized URLs;
- at least 100 sampled requests.

Code also enforces an absolute floor of 2 distinct measured URLs for removal, even in sample/test mode. Evidence must include traffic, URL diversity, relevance, and confidence. A scorer `review_required` conflict blocks removal and narrowing.

Removal requires mostly irrelevant traffic and URL share, low relevant traffic, and bounded uncertainty. It is only a recommendation; the source target list is never edited, every removal reason says human approval is required, and publication is blocked without approval.

A narrowing must have supported child sections (at least 2 distinct URLs each), retain at least 80% of relevant traffic **and** at least 80% of all potentially useful/non-irrelevant traffic, and keep unresolved traffic outside children within the uncertainty limit. Parent removal and every child addition travel together.

### Task 3 (implemented)

Site or section promotion requires at least 2 distinct, certain relevant pages, sufficient relevant traffic/share, and bounded uncertainty. Uncertain or conflicting pages never support an ADD. Semantic relevance alone is sufficient; a keyword match is not required. Otherwise the recommendation stays at page level. Normalized duplicates produce one recommendation while every raw miss receives exactly one audit outcome.

All thresholds remain **unvalidated placeholders** until reviewed labels exist.

## 5. Sampling, deduplication, and review

### Production sampling design

Score every unique URL cheaply from URL text. For crawling, rank uncertain URLs by sampled traffic and domain diversity, then apply a strict crawl budget. Sample low-volume domains separately so popular domains cannot consume the entire budget. Deduplicate normalized URLs before embedding, but preserve raw log rows for traffic-weighted aggregation and exact audit coverage.

### Human review (implemented queues; production workflow designed)

Current sample produces **50 Task 2 reviews + 11 Task 3 reviews = 61 items**. At two minutes per item, review takes about **122 minutes** for this sample.

Production review queue:

1. all proposed removals and narrowings;
2. all high-traffic additions;
3. stratified sample of remaining additions/reviews by score band, domain, and traffic decile;
4. unresolved conflicts and crawl failures.

Reviewer records target, action, evidence, decision, reason, and timestamp. Only approved changes enter a publish candidate. The source list is immutable during analysis.

## 6. Measurement, drift, and false negatives

### Launch measurement (designed)

- Primary: reviewed relevance on a fixed stratified label set.
- Secondary: weekly sampled precision for matched traffic and recall for missed traffic.
- Guardrails: crawl success rate, duplicate rate, uncertain-traffic share, reviewer disagreement, and change volume.
- Holdout: keep a stable set of URLs/pages out of threshold tuning.

No current accuracy number exists because no labels were supplied.

### Topic-drift monitoring (designed)

Track score-band distribution, lexical/semantic disagreement, negative-phrase hits, new-domain concentration, and embeddings of newly added pages. A material distribution shift triggers brief/prototype review and can pause publication. New target entries are re-scored on later runs; accumulated off-topic inventory is caught before another expansion.

### False-negative monitoring (designed)

Stratified-sample rejected miss URLs weekly, including high-score rejects, conflicting scores, newly crawled pages, and domains adjacent to approved additions. Human labels feed a versioned threshold review. Recall deterioration blocks rollout. Threshold changes are never applied directly from one anecdote.

## 7. Scale, latency, and cost arithmetic

### Measured inputs

- real-model scoring: committed run scored 121 URLs in **3.23 s = 37.5 URLs/s** on this local CPU after model load; observed adjacent runs took 2.51–3.98 s, so projections below use the slower observed rate;
- matcher: 30,500 repeated lookups in median **0.0253 s**; 50,000 unique lookups in median **0.5184 s**;
- Task 2 synthetic workload: 1,000 targets / 10,000 records took **51.32 s** pre-cache/no-index, **9.72 s** cached/no-index, and **0.0883 s** cached/indexed, including index construction; checksums matched;
- current storage: scored row **93.5 bytes**; audit record **948.4 bytes**.

### Projection assumptions

To turn “about 100M bid requests” into daily numbers, assume **100M requests/day**, 20M matched and 80M missed. This period is an explicit assumption; the assignment does not define it.

- average online rate: `100,000,000 / 86,400 = 1,157 requests/s`;
- matched rate: about 231/s; missed rate: about 926/s;
- worst-case one-core offline scoring: `100,000,000 / 30.4 ≈ 3,289,474 s = 913.7 CPU-hours/day`;
- 16 workers, ideal linear scaling: `913.7 / 16 = 57.1 hours` wall time, so this unique-URL-every-request assumption is not feasible on 16 workers;
- daily scored + audit storage: `100M * (93.5 + 948.4) bytes ≈ 104.2 GB/day`;
- controlled crawl budget assumption: 50,000 unique pages/day at 0.5 MB/page = 25 GB/day transferred.

Price assumptions: **$0.09/CPU-hour**, **$0.05/GB-day**, and **$0.05/GB transfer**.

| Item | Formula | Daily estimate |
|---|---:|---:|
| Offline scoring CPU | 913.7 h × $0.09 | $82.23 |
| Scored + audit storage | 104.2 GB × $0.05 | $5.21 |
| Controlled crawl transfer | 25 GB × $0.05 | $1.25 |
| **Illustrative subtotal** | $82.23 + $5.21 + $1.25 | **$88.69/day** |

This subtotal excludes crawler orchestration, HTML extraction, model serving/hosting, logs/metrics, database overhead, retries, and egress beyond the stated transfer. It is an **arithmetic projection, not a provider quote or measured bill**. Production pricing and throughput must be measured on chosen infrastructure.

Naively applying the sample crawl-candidate rate (31/121 = 25.6%) would produce 25.6M crawl attempts/day. That is not an acceptable plan: deduplication, traffic/domain sampling, cache hits, and the crawl budget are required.

## 8. Publication, monitoring, and rollback

1. Freeze input/config hashes and produce an immutable candidate list.
2. Validate schemas, evidence, duplicate rules, removal approvals, and narrowing parent/child pairing.
3. Shadow the candidate against live bids for one reporting interval.
4. Require human approval for removals, narrowings, and sampled additions.
5. Publish a small canary version (for example 5% of traffic), then expand.
6. Compare precision/recall proxies, spend, latency, crawl success, and reviewer disagreement against the prior version.
7. Automatically or manually roll back to the prior immutable target-list version when guardrails fail.

Each version stores configuration hash, input window, evidence, proposed diff, approver, decision reason, publication time, and previous version ID. Rollback is a pointer swap; it does not require rebuilding the list.

## 9. Known current limitations

- supplied data is tiny and has no labels;
- production removal thresholds cannot fire on this sample;
- none of 31 crawl candidates yielded usable content in the verified run;
- response cache has no TTL/backoff;
- no reviewer UI, scheduler, distributed queue, or automatic rollback service exists;
- `my movingreviews.com` produces a source warning but receives no matched traffic;
- current Python matcher is not the intended production online matcher.
