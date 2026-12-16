# AtomicAds contextual targeting feedback loop

## 1. Data and scoring method

Evidence here comes only from the supplied CSVs: **50 targets, 61 match URLs, and 60 miss URLs**. This is much smaller than the assignment-scale 1,000/10,000/10,000 files, so full-data validation was impossible. No reviewed labels exist; therefore no accuracy, precision, or recall claim is made.

URL-first scoring parses domain, section, and slug; removes dates, IDs, hashes, and configured web extensions; and expands compound terms. A curated phrase lexicon captures housing topics and traps. `sentence-transformers/all-MiniLM-L6-v2` supplies semantic similarity to brief prototypes. Production fusion is weighted: `0.6 * semantic + 0.4 * lexical`, followed by exclusion caps for topics such as celebrity, recipe, sports, and rentals. Noisy-OR, confidence-aware weighting, and logistic fusion are configurable; logistic runs only with explicit reviewed labels containing both classes, otherwise it falls back to weighted.

Bands remain **70–100 relevant, 40–69 REVIEW, 0–39 irrelevant**. They are conservative hypotheses, not fitted cut-offs. Every row records URL-only or crawl scoring plus a short reason.

## 2. Crawl rule and outcomes

Crawl only opaque URLs or URL scores of 35–65: either case lacks confidence. Crawl budgets are split between opaque and uncertain groups. The crawler checks each hop’s full robots origin, caps every domain at one request/second including redirect and robots requests, identifies itself, caches responses and robots rules (24-hour robots TTL), and records failures. Robots-policy failures are re-evaluated instead of becoming permanent cache failures.

Of 121 logical URLs, **31 were crawl candidates** (1 opaque, 30 uncertain): 28 fetch failures, 3 insufficient-content responses, and **0 usable pages** in the verified run. Failures were mixed: 15 HTTP 404, 4 HTTP 403, 1 HTTP 405, 1 redirect-limit failure, 1 robots HTTP 301, and 6 DNS failures. Unreadable pages retain their URL score but are marked uncertain, never silently dropped or treated as irrelevant.

## 3. Sanity checks

| Log | Relevant | REVIEW | Irrelevant |
|---|---:|---:|---:|
| Match URLs (61) | 19 / 1,439 requests | 23 / 1,151 | 19 / 922 |
| Miss URLs (60) | 10 / 562 requests | 7 / 364 | 43 / 1,836 |

No crawl produced usable content, so URL/content agreement cannot be measured. Lexical and semantic signals disagreed on 30/121 URLs; adding domain context changed 19 bands, with mean absolute score change 8.9.

Examples: `budgetmortgageblog.org/loan/preapproval-steps` scored 84 (clear “pre approval”); `zillow.com/learn/mortgage-preapproval` scored 58 (relevant phrase, crawl failed); `realtor.com/realestateandhomes-detail/123-main-st` scored 5 (opaque numeric slug); `zillow.com/homes/for_sale` scored 20 despite “homes”; and `zillow.com/learn/celebrity-home-tour` was capped at 25 by the celebrity exclusion.

## 4. Task 2 findings

All **50 targets are REVIEW**, with zero removal or narrowing recommendations. The supplied target has at most three observed URLs, while production safety requires 5 URLs, 5 distinct URLs, and 100 sampled requests. One URL never justifies removal. Conflicts, uncertainty, mixed relevance, insufficient traffic, and insufficiently broad narrowing also stay REVIEW. Source target data is never edited; removals are proposals requiring explicit human approval.

Entry scores use a traffic-weighted mean of page scores. Removal rows report every currently matched URL; additions report their miss-log evidence. Task 2 and Task 3 artifacts carry input/config hashes, so stale stage output cannot be published after Task 1 evidence changes.

## 5. Task 3 findings

Task 3 proposes **10 page-level additions, 11 reviews, and 39 rejects**. Top additions are `budgetmortgageblog.org/loan/preapproval-steps` (84), `homefinancecorner.net/mortgages/down-payment` (82), and `starterhomejournal.com/new-construction/what-to-check` (78). Semantic relevance is sufficient; no separate keyword rule is required. A site or section needs at least two distinct, certain relevant pages; uncertain or conflicting pages stay REVIEW and never support an ADD. Normalized duplicate URLs share one candidate and one status: if any spelling is uncertain or conflicting, every spelling stays REVIEW. Every raw miss is audited exactly once.

## 6. Task 4 production loop

Run offline scoring/audits daily and publish a versioned target-list candidate. Online bidding uses only a compiled in-memory prefix lookup. Pipeline: deduplicate URLs → sample low-volume candidates → score → crawl only uncached uncertain URLs → aggregate traffic-weighted evidence → emit ADD/REMOVE proposals → human review → staged publish.

Production thresholds remain configuration, with absolute safety floors. Reviewers approve every removal and promotion; the source list changes only after approval. Topic drift is checked by reviewing newly added entries, monitoring score distributions and lexical/semantic disagreement, and revalidating brief terms. False negatives are sampled weekly from rejected misses and human-labelled; missed pages trigger threshold review. Caches prevent repeat fetches; sampling controls crawl cost. Each publish stores input/config hashes, evidence, approver, reason, and rollback version; bad changes revert the previous target-list version.

## 7. Scale, cost, and latency

**Measured locally:** committed run scored 121 URLs in 3.23 s (37.5 URLs/s); observed adjacent runs took 2.51–3.98 s, so projections use the slower 30.4 URLs/s. Bounded-cache matcher throughput was 1.20M repeated lookups/s but 96.4k unique lookups/s: versus uncached baselines of 132.7k/s and 149.1k/s, the cache helped repeated traffic by 9.1x yet cost about 1.55x on unique lookups, so production should benchmark cache policy rather than assume it wins. **Projection, assuming 100M requests/day:** average online load is 1,157 requests/s. If every bid URL were unique and every record needed offline scoring, one core would need 914 CPU-hours/day; 16 ideal workers would take 57.1 hours, so deduplication or more compute is mandatory. Current output sizes imply about 104.2 GB/day (93.5 bytes/scored row + 948.4 bytes/audit record). Using explicit assumptions of $0.09/CPU-hour, $0.05/GB-day, 50,000 crawl attempts/day, and 0.5 MB/page, the worst-case arithmetic is **$82.23 scoring + $5.21 storage + $1.25 transfer = $88.69/day**, before operations, model, and crawler infrastructure. These are projections, not measured provider bills; actual unique-URL volume is unknown.

## 8. Next week and limitations

First priority is a reviewed, balanced label set to calibrate thresholds and compare fusion methods. Then run the assignment-scale files, improve crawl success, add response-cache TTL/backoff, and build reviewer/rollback tooling. Current limitations: tiny supplied sample; no labels; 0/31 usable crawls; response failures limit content validation; no reviewer UI; and target row 41 contains `my movingreviews.com` (warning only, no matched traffic, source left unchanged).
