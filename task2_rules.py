"""
Task 2 - Match Audit. Part 1 of the rules: the per-URL labels, the aggregation
metrics and the decision engine.

These are the small pure functions that turn one scored URL into the facts the
decision engine needs:

    band_of(score, task2_config)           -> "relevant" | "review" | "irrelevant"
    uncertain_from_status(crawl_status)    -> True | False
    aggregate_target(target, records)      -> metrics for the URLs Task 1 gave it
    aggregate_covered(target, records, matcher)
                                           -> metrics for every URL the target matches
    infer_level(target, records, matcher)  -> "site" | "section" | "page"
    discover_children(...)                 -> the child sections under a target
    classify_target(...)                   -> KEEP / NARROW / REMOVE / REVIEW
    analyze_target(...)                    -> all of the above for one target

and the helpers they share:

    round_half_up(value)                   -> 37.5 becomes 38
    aggregate_records(records)             -> the metric math for any population

All of them take plain values and return plain values, so every result can be
checked by hand. No file access, no scoring, no crawling, no model.

The other two Task 2 files:
    task2_match_audit.py  - loading, validation and the per-URL records
    task2_outputs.py      - writing and checking the four output files

Phase B added the per-URL labels. Phase C added the aggregation. Phase D added
the decision engine. The rules all stay in this one file on purpose.
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional

# Task 1 writes exactly these crawl statuses (see crawler.py and main.py).
VALID_CRAWL_STATUSES = (
    "success",              # the page was fetched and gave usable text
    "not_candidate",        # the URL score was confident enough that no crawl was needed
    "skipped_budget",       # a crawl candidate that the crawl budget did not cover
    "fetch_failed",         # the crawl was tried and failed
    "insufficient_content", # the page was fetched but had too little text to score
)

# Task 1 writes exactly these values in the `scored_from` column.
VALID_SCORED_FROM = ("url", "crawl", "crawl_failed")

# A crawl status that means "we could not read this page".
# Such a URL keeps its URL-only score, which is NOT proof of irrelevance.
UNCERTAIN_CRAWL_STATUSES = ("skipped_budget", "fetch_failed", "insufficient_content")


def band_of(score: int, task2_config: Dict) -> str:
    """
    Which band does this score fall in?

    relevant   score >= task2.relevant_score_min
    review     score >= task2.review_score_min (but below relevant)
    irrelevant below that

    The two cut-offs come from the config, never from this file.
    """
    if score >= task2_config["relevant_score_min"]:
        return "relevant"
    if score >= task2_config["review_score_min"]:
        return "review"
    return "irrelevant"


def uncertain_from_status(crawl_status: str) -> bool:
    """
    True when we could not read the page, so the URL-only score cannot prove anything.

    success       -> no  (scored from page content)
    not_candidate -> no  (Task 1 did not need to crawl: the URL score was confident)
    skipped_budget-> yes (a crawl candidate that was never crawled)
    fetch_failed  -> yes (crawl tried, failed)
    insufficient_content -> yes (page fetched, too little text)

    Raises ValueError for a status Task 1 never writes. The loader turns that
    into a validation error before this function is ever called.
    """
    if crawl_status not in VALID_CRAWL_STATUSES:
        raise ValueError(f"unknown crawl_status: {crawl_status!r}")
    return crawl_status in UNCERTAIN_CRAWL_STATUSES


# --------------------------------------------------------------------------------------
# Aggregation (section 5 of the plan)
# --------------------------------------------------------------------------------------
class Task2Index:
    """Lookup indexes that replace repeated per-target URL prefix scans.

    Indexes:
        records_by_matched_target  exact Task 1 attribution
        records_by_normalized_url  URL lookup and diversity counts
        records_by_path_prefix    every slash-boundary prefix of a URL

    The class is an implementation detail: public rule functions still accept a
    plain matcher and remain compatible with existing callers.
    """

    def __init__(self, records: List[Dict], targets: List[str], matcher):
        self.records_by_matched_target: Dict[str, List[Dict]] = {}
        self.records_by_normalized_url: Dict[str, List[Dict]] = {}
        self.records_by_path_prefix: Dict[str, List[Dict]] = {}
        self.normalized_url_by_record_id: Dict[int, str] = {}
        self.normalized_targets = {
            matcher.normalize(target): target for target in targets
        }

        for record in records:
            self.records_by_matched_target.setdefault(
                record["matched_target"], []).append(record)

            normalized_url = matcher.normalize(record["url"])
            self.normalized_url_by_record_id[id(record)] = normalized_url
            self.records_by_normalized_url.setdefault(
                normalized_url, []).append(record)

            parts = normalized_url.split("/")
            for index in range(1, len(parts) + 1):
                prefix = "/".join(parts[:index])
                self.records_by_path_prefix.setdefault(prefix, []).append(record)

    def records_for_target(self, target: str) -> List[Dict]:
        """Records whose exact ``matched_target`` is this target."""
        return self.records_by_matched_target.get(target, [])

    def records_under(self, path: str, matcher) -> List[Dict]:
        """Records whose URL equals this path or lies below it."""
        return self.records_by_path_prefix.get(matcher.normalize(path), [])

    def distinct_url_count(self, records: List[Dict]) -> int:
        """How many distinct normalized URLs are in this population."""
        return len({
            self.normalized_url_by_record_id.get(id(record), record["url"])
            for record in records
        })


def round_half_up(value: float) -> int:
    """
    Round to the nearest integer, with halves going up: 37.5 -> 38.

    The plan says every integer we write uses floor(x + 0.5). That is
    predictable, and it does not depend on how a language rounds by default.

    Only use this when a number is written out. Inside the engine every value
    keeps its full precision.
    """
    return math.floor(value + 0.5)


def _share(part: int, whole: int) -> Optional[float]:
    """
    The share of `part` in `whole`, or None when there is nothing to share.

    None and 0 mean different things: None means "we have no data for this
    denominator", 0 means "we looked and there is nothing there".
    """
    return part / whole if whole else None


def aggregate_records(records: List[Dict],
                      index: Optional[Task2Index] = None) -> Dict:
    """
    Compute the section 5 metrics for one population of URL records.

    A population is either:
      * the URLs Task 1 attributed to one target, or
      * all the URLs the target matches (the covered set).

    The denominators are always the whole population: review-band URLs and
    uncertain URLs count as well, so a share never flatters a target.

    Traffic shares use sampled counts. URL shares use URL counts. The weighted
    score is sum(score * sampled_count) / sum(sampled_count).

    Every share is None when its denominator is 0.
    """
    url_count = len(records)
    sampled_count = sum(record["sampled_count"] for record in records)

    band_urls = {"relevant": 0, "review": 0, "irrelevant": 0}
    band_traffic = {"relevant": 0, "review": 0, "irrelevant": 0}
    uncertain_urls = 0
    uncertain_traffic = 0
    conflict_urls = 0
    conflict_traffic = 0
    weighted_numerator = 0

    for record in records:
        band = record["band"]
        traffic = record["sampled_count"]
        band_urls[band] += 1
        band_traffic[band] += traffic
        weighted_numerator += record["score"] * traffic
        if record["uncertain"]:
            uncertain_urls += 1
            uncertain_traffic += traffic
        if record.get("review_required", False):
            conflict_urls += 1
            conflict_traffic += traffic

    return {
        "url_count": url_count,
        "distinct_url_count": (index.distinct_url_count(records)
                               if index is not None else len({
                                   record["url"] for record in records
                               })),
        "sampled_count": sampled_count,
        # None when there is no traffic to weigh - never 0.
        "weighted_score": (weighted_numerator / sampled_count) if sampled_count else None,
        "relevant_count": band_urls["relevant"],
        "review_count": band_urls["review"],
        "irrelevant_count": band_urls["irrelevant"],
        "uncertain_url_count": uncertain_urls,
        "conflict_url_count": conflict_urls,
        "relevant_url_share": _share(band_urls["relevant"], url_count),
        "review_url_share": _share(band_urls["review"], url_count),
        "irrelevant_url_share": _share(band_urls["irrelevant"], url_count),
        "uncertain_url_share": _share(uncertain_urls, url_count),
        "conflict_url_share": _share(conflict_urls, url_count),
        "relevant_sampled_count": band_traffic["relevant"],
        "review_sampled_count": band_traffic["review"],
        "irrelevant_sampled_count": band_traffic["irrelevant"],
        "uncertain_sampled_count": uncertain_traffic,
        "conflict_sampled_count": conflict_traffic,
        "relevant_traffic_share": _share(band_traffic["relevant"], sampled_count),
        "review_traffic_share": _share(band_traffic["review"], sampled_count),
        "irrelevant_traffic_share": _share(band_traffic["irrelevant"], sampled_count),
        "uncertain_traffic_share": _share(uncertain_traffic, sampled_count),
        "conflict_traffic_share": _share(conflict_traffic, sampled_count),
    }


def aggregate_target(target: str, records: List[Dict],
                     index: Optional[Task2Index] = None) -> Dict:
    """
    Metrics for the URLs Task 1 attributed to this target.

    Attribution is exact: a URL belongs to this target only when its
    `matched_target` column says so. A URL that a more specific entry owns is
    never moved up to its parent.

    These are the numbers the decision rules use.
    """
    owned = (index.records_for_target(target) if index is not None else
             [record for record in records if record["matched_target"] == target])
    metrics = aggregate_records(owned, index)
    metrics["target"] = target
    return metrics


def aggregate_covered(target: str, records: List[Dict], matcher,
                       index: Optional[Task2Index] = None) -> Dict:
    """
    Metrics for every URL the target matches today.

    "Covered" means the target is one of the prefix matches of the URL, so the
    numbers include URLs that a more specific entry owns today. If the target
    were removed, those URLs would keep matching through that other entry.

    The two extra fields:
        urls_owned_elsewhere                how many covered URLs a more
                                           specific entry owns
        urls_owned_elsewhere_sampled_count  their traffic

    These are the numbers a removal row reports, so its score, url_count and
    sampled_count all describe the same population.

    A Task2Index avoids repeating prefix work for every target. The fallback
    preserves the original behaviour for standalone callers.
    """
    if index is not None:
        covered = index.records_under(target, matcher)
    else:
        covered = [record for record in records
                   if target in matcher.all_matching_targets(record["url"])]

    owned_elsewhere = [record for record in covered
                       if record["matched_target"] != target]
    metrics = aggregate_records(covered, index)
    metrics["target"] = target
    metrics["urls_owned_elsewhere"] = len(owned_elsewhere)
    metrics["urls_owned_elsewhere_sampled_count"] = sum(
        record["sampled_count"] for record in owned_elsewhere)
    return metrics


# --------------------------------------------------------------------------------------
# Target level and child sections (section 6 and 7 of the plan)
# --------------------------------------------------------------------------------------
def infer_level(target: str, records: List[Dict], matcher) -> str:
    """
    Which kind of entry is this target: site, section or page?

    site     no "/" in the target
    section  an observed match-log URL lies strictly below it
    page     otherwise

    This is a documented heuristic, not ground truth: an entry that has no URL
    below it in the log looks like a page even when it is really a section.
    """
    normalized_target = matcher.normalize(target)
    if "/" not in normalized_target:
        return "site"
    for record in records:
        if matcher.normalize(record["url"]).startswith(normalized_target + "/"):
            return "section"
    return "page"


def _records_under(path: str, records: List[Dict], matcher,
                   index: Optional[Task2Index] = None) -> List[Dict]:
    """Every observed URL under this path (the path itself counts too)."""
    if index is not None:
        return index.records_under(path, matcher)
    normalized = matcher.normalize(path)
    under = []
    for record in records:
        url = matcher.normalize(record["url"])
        if url == normalized or url.startswith(normalized + "/"):
            under.append(record)
    return under


def _at_least(value: Optional[float], threshold: float) -> bool:
    """True when the value is known and reaches the threshold. None never passes."""
    return value is not None and value >= threshold


def _at_most(value: Optional[float], threshold: float) -> bool:
    """True when the value is known and stays under the threshold. None never passes."""
    return value is not None and value <= threshold


def _pct(value: Optional[float]) -> str:
    """A share as a readable percentage. None -> 'N/A', never '0%'."""
    return "N/A" if value is None else f"{value * 100:.0f}%"


def discover_children(target: str, records: List[Dict], targets: List[str],
                      task2_config: Dict, matcher,
                      index: Optional[Task2Index] = None) -> List[Dict]:
    """
    Find the child sections of a target and work out which ones are supported.

    A child is the FIRST path segment below the target:

        target "example.com/blog" + URL "example.com/blog/buying-guide"
        -> child "example.com/blog/buying-guide"

    Only one level is used, so siblings are separate paths and two children can
    never overlap. A URL that is the target itself, or that has no segment
    below it, belongs to no child. A child that is already a target-list entry
    is skipped - that entry already covers those URLs.

    A child's metrics cover EVERY observed URL under it, so irrelevant and
    review URLs stay in the denominator.

    A child is "supported" when it has enough URLs, enough traffic, mostly
    relevant traffic and little uncertainty. Every threshold comes from the
    `child_section` block of the config.

    Each returned child holds:
        target             the child path
        metrics            the section 5 metrics over every URL under it
        supported          True or False
        unsupported_reason why it failed (empty when it is supported)
    """
    normalized_target = matcher.normalize(target)
    existing = {matcher.normalize(entry) for entry in targets}

    # 1. the first path segment below the target, from the URLs Task 1 gave it
    child_urls: Dict[str, List[Dict]] = {}
    for record in records:
        if record["matched_target"] != target:
            continue
        normalized_url = matcher.normalize(record["url"])
        if not normalized_url.startswith(normalized_target + "/"):
            continue                      # the URL is the target itself, or not below it
        segment = normalized_url[len(normalized_target) + 1:].split("/")[0]
        if not segment:
            continue
        child_urls.setdefault(f"{target}/{segment}", []).append(record)

    children: List[Dict] = []
    for child in sorted(child_urls):
        if matcher.normalize(child) in existing:
            continue                      # already a target-list entry
        child_records = _records_under(child, records, matcher, index)
        metrics = aggregate_records(child_records, index)
        metrics["distinct_url_count"] = len({
            matcher.normalize(record["url"]) for record in child_records})
        supported, reason = _child_is_supported(metrics, task2_config)
        children.append({
            "target": child,
            "metrics": metrics,
            "supported": supported,
            "unsupported_reason": reason,
        })
    return children


def _child_is_supported(metrics: Dict, task2_config: Dict):
    """Does this child meet every child_section threshold? Returns (supported, reason)."""
    child = task2_config["child_section"]
    # One observed page never promotes a section. Keep this floor in the rule
    # itself so a looser config cannot turn one URL into a narrowing candidate.
    min_child_urls = max(2, child["min_urls"])
    reasons = []
    if not _at_least(metrics["url_count"], min_child_urls):
        reasons.append(f"only {metrics['url_count']} URL(s)")
    if not _at_least(metrics.get("distinct_url_count", metrics["url_count"]),
                      min_child_urls):
        reasons.append(f"only {metrics.get('distinct_url_count', metrics['url_count'])} "
                       f"distinct URL(s)")
    if not _at_least(metrics["sampled_count"], child["min_sampled_count"]):
        reasons.append(f"only {metrics['sampled_count']} sampled request(s)")
    if not _at_least(metrics["relevant_traffic_share"], child["min_relevant_traffic_share"]):
        reasons.append(f"relevant traffic share {_pct(metrics['relevant_traffic_share'])} "
                       f"is below {_pct(child['min_relevant_traffic_share'])}")
    if not _at_most(metrics["uncertain_traffic_share"], child["max_uncertain_traffic_share"]):
        reasons.append(f"uncertain traffic share {_pct(metrics['uncertain_traffic_share'])} "
                       f"is above {_pct(child['max_uncertain_traffic_share'])}")
    if metrics.get("conflict_url_count", 0):
        reasons.append(f"{metrics['conflict_url_count']} URL(s) carry conflicting evidence")
    return (not reasons), "; ".join(reasons)


def collect_candidate_pages(target: str, records: List[Dict], children: List[Dict],
                            matcher) -> List[Dict]:
    """
    The relevant pages under a target that no supported child keeps.

    One relevant page never becomes a section recommendation, so these pages are
    only listed for a human to look at (plan section 7, point 5).

    Returns [{"url", "sampled_count", "score"}], biggest traffic first.
    """
    normalized_target = matcher.normalize(target)
    supported = [matcher.normalize(child["target"]) for child in children if child["supported"]]

    pages = []
    for record in records:
        if record["matched_target"] != target:
            continue
        if record["band"] != "relevant":
            continue
        normalized_url = matcher.normalize(record["url"])
        if not normalized_url.startswith(normalized_target + "/"):
            continue
        if any(normalized_url.startswith(child + "/") for child in supported):
            continue
        pages.append({"url": record["url"], "sampled_count": record["sampled_count"],
                      "score": record["score"]})
    pages.sort(key=lambda page: (-page["sampled_count"], page["url"]))
    return pages


def _retention(target: str, metrics: Dict, records: List[Dict], supported_children: List[Dict],
               matcher) -> Dict:
    """
    Measure what a narrowing keeps and drops.

    Two retention views are required:

    * relevant retention: relevant traffic under supported children divided by
      all relevant traffic under the parent;
    * non-irrelevant retention: every traffic class that is not known irrelevant
      (relevant, review-band, and uncertain traffic) divided by the same parent
      population.

    The second view stops a narrowing from silently discarding unresolved or
    potentially useful pages outside the children. Unresolved traffic outside
    the children is also reported separately and must stay below the configured
    uncertainty limit.

    Only measured irrelevant traffic can be called "dropped". An uncertain URL
    is never treated as proven irrelevant.
    """
    normalized_children = [matcher.normalize(child["target"]) for child in supported_children]

    relevant_kept = 0
    known_irrelevant_kept = 0
    non_irrelevant_parent = 0
    non_irrelevant_kept = 0
    unresolved_outside = 0
    parent_known_irrelevant = 0
    parent_traffic = 0

    for record in records:
        if record["matched_target"] != target:
            continue
        traffic = record["sampled_count"]
        parent_traffic += traffic
        normalized_url = matcher.normalize(record["url"])
        under = any(normalized_url == child or normalized_url.startswith(child + "/")
                    for child in normalized_children)
        uncertain = bool(record.get("uncertain", False))
        conflict = bool(record.get("review_required", False))
        known_irrelevant = (record["band"] == "irrelevant"
                            and not uncertain and not conflict)

        if known_irrelevant:
            parent_known_irrelevant += traffic
            if under:
                known_irrelevant_kept += traffic
            continue

        non_irrelevant_parent += traffic
        if under:
            non_irrelevant_kept += traffic
        elif uncertain or conflict or record["band"] == "review":
            unresolved_outside += traffic

        if record["band"] == "relevant" and under:
            relevant_kept += traffic

    parent_relevant = metrics["relevant_sampled_count"]
    retained = relevant_kept / parent_relevant if parent_relevant else None
    retained_non_irrelevant = (non_irrelevant_kept / non_irrelevant_parent
                               if non_irrelevant_parent else None)
    dropped = parent_known_irrelevant - known_irrelevant_kept
    return {
        "retained": retained,
        "kept_relevant_traffic_share": retained,
        "retained_non_irrelevant_traffic_share": retained_non_irrelevant,
        "unresolved_outside_children_traffic_share": (
            unresolved_outside / parent_traffic if parent_traffic else None),
        "dropped_irrelevant_traffic_share": (dropped / parent_known_irrelevant
                                              if parent_known_irrelevant else None),
        "relevant_kept": relevant_kept,
        "known_irrelevant_kept": known_irrelevant_kept,
        "non_irrelevant_kept": non_irrelevant_kept,
        "parent_non_irrelevant_traffic": non_irrelevant_parent,
        "unresolved_outside_children_traffic": unresolved_outside,
        "parent_relevant_traffic": parent_relevant,
        "parent_known_irrelevant_traffic": parent_known_irrelevant,
    }


# --------------------------------------------------------------------------------------
# The decision engine (section 6 of the plan)
# --------------------------------------------------------------------------------------
def classify_target(target: str, records: List[Dict], metrics: Dict, children: List[Dict],
                    level: str, task2_config: Dict, matcher) -> Dict:
    """
    Apply the decision rules to one target, in the order the plan gives.

    1. not enough evidence      -> REVIEW
    2. mostly relevant traffic  -> KEEP
    3. supported children       -> NARROW, or REVIEW when the children keep too
                                    little of the parent's relevant traffic.
                                    That REVIEW is final: it never becomes a
                                    REMOVE, because removing the parent would
                                    throw away relevant inventory.
    4. no supported child and mostly irrelevant traffic -> REMOVE
    5. anything else            -> REVIEW

    `metrics` are the ATTRIBUTED metrics - the URLs Task 1 gave this target.
    The covered metrics (what the target matches today) are reported separately
    and only used for the removal row.
    """
    remove_cfg = task2_config["remove"]
    keep_cfg = task2_config["keep"]
    child_cfg = task2_config["child_section"]

    result = {
        "target": target,
        "level": level,
        "decision": "",
        "decision_reason": "",
        "reason_for_review": "",
        "missing_evidence": "",
        "what_to_check": "",
        "retained": None,
        "kept_relevant_traffic_share": None,
        "retained_non_irrelevant_traffic_share": None,
        "unresolved_outside_children_traffic_share": None,
        "kept_non_irrelevant_traffic": None,
        "parent_non_irrelevant_traffic": None,
        "unresolved_outside_children_traffic": None,
        "dropped_irrelevant_traffic_share": None,
        "supported_children": [],
        "candidate_pages": [],
    }
    supported_children = [child for child in children if child["supported"]]

    # 1. not enough evidence -> REVIEW
    # Evidence needs breadth (distinct URLs), volume (sampled requests) and
    # measured pages. Two distinct URLs are the absolute floor: one URL can
    # never justify removal, even in a sample/test configuration.
    min_distinct_urls = max(2, task2_config.get(
        "min_distinct_urls", task2_config["min_urls"]))
    insufficient = []
    if metrics["url_count"] < task2_config["min_urls"]:
        insufficient.append(f"{metrics['url_count']} URL(s)")
    if metrics["distinct_url_count"] < min_distinct_urls:
        insufficient.append(f"{metrics['distinct_url_count']} distinct URL(s)")
    if metrics["sampled_count"] < task2_config["min_sampled_count"]:
        insufficient.append(f"{metrics['sampled_count']} sampled request(s)")
    if insufficient:
        result["decision"] = "REVIEW"
        result["reason_for_review"] = (
            f"Not enough evidence to judge this entry: {metrics['url_count']} URL(s), "
            f"{metrics['distinct_url_count']} distinct URL(s) and "
            f"{metrics['sampled_count']} sampled request(s) matched it; the minimum is "
            f"{task2_config['min_urls']} URL(s), {min_distinct_urls} distinct URL(s) and "
            f"{task2_config['min_sampled_count']} sampled request(s).")
        result["missing_evidence"] = (
            f"needs at least {task2_config['min_urls']} URL(s), {min_distinct_urls} "
            f"distinct URL(s) and {task2_config['min_sampled_count']} sampled request(s)")
        result["what_to_check"] = ("collect more distinct measured URLs and traffic, then "
                                   "review the entry; one low-scoring URL is not enough "
                                   "to remove it")
        result["decision_reason"] = result["reason_for_review"]
        result["candidate_pages"] = collect_candidate_pages(target, records, children, matcher)
        return result

    # 2. mostly relevant traffic -> KEEP
    if _at_least(metrics["relevant_traffic_share"], keep_cfg["min_relevant_traffic_share"]):
        result["decision"] = "KEEP"
        result["decision_reason"] = (
            f"KEEP: {_pct(metrics['relevant_traffic_share'])} of the traffic under this entry "
            f"is relevant. Matching has no exclusions, so the whole entry is kept.")
        return result

    # 3. conflicting evidence -> REVIEW. A conflicting Task 1 audit flag
    # means the score is not conclusive enough to justify narrowing or removal.
    if metrics.get("conflict_url_count", 0):
        result["decision"] = "REVIEW"
        result["reason_for_review"] = (
            f"Conflicting evidence: {metrics['conflict_url_count']} URL(s) carry "
            f"conflicting lexical and semantic signals, so the aggregated score is not "
            f"conclusive enough to change this entry.")
        result["missing_evidence"] = (
            "a human decision on the conflicting URLs before narrowing or removing "
            "this entry")
        result["what_to_check"] = ("review the conflicting URLs and resolve their "
                                   "relevance before changing this entry")
        result["decision_reason"] = result["reason_for_review"]
        result["candidate_pages"] = collect_candidate_pages(target, records, children, matcher)
        return result

    # 4. supported children -> NARROW, or a final REVIEW
    if supported_children and level in ("site", "section"):
        retention = _retention(target, metrics, records, supported_children, matcher)
        child_names = ", ".join(child["target"] for child in supported_children)
        result["supported_children"] = [child["target"] for child in supported_children]
        result["retained"] = retention["retained"]
        result["kept_relevant_traffic_share"] = retention["kept_relevant_traffic_share"]
        result["retained_non_irrelevant_traffic_share"] = retention[
            "retained_non_irrelevant_traffic_share"]
        result["unresolved_outside_children_traffic_share"] = retention[
            "unresolved_outside_children_traffic_share"]
        result["kept_non_irrelevant_traffic"] = retention["non_irrelevant_kept"]
        result["parent_non_irrelevant_traffic"] = retention["parent_non_irrelevant_traffic"]
        result["unresolved_outside_children_traffic"] = retention[
            "unresolved_outside_children_traffic"]
        result["dropped_irrelevant_traffic_share"] = retention["dropped_irrelevant_traffic_share"]

        retention_threshold = child_cfg["min_parent_relevant_traffic_retained"]
        relevant_retention_ok = _at_least(retention["retained"], retention_threshold)
        non_irrelevant_retention_ok = _at_least(
            retention["retained_non_irrelevant_traffic_share"], retention_threshold)
        unresolved_outside_ok = _at_most(
            retention["unresolved_outside_children_traffic_share"],
            child_cfg["max_uncertain_traffic_share"])

        if (relevant_retention_ok and non_irrelevant_retention_ok
                and unresolved_outside_ok):
            result["decision"] = "NARROW"
            dropped_phrase = (
                f"drop {_pct(retention['dropped_irrelevant_traffic_share'])} of the "
                f"irrelevant traffic (measured only)"
                if retention["dropped_irrelevant_traffic_share"] is not None
                else "there is no measured irrelevant traffic to drop")
            result["decision_reason"] = (
                f"NARROW: replace this entry with {child_names}. The supported children keep "
                f"{_pct(retention['kept_relevant_traffic_share'])} of the relevant traffic, "
                f"{_pct(retention['retained_non_irrelevant_traffic_share'])} of all "
                f"potentially useful traffic, and {dropped_phrase}.")
            return result

        # The children do not preserve enough safe inventory: REVIEW, final.
        result["decision"] = "REVIEW"
        failures = []
        if not relevant_retention_ok:
            failures.append(
                f"they keep {_pct(retention['retained'])} of the parent's relevant traffic, "
                f"below the required {_pct(retention_threshold)}")
        if not non_irrelevant_retention_ok:
            failures.append(
                f"they keep {_pct(retention['retained_non_irrelevant_traffic_share'])} of "
                f"the parent's potentially useful traffic, below the required "
                f"{_pct(retention_threshold)}")
        if not unresolved_outside_ok:
            failures.append(
                f"{_pct(retention['unresolved_outside_children_traffic_share'])} of the "
                f"parent's traffic is unresolved outside the children, above the allowed "
                f"{_pct(child_cfg['max_uncertain_traffic_share'])}")
        result["reason_for_review"] = (
            "The target contains a supported relevant subsection, but the supported children "
            "do not preserve enough safe inventory outside those children. Removing the "
            "parent could discard relevant, borderline, or unmeasurable pages. "
            + "; ".join(failures) + ".")
        result["missing_evidence"] = "; ".join(failures)
        result["what_to_check"] = ("look at the relevant, borderline, and unmeasurable pages "
                                   "outside the supported children before narrowing or "
                                   "removing this entry")
        result["decision_reason"] = result["reason_for_review"]
        result["candidate_pages"] = collect_candidate_pages(target, records, children, matcher)
        return result

    # 5. no supported child and mostly irrelevant traffic -> REMOVE candidate
    # The same evidence gate must pass for traffic and URL breadth. This keeps
    # a scoring defect on one relevant page from becoming a removal.
    max_relevant_url_share = remove_cfg.get(
        "max_relevant_url_share", remove_cfg["max_relevant_traffic_share"])
    min_distinct_urls = max(2, task2_config.get(
        "min_distinct_urls", task2_config["min_urls"]))
    if (metrics["distinct_url_count"] >= min_distinct_urls
            and _at_least(metrics["irrelevant_traffic_share"],
                  remove_cfg["min_irrelevant_traffic_share"])
            and _at_most(metrics["relevant_traffic_share"],
                         remove_cfg["max_relevant_traffic_share"])
            and _at_most(metrics["relevant_url_share"], max_relevant_url_share)
            and _at_most(metrics["uncertain_traffic_share"],
                         remove_cfg["max_uncertain_traffic_share"])
            and _at_most(metrics["uncertain_url_share"],
                         remove_cfg.get("max_uncertain_url_share",
                                        remove_cfg["max_uncertain_traffic_share"]))):
        result["decision"] = "REMOVE"
        # A removal row is always a candidate. The pipeline never edits the
        # target list, and publication requires explicit human approval.
        approval_phrase = " (human approval required before removal)"
        result["decision_reason"] = (
            f"REMOVE{approval_phrase}: {_pct(metrics['irrelevant_traffic_share'])} of the "
            f"traffic scored in the irrelevant band and only "
            f"{_pct(metrics['relevant_traffic_share'])} was relevant, with "
            f"{_pct(metrics['uncertain_traffic_share'])} unmeasurable.")
        result["candidate_pages"] = collect_candidate_pages(target, records, children, matcher)
        return result

    # 6. mixed or otherwise inconclusive evidence -> REVIEW
    result["decision"] = "REVIEW"
    result["reason_for_review"] = (
        f"Mixed evidence: {_pct(metrics['relevant_traffic_share'])} of the traffic is relevant, "
        f"{_pct(metrics['irrelevant_traffic_share'])} is irrelevant and "
        f"{_pct(metrics['uncertain_traffic_share'])} could not be measured.")
    result["missing_evidence"] = ("the relevant, irrelevant and unmeasurable traffic are mixed, "
                                  "so neither keeping nor removing is safe")
    result["what_to_check"] = ("review the borderline and unmeasurable URLs before changing "
                               "this entry")
    result["decision_reason"] = result["reason_for_review"]
    result["candidate_pages"] = collect_candidate_pages(target, records, children, matcher)
    return result


def analyze_target(target: str, records: List[Dict], targets: List[str],
                   task2_config: Dict, matcher,
                   index: Optional[Task2Index] = None) -> Dict:
    """
    Everything we can say about one target:

        level      site / section / page
        metrics    the attributed metrics (the URLs Task 1 gave this target)
        covered    the covered metrics (every URL the target matches today)
        children   the child sections and whether they are supported
        decision   KEEP / NARROW / REMOVE / REVIEW with its reasons

    This is the function the rest of Task 2 calls per target.
    """
    metrics = aggregate_target(target, records, index)
    covered = aggregate_covered(target, records, matcher, index)
    if index is None:
        owned = [record for record in records
                 if record["matched_target"] == target]
        covered_records = [record for record in records
                           if target in matcher.all_matching_targets(record["url"])]
        metrics["distinct_url_count"] = len({
            matcher.normalize(record["url"]) for record in owned})
        covered["distinct_url_count"] = len({
            matcher.normalize(record["url"]) for record in covered_records})
    level = infer_level(target, records, matcher)
    children = discover_children(target, records, targets, task2_config, matcher, index)
    decision = classify_target(target, records, metrics, children, level, task2_config, matcher)
    return {
        "target": target,
        "level": level,
        "metrics": metrics,
        "covered": covered,
        "children": children,
        "decision": decision,
    }
