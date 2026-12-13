# The production loop

How this pipeline runs continuously against live bid logs, and what it would cost
at the scale the brief describes.

**Scope of this document.** Everything in `outputs/` was produced offline from the
three supplied CSVs. This file describes the same code as a scheduled service.
Every number below is either **measured** in this repository or an **estimate**;
estimates are labelled as such and the arithmetic is shown so they can be checked.

---

## 0. The one thing to keep straight: offline analysis vs online bidding

The loop has two halves that never touch each other inside a request:

| | Offline analysis (the loop) | Online bidding (the hot path) |
|---|---|---|
| Runs | nightly / weekly, batch | 100M times per period, per bid request |
| Work | URL parsing, scoring, budgeted crawling, grouping, decision rules, audit files | one in-memory prefix lookup of the page URL against the published target list |
| Model | MiniLM embedding + lexicon + caps | none |
| Output | a proposed change to the target list | "this request matches target X" (unchanged behaviour) |
| Latency budget | minutes to hours | unchanged from today; the score never enters the request path |
| Cost driver | CPU for scoring, bandwidth + politeness for crawling | the ad server's existing matching cost |

The relevance score is **never computed during a bid request**. The loop changes
one thing: the contents of the target list. The ad server keeps doing what it
does today - a prefix lookup - it just looks up a slightly different list.
That is what keeps the online path free of model latency and model cost.

Measured for the lookup step: **190,000 prefix lookups/second on one core**
(`matcher.TargetMatcher.match`, 12,200 lookups in 0.064 s on this machine).
At 100M requests that is **~526 core-seconds** of matching in total, i.e. ~0.15
core-hours, before the ad server's own request handling. Estimate: this is not
the bottleneck and it does not grow with the size of the target list (the lookup
is a hash-set probe per path prefix).

---

## 1. Schedule

| When | What | Inputs | Outputs |
|---|---|---|---|
| **Every bid request (online)** | prefix match against the published target list | current target-list version | match / no match (unchanged) |
| **Nightly** | score new + changed URLs, crawl the budgeted uncertain slice | yesterday's bid logs (sampled), crawl cache | `scored_*.csv` deltas, crawl report, fresh page scores |
| **Nightly** | Task 3 mine-the-misses pass over the miss log | scored misses + audit trail | candidate audit, review queue (URL level) |
| **Weekly** | Task 2 match-audit pass over every target | scored matches + audit trail | target audit, recommendation rows, review queue (target level) |
| **Weekly, after approval** | publish a new target-list version | approved proposals | versioned target list + changelog |
| **Monthly** | re-tune thresholds from reviewed labels, retire stale entries | review decisions | updated `config/campaign.yaml` thresholds, expired entries |
| **Continuous** | retry failed crawls with backoff; refresh cache entries on TTL | crawl failures, cache | fewer repeated fetches, fewer dead URLs |

Why weekly for the target-list change and nightly for the data: the target list
is the artefact a buyer acts on, and every change to it has a cost (a wrong
removal loses relevant inventory). Scoring is cheap and can run every night, so
the freshest evidence is always available when the weekly decision is made. A
buyer who wants more often can move the publish to daily - the code does not
change, only the cron.

At the scale of the brief, the nightly pass is a batch job over a sampled
extract of the logs, not over 100M rows.

---

## 2. Thresholds

Every threshold lives in `config/campaign.yaml`; no threshold is hard-coded in
the engine. The values below are the ones this run used.

### Relevance bands (shared by Tasks 1, 2 and 3)

| Band | Rule | Meaning |
|---|---|---|
| relevant | `score >= 70` (`scoring.relevant_min`) | on-topic for the brief |
| review | `40 <= score < 70` (`scoring.review_min`) | might be on-topic; a human decides |
| not relevant | `score < 40` | off-topic, **if** the evidence is good enough |

A URL that could not be read (crawl failed, skipped by budget, too little text)
is **uncertain**, whatever its band. Uncertainty is never proof of irrelevance:
uncertain URLs go to the review queue, they are never counted as evidence for a
removal.

