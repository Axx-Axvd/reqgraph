"""T-610: the measure and the rule of the judge of another family, on stub judges: no network."""

import csv
from pathlib import Path
from typing import Any

import pytest
from reqgraph.llm.router import CallStats
from reqgraph_evals import judgefamily as jf
from reqgraph_evals.metrics.recall import Verdict

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _write(path: Path, rows: list[dict[str, Any]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return path


@pytest.fixture
def files(tmp_path: Path) -> dict[str, Path]:
    pairs = []
    for ref, method in (("H-001", "M2"), ("H-002", "B3")):
        for i, sim in enumerate(("0.9", "0.7", "0.6"), 1):
            pairs.append(
                {
                    "run": f"dev-01-vague-{method}-r1",
                    "hidden_id": ref,
                    "hidden": f"эталон {ref}",
                    "found_id": f"FR-00{i}",
                    "found": f"требование {i}",
                    "similarity": sim,
                    "judge": "False",
                    "level": "none",
                }
            )
    key = [
        {"code": "J001", "run": "dev-01-vague-B3-r1", "method": "B3", "hidden_id": "H-002"},
        {"code": "J002", "run": "dev-01-vague-M2-r1", "method": "M2", "hidden_id": "H-001"},
    ]
    return {
        "pairs": _write(tmp_path / "pairs.csv", pairs),
        "key": _write(tmp_path / "key.csv", key),
        "author": _write(
            tmp_path / "a.csv",
            [{"code": "J001", "level": "full"}, {"code": "J002", "level": "none"}],
        ),
        "claude": _write(
            tmp_path / "c.csv",
            [{"code": "J001", "level": "partial"}, {"code": "J002", "level": "full"}],
        ),
        "chatgpt": _write(
            tmp_path / "g.csv",
            [{"code": "J001", "level": "none"}, {"code": "J002", "level": "partial"}],
        ),
    }


def test_references_keep_the_judges_order_and_the_persons_level(files: dict[str, Path]) -> None:
    refs = jf.t608(files["pairs"], files["key"], files["author"])
    assert [r["code"] for r in refs] == ["J001", "J002"]
    assert [c["id"] for c in refs[0]["candidates"]] == ["FR-001", "FR-002", "FR-003"]
    assert refs[0]["human"] == "full" and refs[0]["method"] == "B3"


def test_the_full_list_keeps_only_where_both_raters_agree_on_fully_or_not(
    files: dict[str, Path],
) -> None:
    refs = jf.full(files["pairs"], files["key"], (files["claude"], files["chatgpt"]))
    # J001: partial and none — both «not fully»; J002: full against partial — dropped
    assert [(r["code"], r["human"]) for r in refs] == [("J001", "none")]


async def test_a_failed_call_is_none_and_the_spending_cap_stops(files: dict[str, Path]) -> None:
    refs = jf.t608(files["pairs"], files["key"], files["author"])
    stats = CallStats("judge", "m", "p", 1000, 80, 1, 0.01, None, 5, "ok")
    calls = 0

    async def judge(reference: str, candidates: list[str]) -> tuple[Verdict, CallStats | None]:
        nonlocal calls
        calls += 1
        if reference.endswith("H-001"):
            raise RuntimeError("schema")
        return Verdict(matches=[1], level="full"), stats

    rows = await jf.judge_all(refs, judge, rub_per_usd=80)
    assert [r["judge"] for r in rows] == ["full", "none"] and "error" in rows[1]
    assert rows[0]["cost_rub"] == pytest.approx(0.8)
    capped = await jf.judge_all(refs, judge, rub_per_usd=80, max_rub=0.5)
    assert len(capped) == 1


def _rows(pattern: list[tuple[str, str, str]]) -> list[dict[str, Any]]:
    return [
        {
            "code": f"J{i:03}",
            "method": m,
            "human": h,
            "judge": j,
            "input_tokens": 1000,
            "output_tokens": 80,
            "cost_rub": 0.02,
        }
        for i, (m, h, j) in enumerate(pattern)
    ]


def test_a_judge_that_copies_the_person_agrees_fully() -> None:
    rows = _rows([(m, lv, lv) for m in jf.METHODS for lv in ("full", "none", "partial", "full")])
    s = jf.summary(rows)
    assert s["binary"]["kappa"] == 1.0 and s["sensitivity"] == 1.0 and s["specificity"] == 1.0
    assert set(s["methods"]) == set(jf.METHODS) and s["rub_per_call"] == pytest.approx(0.02)


def _result(
    low: float, kappa: float, method_min: float, rub: float, full: float | None = 0.9
) -> dict[str, Any]:
    t = {
        "n": 200,
        "errors": 0,
        "binary": {"low": low, "kappa": kappa},
        "methods": {"M2": 0.8, "B3": method_min},
        "rub_per_call": rub,
    }
    out: dict[str, Any] = {"t608": t}
    if full is not None:
        out["full"] = {**t, "binary": {"low": 0.7, "kappa": full}, "rub_per_call": rub}
    return out


def test_the_cheapest_model_that_passes_is_chosen() -> None:
    results = {
        "qwen": _result(0.667, 0.761, 0.583, 0.033),
        "a": _result(0.65, 0.75, 0.61, 0.05),
        "b": _result(0.70, 0.80, 0.70, 0.02),
        "c": _result(0.62, 0.70, 0.50, 0.001),  # cheapest, but B3 below 0.6
    }
    d = jf.decide(results, "qwen")
    assert not d["models"]["qwen"]["passes"] and not d["models"]["c"]["passes"]
    assert d["chosen"] == "b" and d["judge"] == "b" and d["full_check"] is True


def test_close_costs_go_to_the_larger_lower_bound() -> None:
    results = {"a": _result(0.65, 0.75, 0.61, 0.0200), "b": _result(0.70, 0.80, 0.70, 0.0215)}
    assert jf.decide(results, "qwen")["chosen"] == "b"


def test_a_judge_too_dear_for_s6_does_not_pass() -> None:
    dear = jf.S6_CAP_RUB / jf.S6_CALLS * 1.01
    d = jf.decide({"a": _result(0.7, 0.8, 0.7, dear)}, "qwen")
    assert d["models"]["a"]["checks"]["s6_cost"] is False and d["judge"] == "qwen"


def test_nobody_passes_and_qwen_stays() -> None:
    d = jf.decide(
        {"qwen": _result(0.667, 0.761, 0.583, 0.033), "a": _result(0.55, 0.7, 0.65, 0.01)}, "qwen"
    )
    assert d["chosen"] is None and d["judge"] == "qwen" and not d["author_decides"]


def test_a_weak_full_list_check_goes_to_the_author() -> None:
    d = jf.decide({"a": _result(0.7, 0.8, 0.7, 0.01, full=0.7)}, "qwen")
    assert d["chosen"] == "a" and d["full_check"] is False
    assert d["judge"] == "qwen" and d["author_decides"]
