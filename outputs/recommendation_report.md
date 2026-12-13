# Recommendation Report

Generated from assignment data. Every number below was produced by the run.

## Totals

- Total recommendations: **48**
- ADD: **7**
- EXPAND: **0**
- REMOVE: **1**
- REVIEW: **40**

- HIGH confidence: **0**
- MEDIUM confidence: **10**
- LOW confidence: **38**

## Methodology

Each candidate target is scored from the URLs that support it:

- `url_count` - number of unique input URLs behind the row
- `sampled_count` - sum of the supplied `sampled_count` of those URLs (never multiplied)
- `score` - traffic-weighted mean relevance

```
Sw = sum(s_i * w_i) / sum(w_i)
s_i = relevance score of URL i, w_i = supplied sampled_count of URL i
```

If no URL carries a usable `sampled_count`, the plain mean is used and the
row says so in its reason. Traffic is never used as a relevance signal.

`level` is the confidence in the recommendation, not the relevance score:

- HIGH - at least 3 supporting URLs, at least 50 total sampled_count, consistent scores and at least half the URLs backed by fetched content
- MEDIUM - at least 2 supporting URLs with generally consistent evidence
- LOW - few observations, URL-only evidence, conflicting signals or missing content

Each row also states its granularity (`site`, `section` or `page`), which is
the shape of the target entry itself: a whole domain, a domain plus one path
segment, or a deeper path.

## Thresholds and confidence definitions

- Relevant band: score >= 70
- Review band: 40 <= score < 70
- Not relevant: score < 40

Action rules:

- ADD - missed URLs scoring >= 70 grouped at the narrowest slash-boundary section that still has at least 2 supporting URLs; a whole domain needs at least 3 URLs spread over at least 2 sections and no mixed-topic traffic. A section is only promoted when at least 60% of the pages observed under it are relevant, otherwise the individual pages are added
- EXPAND - an existing entry is too narrow: relevant missed traffic sits beside it under a parent path the list does not cover. The row names the existing entry to widen and the reason names the wider path
- REMOVE - an existing target with at least 3 measured URLs, at least 2 of them below 40, at most 40% relevant and excluded-topic evidence on at least 50% of the low-scoring URLs. Crawl failures, insufficient content and opaque URLs are never counted as evidence. The relevant part of the target is added back as a narrow entry in the same run
- REVIEW - fallback for mixed content, too few observations, conflicting signals or unconfirmed crawls; it never changes the target list on its own

## Top recommendations

Ranked by relevance and volume (sampled_count).

| target | action | level | score | urls | sampled_count |
|---|---|---|---|---|---|
| `redfin.com/blog/new-construction-vs-existing-home` | ADD | LOW | 84 | 1 | 88 |
| `homefinancecorner.net/mortgages/down-payment` | ADD | LOW | 82 | 1 | 70 |
| `rocketmortgage.com/learn` | REVIEW | MEDIUM | 78 | 2 | 175 |
| `starterhomejournal.com/new-construction/what-to-check` | ADD | LOW | 78 | 1 | 73 |
| `backyardlivingguide.net/patio/outdoor-living` | ADD | LOW | 74 | 1 | 47 |
| `homesandyards.net/landscaping/front-yard-design` | ADD | LOW | 74 | 1 | 31 |
| `suburbguide.org/relocation/school-districts` | ADD | LOW | 74 | 1 | 27 |
| `bankrate.com/mortgages` | REVIEW | MEDIUM | 71 | 2 | 244 |
| `newbuilddiary.net/floor-plans/three-bedroom-layout` | ADD | LOW | 71 | 1 | 76 |
| `homebuyerbasics.info/closing-costs-explained` | REVIEW | LOW | 69 | 1 | 81 |
| `thehousedesigners.com` | REVIEW | LOW | 62 | 1 | 58 |
| `nerdwallet.com/mortgages` | REVIEW | LOW | 60 | 1 | 122 |
| `homes.com/blog` | REVIEW | LOW | 60 | 1 | 73 |
| `houseplans.com` | REVIEW | LOW | 60 | 1 | 72 |
| `lendingtree.com/home` | REVIEW | LOW | 60 | 1 | 63 |

## Evidence for the top recommendations

