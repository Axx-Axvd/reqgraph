"""T-614: paired comparison over scenarios, effect sizes, Holm and power — on synthetic data."""

import math
from pathlib import Path

import numpy as np
import pytest
from reqgraph_evals.metrics import stats


def _rows(
    values: dict[tuple[str, str], list[float]], metric: str = "recall"
) -> list[dict[str, str]]:
    return [
        {"method": m, "scenario": s, "character": f"c{i}", "it_level": "3", metric: str(v)}
        for (m, s), vs in values.items()
        for i, v in enumerate(vs)
    ]


def test_scenario_means_average_the_runs_of_a_method_in_a_scenario_and_skip_empty_cells() -> None:
    rows = _rows({("M2", "s1"): [0.2, 0.4], ("M2", "s2"): [0.6], ("B3", "s1"): [0.1]})
    rows.append({"method": "B3", "scenario": "s2", "recall": ""})
    means = stats.scenario_means(rows, "recall")
    assert means["M2"] == pytest.approx({"s1": 0.3, "s2": 0.6})
    assert means["B3"] == pytest.approx({"s1": 0.1})
    assert stats.differences(means, "M2", "B3") == pytest.approx({"s1": 0.2})


def test_holm_matches_the_textbook_example() -> None:
    adjusted = stats.holm({"H1": 0.01, "H2": 0.04, "H3": 0.03})
    assert adjusted == pytest.approx({"H1": 0.03, "H3": 0.06, "H2": 0.06})


def test_holm_keeps_the_adjusted_p_values_monotone_and_at_most_one() -> None:
    adjusted = stats.holm({"a": 0.02, "b": 0.021, "c": 0.6})
    assert adjusted == pytest.approx({"a": 0.06, "b": 0.06, "c": 0.6})
    assert stats.holm({"a": 0.5, "b": 0.6})["a"] == 1.0


def test_wilcoxon_is_exact_for_twelve_scenarios_all_in_favour() -> None:
    _, p = stats.wilcoxon([0.01 * (i + 1) for i in range(12)])
    assert p == pytest.approx(2 / 2**12)
    _, one_sided = stats.wilcoxon([0.01 * (i + 1) for i in range(12)], "greater")
    assert one_sided == pytest.approx(1 / 2**12)


def test_wilcoxon_of_no_difference_gives_p_one() -> None:
    assert stats.wilcoxon([0.0] * 12) == (0.0, 1.0)


def test_effect_sizes_on_a_small_example() -> None:
    d = [0.1, 0.2, -0.05, 0.3]
    # Walsh averages, sorted: -0.05 0.025 0.075 0.1 0.125 0.15 0.2 0.2 0.25 0.3
    assert stats.hodges_lehmann(d) == pytest.approx(0.1375)
    # ranks of |d|: 0.05→1, 0.1→2, 0.2→3, 0.3→4; W+ = 9, W- = 1
    assert stats.rank_biserial(d) == pytest.approx(0.8)
    assert stats.rank_biserial([0.0, 0.0]) == 0.0


def test_bootstrap_interval_contains_the_mean_and_is_reproducible() -> None:
    d = [0.05, 0.1, 0.12, -0.02, 0.08, 0.2, 0.0, 0.07, 0.11, 0.03, 0.09, 0.15]
    low, high = stats.bootstrap_ci(d, seed=1)
    assert low < float(np.mean(d)) < high
    assert stats.bootstrap_ci(d, seed=1) == (low, high)


def test_compare_pairs_by_scenario_and_applies_holm_over_the_whole_plan() -> None:
    values: dict[tuple[str, str], list[float]] = {}
    for i in range(12):
        values[("M2", f"s{i}")] = [0.5 + 0.01 * i, 0.52 + 0.01 * i]
        values[("B3", f"s{i}")] = [0.4, 0.42]
        values[("M1", f"s{i}")] = [0.5 + 0.01 * i + (0.01 if i % 2 else -0.01)]
    rows = _rows(values)
    out = stats.compare(rows, [("H1", "recall", "M2", "B3"), ("H1b", "recall", "M2", "M1")])
    first, second = out
    assert first.scenarios == 12 and first.wins == 12 and first.losses == 0
    assert first.mean_diff == pytest.approx(0.1 + 0.055)
    assert first.p == pytest.approx(2 / 2**12)
    assert first.p_holm == pytest.approx(min(1.0, 2 * first.p))
    assert second.p_holm == pytest.approx(max(first.p_holm, second.p))
    assert "| H1 | recall | M2 − B3 | 12 |" in stats.markdown(out)


def test_compare_refuses_methods_without_common_scenarios() -> None:
    rows = _rows({("M2", "s1"): [0.5], ("B3", "s2"): [0.4]})
    with pytest.raises(ValueError, match="нет общих сценариев"):
        stats.compare(rows, [("H1", "recall", "M2", "B3")])


