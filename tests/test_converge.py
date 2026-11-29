"""Pins the shipped convergence rule's gaps and the corrected rule's behaviour."""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "snippets" / "evaluator"))
from converge import PathResult, Verdict, converge_v1, converge_v2  # noqa: E402

DET, RET, MOD = "deterministic", "retrieval", "model"


def r(path: str, value: str | None, meets: bool | None) -> PathResult:
    return PathResult(path, value, meets)


# ------------------------------------------------ the gaps found in review


def test_v1_gap_calls_two_different_values_verified_without_a_human() -> None:
    d = converge_v1([r(DET, "turnover=12.5cr", True), r(RET, "turnover=8.1cr", True)])
    assert (d.verdict, d.needs_human, d.reason) == (Verdict.VERIFIED, False, "all_paths_agree")


def test_v1_gap_fails_a_bidder_on_one_dissenting_path_without_a_human() -> None:
    d = converge_v1([r(DET, "turnover=12.5cr", True), r(RET, "turnover=12.5cr", True), r(MOD, "turnover=12.5cr", False)])
    assert (d.verdict, d.needs_human) == (Verdict.FAILED, False)


# ------------------------------------------------ the corrected rule


def test_v2_sends_different_values_to_a_human() -> None:
    d = converge_v2([r(DET, "turnover=12.5cr", True), r(RET, "turnover=8.1cr", True)])
    assert (d.verdict, d.needs_human) == (Verdict.NEEDS_REVIEW, True)


def test_v2_sends_a_split_judgement_to_a_human() -> None:
    d = converge_v2([r(DET, "turnover=12.5cr", True), r(RET, "turnover=12.5cr", True), r(MOD, "turnover=12.5cr", False)])
    assert (d.verdict, d.needs_human) == (Verdict.NEEDS_REVIEW, True)


def test_v2_verifies_only_on_agreement_at_quorum() -> None:
    agree = [r(DET, "iso9001=valid_2027", True), r(RET, "iso9001=valid_2027", True)]
    assert converge_v2(agree).verdict is Verdict.VERIFIED
    assert converge_v2(agree[:1]).verdict is Verdict.INSUFFICIENT


def test_v2_fails_automatically_only_when_every_path_agrees_it_is_not_met() -> None:
    d = converge_v2([r(DET, "experience_years=2", False), r(RET, "experience_years=2", False)])
    assert (d.verdict, d.needs_human) == (Verdict.FAILED, False)


def test_v2_missing_evidence_goes_to_a_human() -> None:
    d = converge_v2([r(DET, None, None), r(RET, None, None), r(MOD, None, None)])
    assert (d.verdict, d.needs_human) == (Verdict.MISSING, True)


# ------------------------------------------------ properties over every small case


VALUES = [None, "a", "b"]
MEETS = [None, True, False]


@pytest.mark.parametrize("combo", list(itertools.product(itertools.product(VALUES, MEETS), repeat=3)))
def test_v2_never_decides_alone_when_paths_disagree(combo: tuple[tuple[str | None, bool | None], ...]) -> None:
    results = [r(p, v, m if v is not None else None) for p, (v, m) in zip((DET, RET, MOD), combo, strict=True)]
    d = converge_v2(results)
    found = [x for x in results if x.value is not None]
    opinions = [x for x in found if x.meets is not None]
    disagree = len({x.value for x in found}) > 1 or len({x.meets for x in opinions}) > 1
    if disagree:
        assert d.needs_human, results
    if not d.needs_human:
        # An automatic verdict needs at least two paths that judged the same value the same way.
        assert d.verdict in (Verdict.VERIFIED, Verdict.FAILED), results
        assert len(opinions) >= 2, results
        assert {x.meets for x in opinions} == {d.verdict is Verdict.VERIFIED}, results