### ADD `redfin.com/blog/new-construction-vs-existing-home` (LOW, score 84)

keeps the relevant part of redfin.com/blog in the target list; 1 URL scored in the relevant band or matched a positive topic phrase under it; traffic-weighted relevance 84 (mean 84); total sampled_count 88; matched phrases: new construction; granularity: page.

Supporting URLs:

- `redfin.com/blog/new-construction-vs-existing-home`

### ADD `homefinancecorner.net/mortgages/down-payment` (LOW, score 82)

1 missed URL would be captured by this entry (100% of them scored >= 70; traffic-weighted relevance 82 (mean 82)); total sampled_count 70; evidence is URL-only (page was not a crawl candidate); matched phrases: down payment; granularity: page.

Supporting URLs:

- `homefinancecorner.net/mortgages/down-payment`

### REVIEW `rocketmortgage.com/learn` (MEDIUM, score 78)

2 matched URLs mapped to this target show relevant traffic mixed with borderline traffic; traffic-weighted relevance 78 (mean 76); 50% relevant vs 0% below 40; total sampled_count 175; no successful crawl, so the decision stays with a human; no automatic change recommended; granularity: section.

Supporting URLs:

- `rocketmortgage.com/learn/home-buying-process`
- `rocketmortgage.com/learn/new-construction-loans`

### ADD `starterhomejournal.com/new-construction/what-to-check` (LOW, score 78)

1 missed URL would be captured by this entry (100% of them scored >= 70; traffic-weighted relevance 78 (mean 78)); total sampled_count 73; evidence is URL-only (page was not a crawl candidate); matched phrases: new construction; granularity: page.

Supporting URLs:

- `starterhomejournal.com/new-construction/what-to-check`

### ADD `backyardlivingguide.net/patio/outdoor-living` (LOW, score 74)

1 missed URL would be captured by this entry (100% of them scored >= 70; traffic-weighted relevance 74 (mean 74)); total sampled_count 47; evidence is URL-only (page was not a crawl candidate); matched phrases: outdoor living; granularity: page.

Supporting URLs:

- `backyardlivingguide.net/patio/outdoor-living`

## Full recommendation list

