"""T-802: the decision rule of the hybrid against M2, counted by code from results.csv."""

from pathlib import Path

import pytest
from reqgraph_evals import hybrid

CHARACTERS = ("cooperative", "vague", "contradictory")


def rows(hy: list[float], m2: list[float], **extra: str) -> list[dict[str, str]]:
    out = []
    for i, (a, b) in enumerate(zip(hy, m2, strict=True)):
        scenario, character = f"dev-0{i // 3 + 1}", CHARACTERS[i % 3]
        for method, x in (("HY", a), ("M2", b)):
            out.append(
                {
                    "run": f"{scenario}-{character}-{method}-r1",
                    "scenario": scenario,
                    "character": character,
                    "repeat": "1",
                    "it_level": "3",
                    "method": method,
                    "recall_k30": str(x),
                    "error": extra.get(f"error_{method}_{i}", ""),
                    "fallback_calls": "0",
                    "cost_usd": "0.1",
                }
            )
    return out


BASE = [0.6, 0.5, 0.4, 0.7, 0.6, 0.5, 0.65, 0.55, 0.45]


def outcome(data: list[dict[str, str]]) -> str:
    return hybrid.decide(*hybrid.arms(data))[0]


def test_better_needs_the_noise_and_every_scenario() -> None:
    assert outcome(rows([x + 0.1 for x in BASE], BASE)) == "лучше"
    worse_in_one = [x + 0.1 for x in BASE[:6]] + [x - 0.01 for x in BASE[6:]]
    assert outcome(rows(worse_in_one, BASE)) == "неразличимы"


def test_worse_and_indistinguishable() -> None:
    assert outcome(rows([x - 0.1 for x in BASE], BASE)) == "хуже"
    jitter = [0.02, -0.03, 0.01, -0.02, 0.03, -0.01, 0.02, -0.02, 0.0]
    assert outcome(rows([x + j for x, j in zip(BASE, jitter, strict=True)], BASE)) == "неразличимы"


def test_missing_pairs_or_two_failures_give_no_conclusion() -> None:
    assert outcome(rows(BASE[:8], BASE[:8])) == "нет вывода"
    two = rows([x + 0.1 for x in BASE], BASE, error_HY_0="boom", error_HY_1="boom")
    assert outcome(two) == "нет вывода"


def test_a_failed_run_counts_as_zero() -> None:
    data = rows(BASE, BASE, error_HY_0="ModelHTTPError: 502")
    d = hybrid.diff(*hybrid.arms(data), "recall_k30")
    assert d.by_scenario["dev-01"] == pytest.approx(-0.2)  # 0 − 0,6 in one of three cases


def test_the_report_names_the_outcome_and_refuses_test_scenarios(tmp_path: Path) -> None:
    text = hybrid.summary_markdown("x", rows([x + 0.1 for x in BASE], BASE))
    assert "**Итог: лучше**" in text and "| **recall_k30** (решает) | " in text
    csv_path = tmp_path / "r.csv"
    data = rows(BASE, BASE)
    data[0]["scenario"] = "test-01"
    import csv

    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(data[0]))
        w.writeheader()
        w.writerows(data)
    with pytest.raises(SystemExit, match="только на dev"):
        hybrid.main([str(csv_path), "--name", "x", "--out", str(tmp_path)])
