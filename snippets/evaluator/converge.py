"""Three evidence paths, one verdict: the rule as first shipped, and after review.

A minimal re-implementation written for this case study (not the product code).
Each path reads the same bidder documents in a different way and reports what
it found for one eligibility criterion:

    deterministic  regex and parsers over extracted text
    retrieval      hybrid keyword and vector search over document chunks
    model          a language model reading the retrieved passages

tests/test_converge.py exercises both rules.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Verdict(Enum):
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    INSUFFICIENT = "INSUFFICIENT"
    MISSING = "MISSING"
    NEEDS_REVIEW = "NEEDS_REVIEW"


@dataclass(frozen=True)
class PathResult:
    path: str
    value: str | None  # canonical form, e.g. "turnover_fy2024_inr=125000000"; None if nothing found
    meets: bool | None  # does the value satisfy the criterion? None if the path cannot say


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    needs_human: bool
    reason: str


def converge_v1(results: list[PathResult]) -> Decision:
    """As first shipped: counts the paths that found anything, never compares what they found."""
    found = [r for r in results if r.value is not None]
    if not found:
        return Decision(Verdict.MISSING, True, "no_path_found_evidence")
    if any(r.meets is False for r in found):
        return Decision(Verdict.FAILED, False, "a_path_says_not_met")
    if len(found) >= 2:
        return Decision(Verdict.VERIFIED, False, "all_paths_agree")  # "agree" was never checked
    return Decision(Verdict.INSUFFICIENT, True, "single_path")


def converge_v2(results: list[PathResult], quorum: int = 2) -> Decision:
    """After review: paths must agree on the same canonical value and the same judgement.

    Any disagreement goes to a person. FAILED is only automatic when every path
    with an opinion found the same value and judged it not met.
    """
    found = [r for r in results if r.value is not None]
    if not found:
        return Decision(Verdict.MISSING, True, "no_path_found_evidence")
    if len({r.value for r in found}) > 1:
        return Decision(Verdict.NEEDS_REVIEW, True, "paths_found_different_values")
    opinions = [r for r in found if r.meets is not None]
    judgements = {r.meets for r in opinions}
    if len(judgements) > 1:
        return Decision(Verdict.NEEDS_REVIEW, True, "paths_disagree_on_criterion")
    # The quorum counts paths that judged the value, not paths that merely found it.
    if len(opinions) < quorum:
        return Decision(Verdict.INSUFFICIENT, True, "below_quorum")
    if judgements == {True}:
        return Decision(Verdict.VERIFIED, False, "paths_agree_met")
    return Decision(Verdict.FAILED, False, "paths_agree_not_met")