| target | action | level | score | urls | sampled_count |
|---|---|---|---|---|---|
| `redfin.com/blog/new-construction-vs-existing-home` | ADD | LOW | 84 | 1 | 88 |
| `homefinancecorner.net/mortgages/down-payment` | ADD | LOW | 82 | 1 | 70 |
| `rocketmortgage.com/learn` | REVIEW | MEDIUM | 78 | 2 | 175 |
| `starterhomejournal.com/new-construction/what-to-check` | ADD | LOW | 78 | 1 | 73 |
| `backyardlivingguide.net/patio/outdoor-living` | ADD | LOW | 74 | 1 | 47 |
| `homesandyards.net/landscaping/front-yard-design` | ADD | LOW | 74 | 1 | 31 |
| `suburbguide.org/relocation/school-districts` | ADD | LOW | 74 | 1 | 27 |
| `bankrate.com/mortgages` | REVIEW | MEDIUM | 71 | 2 | 244 |
| `newbuilddiary.net/floor-plans/three-bedroom-layout` | ADD | LOW | 71 | 1 | 76 |
| `homebuyerbasics.info/closing-costs-explained` | REVIEW | LOW | 69 | 1 | 81 |
| `thehousedesigners.com` | REVIEW | LOW | 62 | 1 | 58 |
| `nerdwallet.com/mortgages` | REVIEW | LOW | 60 | 1 | 122 |
| `homes.com/blog` | REVIEW | LOW | 60 | 1 | 73 |
| `houseplans.com` | REVIEW | LOW | 60 | 1 | 72 |
| `lendingtree.com/home` | REVIEW | LOW | 60 | 1 | 63 |
| `builderonline.com` | REVIEW | LOW | 60 | 1 | 61 |
| `budgetmortgageblog.org/loan/preapproval-steps` | REVIEW | LOW | 60 | 1 | 58 |
| `move.org` | REVIEW | LOW | 60 | 1 | 48 |
| `thisoldhouse.com` | REVIEW | LOW | 60 | 1 | 43 |
| `relocationnotes.org/neighborhoods/moving-to-suburbs` | REVIEW | LOW | 60 | 1 | 39 |
| `zillow.com/learn` | REVIEW | MEDIUM | 58 | 3 | 257 |
| `floorplanreview.com/house-plans/open-concept` | REVIEW | LOW | 58 | 1 | 42 |
| `housingwire.com` | REVIEW | LOW | 56 | 1 | 67 |
| `smalltownhomeblog.com/buying/first-home-checklist` | REVIEW | LOW | 53 | 1 | 90 |
| `houzz.com/magazine` | REVIEW | MEDIUM | 52 | 2 | 105 |
| `moving.com/tips` | REVIEW | MEDIUM | 52 | 2 | 94 |
| `kitchenrenoideas.com/remodel/budget-kitchen-update` | REVIEW | LOW | 52 | 1 | 55 |
| `fanniemae.com/research-and-insights` | REVIEW | LOW | 51 | 1 | 56 |
| `redfin.com/blog` | REMOVE | MEDIUM | 49 | 3 | 152 |
| `mortgagehelpdesk.org/guides/fixed-vs-adjustable` | REVIEW | LOW | 49 | 1 | 68 |
| `localpropertyinsights.net/market/housing-prices` | REVIEW | LOW | 45 | 1 | 64 |
| `apartmenttherapy.com` | REVIEW | MEDIUM | 44 | 2 | 47 |
| `realtor.com/advice` | REVIEW | MEDIUM | 43 | 3 | 260 |
| `themortgagereports.com` | REVIEW | LOW | 43 | 1 | 77 |
| `realtytimes.com` | REVIEW | LOW | 43 | 1 | 39 |
| `mortgagetipsdaily.com/rates/understanding-apr` | REVIEW | LOW | 41 | 1 | 49 |
| `familyhandyman.com` | REVIEW | MEDIUM | 36 | 2 | 62 |
| `propertyshark.com` | REVIEW | LOW | 36 | 1 | 41 |
| `bobvila.com` | REVIEW | MEDIUM | 35 | 2 | 81 |
| `greatschools.org` | REVIEW | LOW | 34 | 1 | 36 |
| `angi.com/articles` | REVIEW | LOW | 27 | 1 | 42 |
| `nahb.org/blog` | REVIEW | LOW | 23 | 1 | 84 |
| `zillow.com/homes` | REVIEW | LOW | 20 | 1 | 65 |
| `nar.realtor/research-and-statistics` | REVIEW | LOW | 18 | 1 | 105 |
| `newhomesource.com/resourcecenter` | REVIEW | LOW | 13 | 1 | 102 |
| `realtor.com/realestateandhomes-detail` | REVIEW | LOW | 5 | 1 | 78 |
| `redfin.com/city` | REVIEW | LOW | 3 | 1 | 44 |
| `freddiemac.com/research` | REVIEW | LOW | 0 | 1 | 49 |

Full reasons and supporting URLs are in `recommendations.csv` and the audit trail.

## Limitations

- No EXPAND row: no relevant missed URL sat beside an existing entry under a parent path the target list does not cover, so no existing entry was too narrow on this data.
- Evidence coverage: 1 of 121 URLs were scored from fetched content, 81 from the URL alone, 39 kept their URL score because the crawl failed. That is why most rows are LOW or MEDIUM confidence: one URL plus a URL-only signal is thin evidence.
- 1 of 40 crawl attempts produced usable content (2%). Failed and insufficient pages are counted as 'no content evidence', never as proof of irrelevance.
- A crawl failure or insufficient content is not evidence of irrelevance, so those URLs cannot drive a REMOVE on their own.
- A low score caused by missing URL information (opaque URLs) cannot drive a REMOVE.
- The relevance scorer itself is unvalidated until human-reviewed labels exist, so the scores behind these rows inherit that uncertainty.
- Thresholds in `config/campaign.yaml` are placeholders until reviewed labels exist; the rules are stable, the numbers are hypotheses.

## Validation

- recommendations.csv schema and traceability check: **PASS**

Unit tests passing proves the rules behave as specified. It does not make these
recommendations statistically validated; that needs a human-reviewed label set.
