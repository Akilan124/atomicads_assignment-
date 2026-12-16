"""
Task 3 - Mine the misses. The pure rules.

Task 1 already scored every miss-log URL. Task 3 asks a different question:
which of those misses are relevant, and at which level should they be added to
the target list?

    host_of(url, matcher)      -> the site a URL belongs to
    section_of(url, matcher)   -> the site plus the first path segment
    group_records(records, key)-> the miss URLs grouped by site or section
    group_metrics(records)     -> the numbers of one group
    group_is_supported(...)    -> may this group be added as a site/section?
    check_existing(...)        -> is this candidate really new?
    build_candidates(...)      -> the entries to add, with their evidence
    review_candidates(...)     -> the URLs a human has to look at

No file access, no scoring, no crawling: plain values in, plain values out, so
every number can be checked by hand.

The metrics come from Task 2's aggregation (`aggregate_records`), because a
miss-log URL is the same kind of record as a match-log URL. The score bands
come from Task 1's `scoring:` block, so there is one place to change a band.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from task2_rules import aggregate_records, band_of, round_half_up

# The three states a miss-log URL can end up in.
STATUS_ADD = "ADD"          # it is the evidence for an entry we propose to add
STATUS_REVIEW = "REVIEW"    # a human has to look at it
STATUS_REJECT = "REJECT"    # not relevant enough, and we have usable evidence


# --------------------------------------------------------------------------------------
# Where a URL sits
# --------------------------------------------------------------------------------------
def host_of(url: str, matcher) -> str:
    """The site a URL belongs to: the normalized host, without a scheme or www."""
    return matcher.normalize(url).split("/", 1)[0]


def section_of(url: str, matcher) -> str:
    """
    The section a URL sits in: the host plus the FIRST path segment.

    "example.com/buy/plan" -> "example.com/buy"
    "example.com"          -> "example.com" (a site has no section below it)
    """
    normalized = matcher.normalize(url)
    host, separator, path = normalized.partition("/")
    if not separator or not path:
        return host
    return f"{host}/{path.split('/')[0]}"


# --------------------------------------------------------------------------------------
# Groups
# --------------------------------------------------------------------------------------
def group_records(records: List[Dict], key_of) -> Dict[str, List[Dict]]:
    """Group the records by a key. The order inside a group is the input order."""
    groups: Dict[str, List[Dict]] = {}
    for record in records:
        groups.setdefault(key_of(record["url"]), []).append(record)
    return groups


def normalized_record_groups(records: List[Dict], matcher) -> Dict[str, List[Dict]]:
    """Group raw miss rows by their normalized URL."""
    return group_records(records, lambda url: matcher.normalize(url))


def merge_normalized_records(records: List[Dict], matcher) -> List[Dict]:
    """Merge raw spellings of one normalized URL into one decision record.

    Any uncertain or conflicting alias makes the whole logical page uncertain.
    Different score bands also count as conflicting evidence. This prevents one
    spelling from receiving ADD while another spelling of the same page is
    still in REVIEW. Alias traffic is summed once, and the logical score is
    the traffic-weighted mean of all alias scores. Aliases remain listed for
    exact-once audit coverage.

    The normalized URL, sorted aliases, traffic, and score do not depend on
    input order.
    """
    merged: List[Dict] = []
    groups = normalized_record_groups(records, matcher)
    for normalized in sorted(groups):
        aliases = sorted(groups[normalized], key=lambda record: record["url"])
        first = aliases[0]
        logical = dict(first)
        bands = {record.get("band") for record in aliases}
        uncertain = any(bool(record.get("uncertain")) for record in aliases)
        conflicting = any(bool(record.get("review_required")) for record in aliases)
        if len(bands) > 1:
            conflicting = True

        traffic = sum(int(record.get("sampled_count", 0)) for record in aliases)
        weighted_numerator = sum(
            int(record.get("score", 0)) * int(record.get("sampled_count", 0))
            for record in aliases
        )
        if traffic:
            score = weighted_numerator / traffic
        else:
            # Traffic cannot weigh a zero-traffic alias. Use its plain mean so
            # the result remains deterministic instead of favoring input order.
            score = sum(int(record.get("score", 0)) for record in aliases) / len(aliases)

        uncertain_aliases = [record for record in aliases if record.get("uncertain")]
        logical.update({
            "url": normalized,
            "normalized_url": normalized,
            "aliases": [record["url"] for record in aliases],
            "alias_records": aliases,
            "score": score,
            "sampled_count": traffic,
            "uncertain": uncertain,
            "review_required": conflicting,
            "band": (first.get("band") if len(bands) == 1 else "review"),
            "crawl_status": (uncertain_aliases[0].get("crawl_status")
                             if uncertain_aliases else first.get("crawl_status")),
            "scored_from": ("crawl" if any(
                record.get("scored_from") == "crawl" for record in aliases)
                else first.get("scored_from", "url")),
            "is_opaque": any(bool(record.get("is_opaque")) for record in aliases),
        })
        merged.append(logical)
    return merged


def group_metrics(records: List[Dict], matcher=None) -> Dict:
    """The numbers of one group, including certainty-aware relevance evidence.

    Supporting-page counts are distinct normalized URLs when a matcher is
    supplied. Two spellings of one page must not satisfy the two-page floor
    for a site or section.
    """
    metrics = aggregate_records(records)
    certain_records = [
        record for record in records
        if record["band"] == "relevant" and not record["uncertain"]
        and not record.get("review_required", False)
    ]
    certain_by_page = {}
    for record in certain_records:
        key = (matcher.normalize(record["url"]) if matcher is not None
               else record["url"])
        certain_by_page.setdefault(key, record)
    certain_relevant = list(certain_by_page.values())
    certain_relevant_keys = set(certain_by_page)
    metrics["certain_relevant_count"] = len(certain_records)
    metrics["certain_relevant_distinct_count"] = len(certain_relevant_keys)
    metrics["certain_relevant_sampled_count"] = sum(
        record["sampled_count"] for record in certain_relevant)
    metrics["certain_relevant_traffic_share"] = (
        metrics["certain_relevant_sampled_count"] / metrics["sampled_count"]
        if metrics["sampled_count"] else None)
    metrics["uncertain_relevant_count"] = sum(
        1 for record in records
        if record["band"] == "relevant" and (record["uncertain"]
                                             or record.get("review_required", False)))
    return metrics


def group_context(records: List[Dict], matcher) -> Dict[str, Dict]:
    """
    The site and section numbers behind every URL.

    Returns {url: {"site": metrics, "section": metrics}}, so the audit file can
    show why a site or a section was (not) proposed for each URL. Normalized
    aliases share one logical page and therefore one set of group metrics.
    """
    logical_records = merge_normalized_records(records, matcher)
    sites = group_records(logical_records, lambda url: host_of(url, matcher))
    sections = group_records(logical_records, lambda url: section_of(url, matcher))
    site_metrics = {key: group_metrics(group, matcher) for key, group in sites.items()}
    section_metrics = {key: group_metrics(group, matcher) for key, group in sections.items()}
    context = {}
    for record in logical_records:
        metrics = {
            "site": site_metrics[host_of(record["url"], matcher)],
            "section": section_metrics[section_of(record["url"], matcher)],
        }
        for alias in record["aliases"]:
            context[alias] = metrics
    return context


def group_is_supported(metrics: Dict, block: Dict) -> Tuple[bool, str]:
    """
    May this group be added as a whole site or section?

    All four conditions must hold:
        relevant page count   >= min_relevant_urls
        relevant traffic      >= min_relevant_sampled_count
        relevant traffic share >= min_relevant_traffic_share
        uncertain traffic share <= max_uncertain_traffic_share

    Returns (supported, reason). The reason names every condition that failed,
    so a buyer can see why a site was not proposed.
    """
    reasons = []
    certain_count = metrics.get("certain_relevant_distinct_count",
                                metrics.get("certain_relevant_count",
                                            metrics["relevant_count"]))
    certain_traffic = metrics.get("certain_relevant_sampled_count",
                                   metrics["relevant_sampled_count"])
    certain_share = metrics.get("certain_relevant_traffic_share",
                                metrics["relevant_traffic_share"])
    # A site or section always needs at least two distinct certain pages.
    min_relevant_urls = max(2, block["min_relevant_urls"])
    if certain_count < min_relevant_urls:
        reasons.append(f"only {certain_count} distinct certain relevant page(s)")
    if certain_traffic < block["min_relevant_sampled_count"]:
        reasons.append(f"only {certain_traffic} certain relevant sampled request(s)")
    share = certain_share
    if share is None or share < block["min_relevant_traffic_share"]:
        reasons.append(f"certain relevant traffic share {pct(share)} is below "
                       f"{pct(block['min_relevant_traffic_share'])}")
    uncertain = metrics["uncertain_traffic_share"]
    if uncertain is not None and uncertain > block["max_uncertain_traffic_share"]:
        reasons.append(f"uncertain traffic share {pct(uncertain)} is above "
                       f"{pct(block['max_uncertain_traffic_share'])}")
    return (not reasons), "; ".join(reasons)


# --------------------------------------------------------------------------------------
# Existing targets
# --------------------------------------------------------------------------------------
def check_existing(candidate_target: str, candidate_url: str,
                   targets: List[str], matcher) -> Tuple[bool, str]:
    """
    Is this candidate really new?

    Two cases stop a candidate:
      1. an existing target already matches the URL - adding it changes nothing
      2. the candidate is already on the target list

    A candidate that is BROADER than an existing entry (a site that would
    swallow a section) is not stopped, but the buyer is told about it.
    """
    normalized = matcher.normalize(candidate_target)
    for target in targets:
        if matcher.normalize(target) == normalized:
            return False, "the target is already on the target list"
    if matcher.all_matching_targets(candidate_url):
        return False, "an existing target already matches this URL"
    return True, ""


def swallowed_targets(candidate_target: str, targets: List[str], matcher) -> List[str]:
    """The existing entries that sit under this candidate (a site would cover them)."""
    normalized = matcher.normalize(candidate_target)
    return [target for target in targets
            if matcher.normalize(target).startswith(normalized + "/")]


# --------------------------------------------------------------------------------------
# The candidates
# --------------------------------------------------------------------------------------
def build_candidates(records: List[Dict], targets: List[str], matcher,
                     task3_config: Dict) -> List[Dict]:
    """
    The entries to add, with the evidence behind them.

    For every relevant miss URL:
      1. if the SITE qualifies, recommend the site
      2. else if the SECTION qualifies, recommend the section
      3. else recommend the page itself

    The broadest level with enough evidence wins, so a domain is never
    recommended because of a single page: a site needs several relevant pages.

    Each candidate holds:
        target             the entry to add
        level              site / section / page
        metrics            the numbers of every miss-log URL the entry would match
        supporting_urls    the relevant URLs behind the decision
        urls               every miss-log URL the entry would match
        reason             one line a buyer can read
    """
    logical_records = merge_normalized_records(records, matcher)
    sites = group_records(logical_records, lambda url: host_of(url, matcher))
    sections = group_records(logical_records, lambda url: section_of(url, matcher))

    site_checks = {key: group_is_supported(group_metrics(group, matcher),
                                           task3_config["site"])
                   for key, group in sites.items()}
    section_checks = {key: group_is_supported(group_metrics(group, matcher),
                                              task3_config["section"])
                      for key, group in sections.items()}

    candidates: Dict[str, Dict] = {}
    for record in logical_records:
        # Task 1's final score is enough. No separate lexicon requirement is
        # applied. Uncertain or conflicting evidence cannot support an ADD.
        if (record["band"] != "relevant" or record["uncertain"]
                or record.get("review_required", False)):
            continue

        host = host_of(record["url"], matcher)
        section = section_of(record["url"], matcher)

        if site_checks[host][0]:
            target, level, group = host, "site", sites[host]
        elif section_checks[section][0]:
            target, level, group = section, "section", sections[section]
        else:
            target, level, group = record["url"], "page", [record]

        candidate_key = matcher.normalize(target)
        if candidate_key in candidates:
            continue                     # the same normalized entry, already proposed
        is_new, why_not = check_existing(target, record["url"], targets, matcher)
        if not is_new:
            continue                     # already covered: adding it changes nothing

        metrics = group_metrics(group, matcher)
        swallows = swallowed_targets(target, targets, matcher)
        supporting = []
        supporting_variants = []
        for support_record in group:
            if (support_record["band"] != "relevant" or support_record["uncertain"]
                    or support_record.get("review_required", False)):
                continue
            supporting.append(support_record)
            supporting_variants.extend(support_record["aliases"])
        all_urls = []
        for group_record in group:
            all_urls.extend(group_record["aliases"])
        candidate = {
            "target": target,
            "level": level,
            "metrics": metrics,
            "score": (record["score"] if level == "page"
                      else metrics["weighted_score"]),
            "supporting_urls": [r["url"] for r in supporting],
            "supporting_variants": supporting_variants,
            "urls": all_urls,
            "swallows": swallows,
            "reason": candidate_reason(
                target, level, metrics, swallows,
                score_override=record["score"] if level == "page" else None),
        }
        candidates[candidate_key] = candidate

    return sorted(candidates.values(), key=rank_key)


def rank_key(candidate: Dict):
    """The ranking: relevance first, then traffic, then the target name."""
    metrics = candidate["metrics"]
    score = candidate.get("score")
    if score is None:
        score = metrics["weighted_score"] if metrics["weighted_score"] is not None else -1
    return (-score, -metrics["sampled_count"], candidate["target"])


def candidate_reason(target: str, level: str, metrics: Dict, swallows: List[str],
                     score_override: Optional[float] = None) -> str:
    """One line with the numbers that justify the entry."""
    if level == "page":
        score = score_override if score_override is not None else metrics["weighted_score"]
        return (f"single relevant page (score {round_half_up(score)}, "
                f"{metrics['sampled_count']} sampled request(s)); one page is not enough to "
                f"promote the site or the section, so add this page")

    certain_count = metrics.get("certain_relevant_distinct_count",
                                metrics.get("certain_relevant_count",
                                            metrics["relevant_count"]))
    certain_traffic = metrics.get("certain_relevant_sampled_count",
                                   metrics["relevant_sampled_count"])
    certain_share = metrics.get("certain_relevant_traffic_share",
                                metrics["relevant_traffic_share"])
    reason = (f"{certain_count} distinct certain relevant page(s) of "
              f"{metrics['url_count']} miss-log page(s) on this {level} "
              f"({pct(certain_share)} of the traffic, {certain_traffic} sampled "
              f"request(s) of relevant traffic); add it as a {level}")
    if swallows:
        reason += (f"; it would also cover the existing entry(s) {', '.join(swallows)}, which "
                   f"a buyer may want to review first")
    return reason


# --------------------------------------------------------------------------------------
# The review queue
# --------------------------------------------------------------------------------------
def review_candidates(records: List[Dict], matcher, task3_config: Dict) -> List[Dict]:
    """
    The URLs a human has to look at.

    Two kinds:
      1. the review band (40-69): the page may be relevant, the evidence is thin
      2. anything below the band that we could not measure: a crawl failed or the
         URL says nothing about the page. Those are never proof of irrelevance.

    Everything else is rejected: it was scored, it is not relevant, and the
    evidence is good enough to say so.
    """
    queue: List[Dict] = []
    for record in merge_normalized_records(records, matcher):
        band = record["band"]
        uncertain = record["uncertain"]

        if record.get("review_required", False):
            reason = ("conflicting lexical and semantic evidence: the score is not "
                      "conclusive enough to add this URL")
            missing = ("a human decision after reading the page and checking both the "
                       "topic and any excluded-topic signals")
            check = "read the page and resolve the conflicting evidence before adding"
        elif band == "review":
            reason = (f"score {record['score']} is in the review band: the page may be "
                      f"relevant, but the score is not conclusive")
            missing = ("a human decision: read the page and check whether it matches "
                       "the campaign brief")
            check = ("read the page; if it is on-topic, later runs will see enough pages to "
                     "propose a section")
        elif uncertain:
            reason = (f"no usable evidence: {record['crawl_status'] or 'not measurable'}; the "
                      f"URL-only score {record['score']} cannot prove the page is irrelevant")
            missing = ("a successful crawl of the page" +
                       (" (the URL itself says nothing about the page)" if record["is_opaque"]
                        else ""))
            check = "crawl the page, or look at the other pages of this domain, before adding"
        else:
            continue

        for alias in record["alias_records"]:
            queue.append({
                "url": alias["url"],
                "score": alias["score"],
                "sampled_count": alias["sampled_count"],
                "band": alias["band"],
                "host": host_of(alias["url"], matcher),
                "section": section_of(alias["url"], matcher),
                "crawl_status": alias["crawl_status"] or "",
                "is_opaque": alias["is_opaque"],
                "review_required": record.get("review_required", False),
                "reason_for_review": reason,
                "missing_evidence": missing,
                "what_to_check": check,
            })
    return queue


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------
def pct(value: Optional[float]) -> str:
    """A share as a readable percentage. None -> 'N/A', never '0%'."""
    return "N/A" if value is None else f"{value * 100:.0f}%"


def band_for(score: int, task3_config: Dict) -> str:
    """The band of a score, using the shared Task 1/Task 2 band function."""
    return band_of(score, task3_config)