### Task 2 - what may be removed from the target list

| Rule | Value | Meaning |
|---|---|---|
| minimum evidence | 1 URL, 50 sampled requests | below this the target is not judged at all |
| REMOVE | >= 70% of the traffic irrelevant AND <= 20% relevant AND <= 30% uncertain | the entry mostly brings off-topic pages |
| KEEP | >= 70% of the traffic relevant | the entry earns its place |
| NARROW | a child section with >= 2 URLs, >= 50 requests, >= 70% relevant, <= 30% uncertain, retaining >= 80% of the parent's relevant traffic | replace a broad entry with narrower ones |
| REVIEW | anything else | a human decides |

### Task 3 - what may be added to the target list

| Rule | Value | Meaning |
|---|---|---|
| site | >= 2 relevant pages, >= 50 relevant sampled requests, >= 70% of the traffic relevant, <= 30% uncertain | the domain itself is on-topic |
| section | the same four rules, applied to the host + first path segment | the section is on-topic |
| page | fallback | one relevant page, not enough to promote the domain or the section |
| review | score in the review band, or off-topic with no usable evidence | a human decides |

**One page is never enough to promote a site or a section.** That is the rule
that keeps false additions out of the list, and it is why this run produced
six page-level additions and no site- or section-level ones.

### A change needs both sides of the same evidence

Removals are measured on the traffic a target *matches* (`covered`), not only
on the traffic it owns (`attributed`), so a removal never assumes that the URLs
it gives up have nowhere else to go.

### These numbers are placeholders

They are scaled to the size of the supplied logs (at most 3 URLs per target), not
fitted to labels - no labelled data exists, so no accuracy is claimed. The
monthly re-tune replaces them with values derived from the review decisions
(see §3), which is the first real source of labels this project will have.

---

## 3. Human review

**Nothing goes live without a person.** The pipeline writes proposals; a buyer
publishes.

### Where a person enters

| Artefact | This run | What the reviewer sees |
|---|---|---|
| `task2_review_queue.csv` | 42 targets | the traffic-weighted scores, the relevant/irrelevant/uncertain split, the URLs behind it, what evidence is missing and what to check |
| `task3_review_queue.csv` | 12 URLs | the score, the crawl status, why it is undecided and what to look at |
| `task2_recommendations.csv` / `task3_recommendations.csv` | 5 removals, 6 additions | the exact proposed edit with its reason |

### Risk-tiered approval

| Change | Approval | Why |
|---|---|---|
| Remove a target carrying > 1% of matched traffic | senior buyer | a wrong removal loses relevant inventory at volume |
| Remove a target whose evidence is a single URL | senior buyer | single-URL removals are the weakest evidence in this run; all 5 removals here are named in `task2_report.md` under "Single-URL evidence" |
| Add a site or section | senior buyer | a broad entry also brings whatever else that domain publishes |
| Add a page | buyer, batch approval | precise, small blast radius |
| Publish any change set | buyer + changelog | every publish is reversible |

### The review decision is the label this project lacks

Every decision - approve, reject, "read the page, it is on-topic" - is stored
with who, when and why. That record is the first labelled data set for this
problem, and it is what the monthly threshold re-tune and any future model
training consume. Without it the thresholds stay placeholders.

### Workload estimate

42 + 12 = 54 review items for this log period. At ~2 minutes per item that is
**~2 hours of buyer time per week** (estimate).

Both queues carry a `sampled_count` column, but the rows are written in
target-list order (Task 2) and miss-log order (Task 3), not in traffic order.
The review tool sorts by `sampled_count` before showing the queue, so the
busiest items are first and a reviewer can stop early - the top 10 items carry
the most traffic. (Sorting the CSV itself was left out on purpose: the audit
files keep a stable, reproducible order tied to the inputs.)

---

## 4. Safeguards

### Against topic drift

