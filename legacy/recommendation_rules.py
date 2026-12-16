"""
Task 1 recommendation engine - PART 2a: the four rules.

This file holds the actual decision rules, one method per action:

    discover_add_candidates()     -> ADD rows
    discover_expand_candidates()  -> EXPAND rows
    evaluate_existing_targets()   -> REMOVE and REVIEW rows for existing entries
    discover_review_candidates()  -> REVIEW rows for missed URLs we cannot act on

`RecommendationEngine` (in `recommendations.py`) inherits from `RecommendationRules`,
so an engine object has all four rules available.

HOW TO CHANGE A RULE (two ways, pick either):

  1. Config (easiest): open `config/campaign.yaml`, find the `recommendations:`
     block and change the number. Every threshold used below comes from there.

  2. Code: find the method named above, change the code, run the tests
     (`pytest tests/test_recommendations.py -v`).

Three promises this file keeps:
  * `sampled_count` is traffic, never relevance. It only weights the mean.
  * A crawl failure, insufficient content or an opaque URL cannot prove
    irrelevance, so those rows never cause a REMOVE.
  * Every row is backed by real input URLs and real traffic numbers.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Sequence, Tuple

from .recommendation_data import (CandidateMetrics, Recommendation, UrlEvidence,
                                 calculate_candidate_metrics)


class RecommendationRules:
    """The four rules. Used through `RecommendationEngine`, never on its own."""

    # ----------------------------------------------------------------------------------
    # ADD - relevant missed traffic the target list does not cover
    # ----------------------------------------------------------------------------------
    def discover_add_candidates(self) -> List[Recommendation]:
        """
        Group relevant missed URLs into the narrowest useful target.

        Order of preference: section, then whole site, then single page.
        A section needs `add_min_urls_per_section` supporting relevant URLs and at
        least `add_min_section_relevant_pct` of the pages observed under it must
        be relevant. A whole-domain entry is proposed only when no section entry
        can be justified. A candidate already covered by the target list is never
        an ADD.
        """
        relevant_misses = [u for u in self.inputs.miss_urls
                           if u.score >= self.rules["add_min_score"]]
        if not relevant_misses:
            return []

        by_domain: Dict[str, List[UrlEvidence]] = defaultdict(list)
        for evidence in self.inputs.miss_urls:
            by_domain[self.normalize(evidence.url).split("/")[0]].append(evidence)

        recommendations: List[Recommendation] = []
        claimed: set = set()      # URLs already explained by an emitted recommendation
        for domain in sorted(by_domain):
            domain_urls = by_domain[domain]
            relevant_in_domain = [u for u in domain_urls
                                  if u.score >= self.rules["add_min_score"]]
            if not relevant_in_domain:
                continue

            # --- section level first: the narrowest useful entry wins ---
            section_support: Dict[str, List[UrlEvidence]] = defaultdict(list)
            for evidence in relevant_in_domain:
                for prefix in self._prefixes(self.normalize(evidence.url)):
                    depth = self._depth(prefix)
                    if depth == 0:
                        continue          # the domain is handled below
                    if depth > self.rules["add_max_level_depth"]:
                        continue
                    section_support[prefix].append(evidence)

            emitted_section = False
            for prefix in sorted(section_support, key=lambda p: (-self._depth(p), p)):
                support = section_support[prefix]
                if len(support) < self.rules["add_min_urls_per_section"]:
                    continue
                under = [u for u in domain_urls
                         if self.normalize(u.url) == prefix
                         or self.normalize(u.url).startswith(prefix + "/")]
                if not under:
                    continue
                relevant_under = [u for u in under if u.score >= self.rules["add_min_score"]]
                pct_relevant_under = 100.0 * len(relevant_under) / len(under)
                if pct_relevant_under < self.rules["add_min_section_relevant_pct"]:
                    continue
                if any(u.url in claimed for u in under):
                    continue          # these URLs are already covered by a narrower entry
                if self._is_covered(prefix):
                    continue
                m = self._metrics_for(prefix, under)
                recommendations.append(self._make_add(prefix, m, under))
                claimed.update(u.url for u in under)
                emitted_section = True

            if emitted_section:
                continue

            # --- site level, only when no section entry can be justified ---
            domain_metrics = calculate_candidate_metrics(
                domain, domain_urls,
                int(self.rules["relevant_min"]), int(self.rules["review_min"]))
            top_sections = {self.normalize(u.url).split("/")[1]
                            for u in relevant_in_domain if "/" in self.normalize(u.url)}
            domain_ok = (
                len(relevant_in_domain) >= self.rules["add_min_urls_per_domain"]
                and len(top_sections) >= self.rules["add_min_domain_sections"]
                and domain_metrics.pct_not_relevant <= self.rules["add_max_domain_not_relevant_pct"]
            )
            if domain_ok and not self._is_covered(domain):
                m = self._metrics_for(domain, domain_urls)
                recommendations.append(self._make_add(domain, m, domain_urls))
                claimed.update(u.url for u in domain_urls)
                continue

            # --- page level for anything still unclaimed ---
            for evidence in relevant_in_domain:
                if evidence.url in claimed:
                    continue
                normalized = self.normalize(evidence.url)
                if self._is_covered(normalized):
                    continue
                m = self._metrics_for(normalized, [evidence])
                recommendations.append(self._make_add(normalized, m, [evidence]))
                claimed.add(evidence.url)

        return recommendations

    def _make_add(self, target: str, m: CandidateMetrics,
                  urls: Sequence[UrlEvidence]) -> Recommendation:
        return Recommendation(
            target=target, action="ADD", level=self._level_for(m, positive=True),
            score=int(round(m.weighted_mean_score)),
            url_count=m.url_count, sampled_count=m.sampled_count,
            reason=self._add_reason(target, m, urls),
            supporting_urls=[u.url for u in urls])

    def _add_reason(self, target: str, m: CandidateMetrics,
                    urls: Sequence[UrlEvidence]) -> str:
        noun = "URL" if m.url_count == 1 else "URLs"
        parts = [
            f"{m.url_count} missed {noun} would be captured by this entry "
            f"({m.pct_relevant:.0f}% of them scored >= {int(self.rules['add_min_score'])}; "
            f"{self._score_note(m)})",
            f"total sampled_count {m.sampled_count}",
        ]
        if m.crawl_success:
            parts.append(f"{m.crawl_success} of {m.crawl_attempted} crawled pages confirmed the topic")
        elif m.crawl_attempted:
            parts.append(f"{m.crawl_attempted} crawl attempts failed, so evidence is URL-only")
        else:
            parts.append("evidence is URL-only (page was not a crawl candidate)")

        phrases = sorted({p for u in urls for p in u.positive_phrases})[:3]
        if phrases:
            parts.append(f"matched phrases: {', '.join(phrases)}")
        parts.append(f"granularity: {self._granularity(target)}")
        return "; ".join(parts) + "."

    # ----------------------------------------------------------------------------------
    # EXPAND - an existing entry is too narrow
    # ----------------------------------------------------------------------------------
    def discover_expand_candidates(self) -> List[Recommendation]:
        """
        An existing target is too narrow: relevant traffic sits beside it under a
        parent path the target list does not cover.

        Example: the list holds `example.com/buy`, relevant misses arrive under
        `example.com/sell`, and `example.com` itself is not listed. The entry
        `example.com/buy` is then too narrow - widening it to `example.com` captures
        the relevant sibling traffic.

        The row's target is the existing entry to widen; the reason names the wider
        path so the buyer can edit that line of the target list.
        """
        relevant_misses = [u for u in self.inputs.miss_urls
                           if u.score >= self.rules["expand_min_score"]]
        if not relevant_misses:
            return []

        existing: Dict[str, str] = {}
        for target in self.inputs.target_list:
            existing.setdefault(self.normalize(target), target)

        # Every observed miss URL, grouped by domain, so a wide parent can be judged
        # on how much of its traffic is actually relevant.
        miss_by_domain: Dict[str, List[UrlEvidence]] = defaultdict(list)
        for evidence in self.inputs.miss_urls:
            miss_by_domain[self.normalize(evidence.url).split("/")[0]].append(evidence)

        # Longest common path between a relevant missed URL and an existing target.
        by_parent: Dict[str, List[UrlEvidence]] = defaultdict(list)
        parent_entries: Dict[str, List[str]] = defaultdict(list)
        for evidence in relevant_misses:
            url_parts = self.normalize(evidence.url).split("/")
            for norm_target, original_target in existing.items():
                target_parts = norm_target.split("/")
                common = 0
                while (common < len(url_parts) and common < len(target_parts)
                       and url_parts[common] == target_parts[common]):
                    common += 1
                if common == 0:
                    continue                       # different domains
                if common >= len(target_parts):
                    continue                       # the URL sits under that target already
                parent = "/".join(url_parts[:common])
                if parent in existing:
                    continue                       # the parent is already covered
                if len(parent.split("/")) < self.rules["expand_min_shared_depth"]:
                    continue
                by_parent[parent].append(evidence)
                if original_target not in parent_entries[parent]:
                    parent_entries[parent].append(original_target)

        recommendations: List[Recommendation] = []
        for parent in sorted(by_parent):
            urls = by_parent[parent]
            self.expand_candidates_found += 1
            if len(urls) < self.rules["expand_min_urls"]:
                continue

            # A wider entry only makes sense when the traffic under it is mostly relevant.
            domain = parent.split("/")[0]
            observed = miss_by_domain.get(domain, [])
            under = [u for u in observed if u.url in {x.url for x in urls}]
            relevant_under = [u for u in under if u.score >= self.rules["expand_min_score"]]
            if under and (100.0 * len(relevant_under) / len(under)
                          < self.rules["add_min_section_relevant_pct"]):
                continue

            # Do not widen into a parent whose sibling sections already look off-topic.
            if self._excluded_siblings_under(parent):
                continue

            # The existing entry to widen is the deepest one under the parent.
            entries = sorted(parent_entries[parent],
                             key=lambda t: -self._depth(self.normalize(t)))
            target = entries[0]
            m = self._metrics_for(target, urls)
            recommendations.append(Recommendation(
                target=target, action="EXPAND", level=self._level_for(m, positive=True),
                score=int(round(m.weighted_mean_score)),
                url_count=m.url_count, sampled_count=m.sampled_count,
                reason=self._expand_reason(target, parent, m),
                supporting_urls=[u.url for u in urls]))
        return recommendations

    def _excluded_siblings_under(self, parent: str) -> List[str]:
        """Existing targets under `parent` that already look like excluded-topic sections."""
        risky = []
        for target in self.inputs.target_list:
            norm = self.normalize(target)
            if not norm.startswith(parent + "/"):
                continue
            group = self.inputs.match_by_target.get(target, [])
            if not group:
                continue
            m = calculate_candidate_metrics(target, group,
                                            int(self.rules["relevant_min"]),
                                            int(self.rules["review_min"]))
            if m.pct_not_relevant >= 60 or m.urls_with_negative_evidence:
                risky.append(target)
        return risky

    def _expand_reason(self, target: str, parent: str, m: CandidateMetrics) -> str:
        noun = "URL" if m.url_count == 1 else "URLs"
        parts = [
            f"widen {target} to {parent}",
            f"{m.url_count} relevant missed {noun} sit under {parent} today and are not "
            f"covered by the target list",
            self._score_note(m),
            f"total sampled_count {m.sampled_count}",
        ]
        if m.crawl_success:
            parts.append(f"{m.crawl_success} successful crawl(s) confirmed the topic")
        else:
            parts.append("evidence is URL-only")
        parts.append("the wider entry is broader than the current one, so a human should confirm "
                     "the sibling sections are on-topic")
        return "; ".join(parts) + "."

    # ----------------------------------------------------------------------------------
    # REMOVE / REVIEW - judge the entries that already exist
    # ----------------------------------------------------------------------------------
    def evaluate_existing_targets(self) -> Tuple[List[Recommendation], List[Recommendation],
                                                 List[Recommendation]]:
        """
        Judge every existing target that matched at least one URL.

        Returns (remove_recommendations, review_recommendations, preserve_adds).
        `preserve_adds` are the narrow entries that keep the relevant part of a
        removed broad target in the target list.
        """
        removes: List[Recommendation] = []
        reviews: List[Recommendation] = []
        preserve_adds: List[Recommendation] = []

        for target in sorted(self.inputs.match_by_target):
            urls = self.inputs.match_by_target[target]
            m = self._metrics_for(target, urls)

            # Only informative URLs and fetched pages can prove irrelevance.
            not_relevant = [u for u in urls
                            if u.informative and u.score < self.rules["review_min"]]
            negative_topic_pct = (100.0 * m.eligible_negative_topic / len(not_relevant)
                                  if not_relevant else 0.0)
            opaque_pct = (100.0 * sum(1 for u in urls if u.is_opaque) / len(urls)
                          if urls else 0.0)

            remove_ready = (
                m.eligible_count >= self.rules["remove_min_urls"]
                and m.eligible_not_relevant >= self.rules["remove_min_negative_urls"]
                and m.eligible_pct_not_relevant >= self.rules["remove_min_not_relevant_pct"]
                and m.eligible_pct_relevant <= self.rules["remove_max_relevant_pct"]
                and negative_topic_pct >= self.rules["remove_min_negative_evidence_pct"]
                and opaque_pct <= self.rules["remove_max_opaque_pct"]
            )

            if remove_ready:
                paired, blockers = self._preserve_relevant_parts(target, urls)
                if blockers:
                    # A page under the target still shows a weak positive signal.
                    # Removing the target could drop relevant inventory -> human decides.
                    reviews.append(self._make_review(
                        target, m, urls, "mixed relevant and irrelevant traffic",
                        note=f"removing the entry would drop {len(blockers)} URL(s) that still show "
                             f"a positive topic signal, so a human decides"))
                    continue

                removes.append(self._make_remove(target, m, urls, negative_topic_pct, paired))
                preserve_adds.extend(paired)
                continue

            # Mixed, borderline or too little evidence -> REVIEW instead of a hard REMOVE.
            low_all = [u for u in urls if u.score < self.rules["review_min"]]
            uncertain = [u for u in urls
                         if self.rules["review_min"] <= u.score < self.rules["relevant_min"]]
            if m.url_count >= self.rules["review_min_urls"] and (
                    low_all or uncertain or m.urls_review_required):
                reviews.append(self._make_review(target, m, urls,
                                                 self._review_kind(m, urls)))

        return removes, reviews, preserve_adds

    def _review_kind(self, m: CandidateMetrics, urls: Sequence[UrlEvidence]) -> str:
        """Why a target needs a human, in plain words."""
        if m.eligible_count == 0 and m.crawl_attempted:
            return "crawl failures left no usable evidence"
        if m.eligible_count == 0:
            return "opaque URLs left no usable evidence"
        if any(u.score < self.rules["review_min"] and not u.informative for u in urls):
            return "low-scoring URLs that could not be confirmed"
        if m.pct_relevant > 0 and m.pct_not_relevant > 0:
            return "mixed relevant and irrelevant traffic"
        if m.url_count < self.rules["remove_min_urls"] and any(
                u.score < self.rules["review_min"] for u in urls):
            return "too few observations"
        if any(self.rules["review_min"] <= u.score < self.rules["relevant_min"] for u in urls) \
                and m.pct_relevant > 0:
            return "relevant traffic mixed with borderline traffic"
        if any(self.rules["review_min"] <= u.score < self.rules["relevant_min"] for u in urls):
            return "traffic that stayed in the review band"
        return "uncertain relevance"

    def _make_review(self, target: str, m: CandidateMetrics, urls: Sequence[UrlEvidence],
                     kind: str, note: str = "") -> Recommendation:
        noun = "URL" if m.url_count == 1 else "URLs"
        parts = [
            f"{m.url_count} matched {noun} mapped to this target show {kind}",
            self._score_note(m),
            f"{m.pct_relevant:.0f}% relevant vs {m.pct_not_relevant:.0f}% below "
            f"{int(self.rules['review_min'])}",
            f"total sampled_count {m.sampled_count}",
        ]
        if note:
            parts.append(note)
        if m.urls_with_negative_evidence:
            parts.append(f"excluded-topic evidence on {m.urls_with_negative_evidence} URL(s)")
        if m.urls_review_required:
            parts.append(f"{m.urls_review_required} URL(s) carry conflicting signals")
        if m.eligible_count < m.url_count:
            parts.append(f"{m.url_count - m.eligible_count} URL(s) could not be used as evidence "
                         f"(crawl failure, insufficient content or opaque URL)")
        if m.crawl_success:
            parts.append(f"{m.crawl_success} of {m.crawl_attempted} crawls succeeded")
        else:
            parts.append("no successful crawl, so the decision stays with a human")
        parts.append("no automatic change recommended")
        parts.append(f"granularity: {self._granularity(target)}")
        return Recommendation(
            target=target, action="REVIEW", level=self._level_for(m, positive=False),
            score=int(round(m.weighted_mean_score)),
            url_count=m.url_count, sampled_count=m.sampled_count,
            reason="; ".join(parts) + ".", supporting_urls=[u.url for u in urls])

    def _preserve_relevant_parts(self, removed_target: str, urls: Sequence[UrlEvidence]):
        """
        Work out how to keep the relevant part of a broad target alive.

        A URL under the target is *strongly protected* when it scored in the relevant
        band or matched a positive topic phrase. Those URLs are added back as narrow
        entries (section when several share a path, page otherwise).

        A URL with only a weak positive signal (positive embedding but no phrase match
        and a score below the relevant band) is a *blocker*: it is returned so the
        caller can fall back to REVIEW instead of removing inventory we cannot judge.

        Returns (paired_adds, blockers).
        """
        removed_norm = self.normalize(removed_target)
        strong: List[UrlEvidence] = []
        blockers: List[UrlEvidence] = []

        for evidence in urls:
            if not evidence.informative:
                continue
            if evidence.score >= self.rules["relevant_min"] or evidence.has_positive_evidence:
                strong.append(evidence)
            elif evidence.positive_signal and not evidence.excluded_topic_evidence:
                blockers.append(evidence)

        # Group protected URLs by the first path segment below the removed target.
        groups: Dict[str, List[UrlEvidence]] = defaultdict(list)
        for evidence in strong:
            norm = self.normalize(evidence.url)
            if norm.startswith(removed_norm + "/"):
                first = norm[len(removed_norm) + 1:].split("/")[0]
                group_key = f"{removed_norm}/{first}"
            else:
                group_key = norm
            groups[group_key].append(evidence)

        paired: List[Recommendation] = []
        for group_key in sorted(groups):
            group_urls = groups[group_key]
            if len(group_urls) >= 2:
                target = group_key                          # a section
            else:
                target = self.normalize(group_urls[0].url)   # a single page

            # If another surviving target already covers this path, it stays covered.
            if self._covered_by_other_target(target, removed_target):
                continue

            m = self._metrics_for(target, group_urls)
            paired.append(Recommendation(
                target=target, action="ADD", level=self._level_for(m, positive=True),
                score=int(round(m.weighted_mean_score)),
                url_count=m.url_count, sampled_count=m.sampled_count,
                reason=self._preserve_reason(removed_target, target, m, group_urls),
                supporting_urls=[u.url for u in group_urls]))

        return paired, blockers

    def _covered_by_other_target(self, candidate: str, excluded_target: str) -> bool:
        """True when a target other than `excluded_target` already covers `candidate`."""
        for target in self.inputs.target_list:
            if target == excluded_target:
                continue
            norm = self.normalize(target)
            if candidate == norm or candidate.startswith(norm + "/"):
                return True
        return False

    def _preserve_reason(self, removed_target: str, target: str, m: CandidateMetrics,
                         urls: Sequence[UrlEvidence]) -> str:
        parts = [
            f"keeps the relevant part of {removed_target} in the target list",
            f"{m.url_count} URL{'s' if m.url_count != 1 else ''} scored in the relevant band "
            f"or matched a positive topic phrase under it",
            self._score_note(m),
            f"total sampled_count {m.sampled_count}",
        ]
        phrases = sorted({p for u in urls for p in u.positive_phrases})[:3]
        if phrases:
            parts.append(f"matched phrases: {', '.join(phrases)}")
        parts.append(f"granularity: {self._granularity(target)}")
        return "; ".join(parts) + "."

    def _make_remove(self, target: str, m: CandidateMetrics, urls: Sequence[UrlEvidence],
                     negative_pct: float, paired: Sequence[Recommendation]) -> Recommendation:
        parts = [
            f"{m.eligible_pct_not_relevant:.0f}% of {m.eligible_count} measured URLs scored below "
            f"{int(self.rules['review_min'])}",
            self._score_note(m),
            f"excluded-topic evidence on {m.eligible_negative_topic} of {m.eligible_not_relevant} "
            f"low-scoring URLs ({negative_pct:.0f}%)",
        ]
        phrases = sorted({p for u in urls for p in u.negative_phrases})[:3]
        if phrases:
            parts.append(f"excluded phrases: {', '.join(phrases)}")
        if m.crawl_success:
            parts.append(f"{m.crawl_success} successful crawl(s) confirmed the excluded topic")
        else:
            parts.append("no successful crawl confirmed the topic, so evidence is URL-derived")
        if paired:
            parts.append("replace it with " + ", ".join(p.target for p in paired)
                         + " so the relevant traffic stays covered")
        else:
            parts.append("no relevant traffic was measured under it")
        parts.append(f"granularity: {self._granularity(target)}")
        return Recommendation(
            target=target, action="REMOVE", level=self._level_for(m, positive=False),
            score=int(round(m.weighted_mean_score)),
            url_count=m.url_count, sampled_count=m.sampled_count,
            reason="; ".join(parts) + ".", supporting_urls=[u.url for u in urls])

    # ----------------------------------------------------------------------------------
    # REVIEW - missed URLs we cannot act on yet
    # ----------------------------------------------------------------------------------
    def discover_review_candidates(self) -> List[Recommendation]:
        """
        Conservative fallback for missed URLs that look relevant but cannot be acted on.

        Two cases:
          * the URL carries conflicting evidence (review_required), or its crawl failed
            while the URL score was only in the review band;
          * a single URL scored highly but has no corroborating crawl evidence.
        """
        reviews: List[Recommendation] = []
        for evidence in self.inputs.miss_urls:
            if evidence.score < self.rules["review_min"]:
                continue
            normalized = self.normalize(evidence.url)
            if self._is_covered(normalized):
                continue
            conflict = evidence.review_required
            uncertain = (not evidence.crawled_successfully) and evidence.score < self.rules["add_min_score"]
            if not (conflict or uncertain):
                continue
            m = self._metrics_for(f"REVIEW:{normalized}", [evidence])
            kind = ("conflicting positive and negative signals" if conflict else
                    "URL score in the review band and the crawl did not confirm the topic")
            reason = (f"1 missed URL scored {evidence.score} ({kind}); "
                      f"{self._score_note(m)}; "
                      f"sampled_count {evidence.sampled_count if evidence.sampled_count is not None else 'not supplied'}; "
                      f"crawl status {evidence.crawl_status}; needs a human look before any "
                      f"target-list change.")
            reviews.append(Recommendation(
                target=normalized, action="REVIEW", level="LOW",
                score=int(round(m.weighted_mean_score)),
                url_count=1, sampled_count=int(evidence.sampled_count or 0),
                reason=reason, supporting_urls=[evidence.url]))
        return reviews