def test_spread_pairs_runs_by_cell_and_recovers_sigma_and_tau() -> None:
    rng = np.random.default_rng(0)
    sigma, tau, cells = 0.1, 0.05, 30
    rows = []
    for i in range(40):
        gap = 0.1 + tau * rng.standard_normal()
        for c in range(cells):
            character = 0.3 * (c % 3)  # a character shifts both methods: not noise of the gap
            b = 0.3 + character + 0.05 * rng.standard_normal()
            a = b + gap + sigma * rng.standard_normal()
            for method, value in (("M2", a), ("B3", b)):
                rows.append(
                    {
                        "method": method,
                        "scenario": f"s{i}",
                        "character": f"c{c}",
                        "recall": str(value),
                    }
                )
    got = stats.spread(rows, "recall", "M2", "B3")
    assert got.scenarios == 40 and got.cells_per_scenario == cells
    assert got.sigma == pytest.approx(sigma, rel=0.1)
    assert got.tau == pytest.approx(tau, abs=0.02)


def test_vectorised_exact_p_matches_scipy() -> None:
    rng = np.random.default_rng(3)
    d = rng.standard_normal((20, 12)) + 0.3
    for alternative in ("two-sided", "greater", "less"):
        fast = stats._wilcoxon_p(d, alternative)
        slow = [stats.wilcoxon(list(row), alternative)[1] for row in d]
        assert fast == pytest.approx(slow)


def test_power_is_near_alpha_without_an_effect_and_grows_with_it() -> None:
    null = stats.power(0.0, sigma=0.1, tau=0.05, sims=1000)
    assert null <= 0.08  # exact test: at most alpha, a little noise from simulation
    small = stats.power(0.05, sigma=0.1, tau=0.05, sims=500)
    big = stats.power(0.2, sigma=0.1, tau=0.05, sims=500)
    assert small < big and big > 0.95


def test_min_detectable_gap_shrinks_with_less_noise() -> None:
    noisy = stats.min_detectable(sigma=0.15, tau=0.08, step=0.02)
    quiet = stats.min_detectable(sigma=0.05, tau=0.02, step=0.02)
    assert noisy is not None and quiet is not None and quiet < noisy
    assert stats.min_detectable(sigma=5.0, tau=5.0, sims=100, step=0.25, top=0.5) is None


def test_spread_without_repeats_gives_zero_sigma_not_an_error() -> None:
    got = stats.spread(_rows({("M2", "s1"): [0.5], ("B3", "s1"): [0.4]}), "recall", "M2", "B3")
    assert got.sigma == 0.0 and got.tau == 0.0 and not math.isnan(got.observed_gap_sd)
    assert got.scenarios == 1


def _csv(path: Path, rows: list[dict[str, str]]) -> Path:
    import csv as _csv_mod

    names = [
        "run",
        "scenario",
        "character",
        "method",
        "turns",
        "attempt",
        "recall",
        "fallback_calls",
        "error",
    ]
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = _csv_mod.DictWriter(fh, names)
        writer.writeheader()
        writer.writerows([{n: r.get(n, "") for n in names} for r in rows])
    return path


def test_failed_runs_follow_the_plan(tmp_path: Path) -> None:
    """Plan, section 4 (author 24.12): a provider failure is run once more — left out after the
    first, 0 after the second; a method's failure — 0; not started for the $ limit — left out."""
    base = {"scenario": "s1", "character": "c", "method": "M1", "fallback_calls": "0"}
    path = _csv(
        tmp_path / "r.csv",
        [
            {**base, "run": "ok", "turns": "12", "recall": "0.5"},
            {**base, "run": "method", "turns": "7", "error": "ValidationError: x"},
            {**base, "run": "provider1", "turns": "7", "error": "ModelHTTPError: 503"},
            {**base, "run": "provider2", "turns": "0", "attempt": "2", "error": "TimeoutError: "},
            {**base, "run": "limit", "turns": "0", "error": stats.LIMIT_SPENT + ": $1"},
            {**base, "run": "reserve", "turns": "12", "recall": "0.9", "fallback_calls": "2"},
        ],
    )
    main = stats.select([path])
    assert [r["run"] for r in main.rows] == ["ok", "method", "provider2", "reserve"]
    assert (main.failed_as_zero, main.restart, main.not_started) == (2, 1, 1)
    assert stats.scenario_means(main.rows, "recall")["M1"]["s1"] == pytest.approx(1.4 / 4)
    dropped = stats.select([path], failed="drop", fallback=False)
    assert [r["run"] for r in dropped.rows] == ["ok"] and dropped.fallback_left_out == 1
    assert "с метрикой 0 — 2" in stats.selection_markdown(main)


def test_power_refuses_a_file_where_the_two_methods_share_no_scenario(tmp_path: Path) -> None:
    """A budget summary or a wrong column gives no pairs: the report must not print a difference."""
    from reqgraph_evals.cli import app
    from typer.testing import CliRunner

    table = tmp_path / "budget.csv"
    table.write_text("section,name,k,n,mean\nrecall,M2,12,9,0.4\n", encoding="utf-8")
    result = CliRunner().invoke(app, ["stats", "power", str(table), "--metric", "recall_k12"])
    assert result.exit_code == 2
    assert "нет сценариев" in result.output