The rules marked *policy* are production policy to configure at the publish
step; the rules marked *code* are enforced by the engine in this repository.

| Guard | Rule | Status |
|---|---|---|
| Broad entries need broad evidence | a site or section is added only with >= 2 relevant pages AND >= 70% relevant traffic AND <= 30% uncertain traffic | code (`task3:` thresholds) |
| One page never promotes a domain | the fallback level is `page` | code |
| Never re-add what exists | an entry that is on the list, or is already covered by an entry on the list, is never proposed | code (`check_existing`) |
| Two-sided evidence | a removal needs >= 70% irrelevant traffic and <= 20% relevant traffic - a target cannot be removed while it still brings relevant inventory | code (`task2.remove` thresholds) |
| Cap the change set | at most 50 additions and 25 removals per publish, and at most 5% of matched traffic affected per publish | policy |
| Entries expire | an added entry is re-audited after 30 days; if it no longer reaches the relevant band, it is queued for removal | policy |
| Brief is versioned | each approved entry records the brief version it was approved under. When the brief changes, automatic adds are frozen and every entry is re-audited before the next publish | policy |

### Against repeated crawling

| Guard | Rule | Status in this repository |
|---|---|---|
| Cache every response | the crawler reads `cache/` before the network; a cached response is never fetched twice (`crawler.py`) | implemented (`ResponseCache`) |
| Cache TTL | a cached page is reused for 7 days, then re-fetched (pages change, but not daily) | **not implemented** - the shipped cache never expires an entry; production needs a timestamp in the cache record |
| Negative cache | a failed URL is not retried for 24 h; repeated failures back off exponentially (1 h, 6 h, 24 h, then daily) so a dead URL costs one attempt per day, not one per run | **not implemented** - failures are cached like successes, so today a dead URL is never re-fetched at all; production needs a separate failure TTL + backoff |
| Robots and rate limit | at most 1 request/second/domain, robots.txt respected, descriptive user agent `AtomicAds-RelevanceBot/1.0`, 15 s timeout, 5 redirects max | implemented (`RobotsCache`, per-domain limiter, `crawl:` config) |
| Budget | at most 200 crawls per run, split 50/50 between opaque URLs and uncertain non-opaque URLs, unused budget rolls over, candidates ordered by traffic so the busiest uncertain pages are crawled first | implemented (`Crawler.apply_budget`) |
| Only uncertain pages | a page is fetched only when the URL is opaque or its URL-only score is in the 35-65 band | implemented (`Crawler.select_candidates`) |

The two rows marked *not implemented* are the deliberate gap between this
assignment code and a production service. The assignment's rule - "cache every
response so you never fetch a page twice" - is satisfied by shipping a cache
that never expires; a service that runs for months needs the TTL and the
backoff on top of it. Both are small changes to `ResponseCache` and neither
touches the scoring or the decisions.

### Rollback

Every publish writes a new version of the target list plus a changelog
(`version`, `date`, `added`, `removed`, `approver`). Reverting is one command
against the previous version file. Because the change set is capped (§ above),
the blast radius of a bad publish is bounded and known.

---

## 5. Measurement

There are no labels, so the loop measures itself two ways: offline on the logs,
online on the campaign.

### Offline (every audit, no extra data needed)

| Metric | Where it comes from | What it tells us |
|---|---|---|
| relevant traffic share of the matched set | `task2_target_audit.csv` | the precision proxy of the target list |
| traffic-weighted score of the matched set | same file, before vs after a change | did the change make the matched set more on-topic? |
| matched / missed request split | `data_profile.md`, `evaluation_report.json` | did the list start covering inventory it should cover? |
| uncertain traffic share | `task2_report.md` | how much of the picture is still unknown |
| band distribution on the miss log | `task3_report.md` | how much relevant inventory is still outside the list |

A publish is only accepted when the relevant traffic share of the matched set
**rises** and the matched request volume does not collapse.

### Online (after the list is published)

