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


def group_metrics(records: List[Dict]) -> Dict:
    """The numbers of one group: the same metrics Task 2 uses for a target."""
    return aggregate_records(records)


def group_context(records: List[Dict], matcher) -> Dict[str, Dict]:
    """
    The site and section numbers behind every URL.

    Returns {url: {"site": metrics, "section": metrics}}, so the audit file can
    show why a site or a section was (not) proposed for each URL.
    """
    sites = group_records(records, lambda url: host_of(url, matcher))
    sections = group_records(records, lambda url: section_of(url, matcher))
    site_metrics = {key: group_metrics(group) for key, group in sites.items()}
    section_metrics = {key: group_metrics(group) for key, group in sections.items()}
    return {
        record["url"]: {
            "site": site_metrics[host_of(record["url"], matcher)],
            "section": section_metrics[section_of(record["url"], matcher)],
        }
        for record in records
    }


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
    if metrics["relevant_count"] < block["min_relevant_urls"]:
        reasons.append(f"only {metrics['relevant_count']} relevant page(s)")
    if metrics["relevant_sampled_count"] < block["min_relevant_sampled_count"]:
        reasons.append(f"only {metrics['relevant_sampled_count']} relevant sampled request(s)")
    share = metrics["relevant_traffic_share"]
    if share is None or share < block["min_relevant_traffic_share"]:
        reasons.append(f"relevant traffic share {pct(share)} is below "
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
    sites = group_records(records, lambda url: host_of(url, matcher))
    sections = group_records(records, lambda url: section_of(url, matcher))

    site_checks = {key: group_is_supported(group_metrics(group), task3_config["site"])
                   for key, group in sites.items()}
    section_checks = {key: group_is_supported(group_metrics(group), task3_config["section"])
                      for key, group in sections.items()}

    candidates: Dict[str, Dict] = {}
    for record in records:
        if record["band"] != "relevant":
            continue

        host = host_of(record["url"], matcher)
        section = section_of(record["url"], matcher)

        if site_checks[host][0]:
            target, level, group = host, "site", sites[host]
        elif section_checks[section][0]:
            target, level, group = section, "section", sections[section]
        else:
            target, level, group = record["url"], "page", [record]

        if target in candidates:
            continue                     # the same entry, already proposed
        is_new, why_not = check_existing(target, record["url"], targets, matcher)
        if not is_new:
            continue                     # already covered: adding it changes nothing

        metrics = group_metrics(group)
        swallows = swallowed_targets(target, targets, matcher)
        candidate = {
            "target": target,
            "level": level,
            "metrics": metrics,
            "supporting_urls": [r["url"] for r in group if r["band"] == "relevant"],
            "urls": [r["url"] for r in group],
            "swallows": swallows,
            "reason": candidate_reason(target, level, metrics, swallows),
        }
        candidates[target] = candidate

    return sorted(candidates.values(), key=rank_key)


def rank_key(candidate: Dict):
    """The ranking: relevance first, then traffic, then the target name."""
    metrics = candidate["metrics"]
    score = metrics["weighted_score"] if metrics["weighted_score"] is not None else -1
    return (-score, -metrics["sampled_count"], candidate["target"])


def candidate_reason(target: str, level: str, metrics: Dict, swallows: List[str]) -> str:
    """One line with the numbers that justify the entry."""
    if level == "page":
        return (f"single relevant page (score {round_half_up(metrics['weighted_score'])}, "
                f"{metrics['sampled_count']} sampled request(s)); one page is not enough to "
                f"promote the site or the section, so add this page")

    reason = (f"{metrics['relevant_count']} of {metrics['url_count']} miss-log page(s) on this "
              f"{level} are relevant ({pct(metrics['relevant_traffic_share'])} of the traffic, "
              f"{metrics['relevant_sampled_count']} sampled request(s) of relevant traffic); "
              f"add it as a {level}")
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
    for record in records:
        band = record["band"]
        uncertain = record["uncertain"]

        if band == "review":
            reason = (f"score {record['score']} is in the review band: the page may be "
                      f"relevant, but the score is not conclusive")
            missing = ("a human decision: read the page and check whether it is about new "
                       "construction, home buying, financing, home design or relocation")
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

        queue.append({
            "url": record["url"],
            "score": record["score"],
            "sampled_count": record["sampled_count"],
            "band": band,
            "host": host_of(record["url"], matcher),
            "section": section_of(record["url"], matcher),
            "crawl_status": record["crawl_status"] or "",
            "is_opaque": record["is_opaque"],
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