| Metric | Guardrail |
|---|---|
| relevant-bid rate: share of matched requests whose page is in the relevant band | must not fall after a publish |
| matched request volume and matched inventory breadth | a big drop with no relevant-share gain is a failed publish, not a win |
| spend, CTR and conversions on the matched set | the commercial outcome - the score is a proxy, this is the real thing |
| CPM / cost per relevant bid | the efficiency number a buyer is asked about |
| crawl and compute cost per publish | the loop must stay cheap relative to the media it touches |
| review-queue size and buyer hours per publish | a growing queue means the thresholds no longer match reality |

### A/B discipline

Publish changes in a holdout: a fraction (say 10%) of matched traffic keeps the
old list while the rest gets the new one, for at least one full buying cycle.
The offline numbers are directional; only the online comparison shows whether
the change paid for itself.

---

## 6. Cost and latency at scale

**The scale in the brief:** ~100M bid requests per period, roughly 20% matched
(20M) and 80% missed (80M).

**What this repository's sample actually contains (measured):** 121 URLs,
104 distinct hosts, 6,274 sampled requests in total (3,512 matched, 2,762
missed). `sampled_count` is a 1-in-10 sample of the log traffic, so the sample
represents ~62,740 requests of the log period. The delivered CSVs are a curated
slice (the top pages per host plus the opaque URLs), not a random sample - so
the ratios below are **optimistic**: they over-weight busy URLs, which means the
true distinct-URL count at full scale is higher than the estimate.

### 6.1 Online path - 100M bid requests

| Item | Number | Basis |
|---|---|---|
| prefix lookups | 100M | brief |
| lookup throughput | 190,000/s on one core | measured |
| total matching CPU | ~526 core-seconds (~0.15 core-hours) | estimate from the measured rate |
| average request rate | 13.9K/s at 100M/day | estimate |
| **model calls online** | **0** | design: the score never enters the hot path |
| **added online latency** | **~0** (one hash probe, ~5 us) | estimate from the measured rate |
| added online cost | effectively nil: the ad server already prefix-matches today, the list is the same shape | - |

### 6.2 Offline scoring - the nightly pass

Distinct URLs per period, estimated from the sample's 51.9 requests per URL:
100M / 51.9 ≈ **1.93M distinct URLs** (estimate; optimistic, see above).

| Item | Number | Basis |
|---|---|---|
| URL-first scoring throughput | 58.8 URLs/s per core | measured (MiniLM-L6-v2 on CPU, warm model) |
| scoring CPU for 1.93M URLs | 1.93M / 58.8 ≈ 32,800 core-seconds ≈ **9.1 core-hours** | estimate |
| wall clock on a 16-core box | ~35 minutes | estimate |
| model cost | 0 - local open model, no API calls | - |
| nightly GPU option | not needed at this volume; a GPU box would cut the 9.1 core-hours to well under an hour | - |

### 6.3 Crawling - the expensive part, and the part that must be rationed

Measured on this sample: 40 of 121 URLs (33.1%) were crawl candidates
(1 opaque, 39 uncertain non-opaque); 36 fetches failed, 3 pages had too little
text, 1 succeeded - the supplied URLs are largely not resolvable from this
machine, so the successful-crawl cost is **not** measurable here and is estimated
below instead.

Scaling the 33.1% candidate rate to 1.93M distinct URLs gives ~640K crawl
candidates per period (estimate). Crawling all of them every period is not the
plan: the budget in `config/campaign.yaml` rations it.

| Scenario | Crawls/day | Wall clock (64 workers, distinct hosts, 1 req/s/host) | Bandwidth (est. 150 KB/page) | CPU (est. 0.3 s/page) |
|---|---|---|---|---|
| config budget as shipped (200/run) | 200 | seconds | ~30 MB | ~1 min |
| 50,000/day budget | 50,000 | ~13 min | ~7.5 GB | ~4.2 core-hours |
| uncapped (all candidates) | ~640,000 | ~2.8 h | ~96 GB | ~53 core-hours |

Cost in money, at $0.05/GB egress and a $0.09/hr on-demand vCPU:
the 50K/day scenario is **~$0.40/day of compute and bandwidth** (estimate),
which is noise next to media spend. The uncapped scenario is still only
~$3/day of compute but 96 GB of traffic and 53 core-hours - not the problem; the
problem is politeness and wall-clock, which is why the budget exists.

Crawl latency is irrelevant to the bidder: a crawled page changes a *target-list
proposal* days later. It only matters to the loop's own SLA (nightly batch).

### 6.4 Storage and the audit trail

| Item | Number | Basis |
|---|---|---|
| scored rows | 1 row per distinct URL per period ≈ 1.93M rows/day | estimate |
| CSV size | ~153 bytes/row (measured on `scored_misses.csv`: 9,199 bytes / 60 rows) ≈ **295 MB/day** raw | estimate from the measured row size |
| audit trail (JSONL) | ~809 bytes/record (measured on `audit.jsonl`: 97,904 bytes / 121 records) ≈ 1.6 GB/day raw | estimate from the measured record size |
| retention | keep 90 days of raw, keep every published target-list version forever | policy |

At this volume the audit trail belongs in columnar storage (Parquet on object
storage), not in CSV on disk. The CSV format stays the deliverable format; the
production pipeline would write Parquet and export CSV per request.

### 6.5 Total

| | Daily | Per 30-day period |
|---|---|---|
| online matching CPU | ~0.15 core-hours | ~4.5 core-hours |
| offline scoring CPU | ~9.1 core-hours | ~273 core-hours |
| crawling CPU (50K/day budget) | ~4.2 core-hours | ~126 core-hours |
| **total CPU** | **~13.5 core-hours/day** | **~404 core-hours/period** |
| bandwidth | ~7.5 GB/day | ~225 GB/period |
| **money** | **~$1/day** of on-demand compute and bandwidth at $0.09/vCPU-hr and $0.05/GB | **~$30/period** |

All estimates. The order of magnitude is the point: **the loop is cheap next to
the media it touches.** The expensive thing in this design is not compute - it
is the buyer's review time (~2 hours/week, estimate) and the risk of a wrong
removal, which is why removals are gated on evidence and a human.

### 6.6 What would change these numbers

- A larger embedding model (or an LLM rationale per URL) multiplies the 9.1
  core-hours; an LLM rationale at $0.001/URL would cost ~$1,930/period for
  1.93M URLs - affordable, but not needed, and it would add a network round-trip
  to the batch job.
- Scoring *every* miss URL instead of a sampled extract removes the sampling
  bias and multiplies the scoring cost by the sampling rate.
- Crawling more than 50K pages/day needs more workers and more egress; the
  politeness limit (1 req/s/domain) is what binds, not the budget.

---

## 7. What breaks first, and what to do about it

| Risk | Symptom | Mitigation |
|---|---|---|
| The supplied sample URLs are not resolvable | most crawls fail (36 of 40 here) | failures are recorded, never dropped; the URL-only score is kept and marked `crawl_failed`; uncertain URLs go to review, not to removal |
| The logs are a curated slice, not a random sample | the estimates in §6 are optimistic | re-measure the URL/request ratio on a random extract before trusting the scale numbers |
| Thresholds stay placeholders | the review queue grows | the monthly re-tune from review decisions, and a target for a queue under ~20 items per period |
| Topic drift as additions accumulate | irrelevant pages appear under a broad entry | the 30-day re-audit and the expiry rule; the brief version stamped on each entry |
| A wrong removal | relevant inventory loses its target | human approval for removals, change caps, one-command rollback |

---

## 8. One-line summary

Score and crawl **offline** on a nightly/weekly batch, publish a **reviewed**
target list, and keep the online path to a single in-memory prefix lookup:
**~13.5 core-hours and ~7.5 GB a day** at 100M bid requests (estimate),
**no model in the bid path**, and **a human approves every change**.
