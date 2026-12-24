"""Statistics of a method comparison (T-614): paired tests over scenarios, effects, Holm, power.

The unit of analysis is the scenario: the runs of one scenario (characters, IT levels, repeats)
share the hidden requirements and are not independent, so each method gets one number per
scenario — the mean of its runs there — and two methods are compared on those pairs. With the 12
test scenarios that is 12 pairs.

- the test: Wilcoxon signed-rank on the per-scenario differences (scipy, exact when it can be);
- the effect: the mean and the Hodges-Lehmann estimate of the difference, a bootstrap 95% interval
  over scenarios, and the matched-pairs rank-biserial correlation;
- several hypotheses: Holm's step-down correction of the p-values;
- power, before the matrix: a simulation with the spread measured on the dev matrices — the noise
  of the gap between two methods in one paired cell (sigma) and how much that gap changes from one
  scenario to another (tau).

Which metric, which pairs, one- or two-sided and alpha are the analysis plan's choice
(`evals/validity/analysis-plan.md`), not this module's."""

import csv
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

import numpy as np
import numpy.typing as npt
from scipy import stats as sps

Alternative = Literal["two-sided", "greater", "less"]
CELL = ("scenario", "character", "it_level")  # one run of a method per cell and repeat


LIMIT_SPENT = "лимит $ запуска исчерпан"  # harness.LIMIT_SPENT: not started, not a result
FAILED = "_failed"  # marks a run that failed after the interview began: its metrics count as 0


@dataclass(frozen=True)
class Selection:
    """Which runs of the files enter the analysis, and why the rest did not (plan, section 4)."""

    rows: list[dict[str, str]]
    failed_as_zero: int  # the method failed, or the provider failed twice: metric 0
    restart: int  # the provider failed once: to be run again (--resume), left out until then
    not_started: int  # the launch's $ limit was spent
    fallback_left_out: int  # a reserve model answered and the analysis runs without such runs


def select(
    paths: Iterable[Path], *, failed: Literal["zero", "drop"] = "zero", fallback: bool = True
) -> Selection:
    """Runs of one or more results-*.csv by the rule of the analysis plan (author, 24.12):
    - a provider failure (HTTP, connection, timeout) is run once more: after the first one the run
      is left out and waits for the restart; after the second it counts with its metrics at 0;
    - any other failure is the method's: metrics at 0;
    - ``failed="drop"`` leaves every failed run out instead (the sensitivity check);
    - a run not started because of the $ limit is left out;
    - ``fallback=False`` leaves out runs where a reserve model answered (ADR-017, sensitivity)."""
    from reqgraph_evals.metrics.harness import provider_failure

    rows: list[dict[str, str]] = []
    zero = restart = not_started = reserve = 0
    for path in paths:
        with path.open(encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                error = r.get("error") or ""
                if error.startswith(LIMIT_SPENT):
                    not_started += 1
                    continue
                if not fallback and int(r.get("fallback_calls") or 0) > 0:
                    reserve += 1
                    continue
                if error:
                    if provider_failure(error) and int(r.get("attempt") or 1) < 2:
                        restart += 1
                        continue
                    if failed == "drop":
                        continue
                    zero += 1
                    r = {**r, FAILED: "1"}
                rows.append(r)
    return Selection(rows, zero, restart, not_started, reserve)


def read_rows(paths: Iterable[Path]) -> list[dict[str, str]]:
    """Runs of the files by the plan's main rule (see `select`)."""
    return select(paths).rows


def _value(row: Mapping[str, str], metric: str) -> float | None:
    if row.get(FAILED):
        return 0.0
    text = row.get(metric, "")
    return float(text) if text not in ("", None) else None


def scenario_means(rows: Iterable[Mapping[str, str]], metric: str) -> dict[str, dict[str, float]]:
    """method -> scenario -> the mean of the metric over the method's runs in that scenario."""
    acc: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        value = _value(r, metric)
        if value is not None:
            acc[r["method"]][r["scenario"]].append(value)
    return {m: {s: float(np.mean(v)) for s, v in sc.items()} for m, sc in acc.items()}


def differences(means: Mapping[str, Mapping[str, float]], a: str, b: str) -> dict[str, float]:
    """a - b by scenario, only for the scenarios where both methods have runs."""
    common = sorted(set(means.get(a, {})) & set(means.get(b, {})))
    return {s: means[a][s] - means[b][s] for s in common}


def hodges_lehmann(diffs: Sequence[float]) -> float:
    """The median of the Walsh averages: the paired location estimate that goes with Wilcoxon."""
    d = np.asarray(diffs, dtype=float)
    i, j = np.triu_indices(len(d))
    return float(np.median((d[i] + d[j]) / 2))


def rank_biserial(diffs: Sequence[float]) -> float:
    """Matched-pairs rank-biserial r = (W+ - W-) / (W+ + W-), from -1 to 1; zeros left out."""
    d = np.asarray([x for x in diffs if x != 0], dtype=float)
    if not len(d):
        return 0.0
    ranks = sps.rankdata(np.abs(d))
    plus, minus = float(ranks[d > 0].sum()), float(ranks[d < 0].sum())
    return (plus - minus) / (plus + minus)


def bootstrap_ci(
    diffs: Sequence[float], *, seed: int = 42, n: int = 10_000, level: float = 0.95
) -> tuple[float, float]:
    """Percentile interval of the mean difference, resampling scenarios."""
    d = np.asarray(diffs, dtype=float)
    rng = np.random.default_rng(seed)
    means = d[rng.integers(0, len(d), size=(n, len(d)))].mean(axis=1)
    tail = (1 - level) / 2 * 100
    low, high = np.percentile(means, [tail, 100 - tail])
    return float(low), float(high)


def wilcoxon(diffs: Sequence[float], alternative: Alternative = "two-sided") -> tuple[float, float]:
    """Statistic and p of the signed-rank test. Zero differences are dropped (zero_method «wilcox»);
    all zeros give p = 1."""
    d = [x for x in diffs if x != 0]
    if not d:
        return 0.0, 1.0
    res = sps.wilcoxon(d, alternative=alternative, zero_method="wilcox")
    return float(res.statistic), float(res.pvalue)


def holm(pvalues: Mapping[str, float]) -> dict[str, float]:
    """Holm's adjusted p-values: the k-th smallest times (m - k + 1), kept monotone, at most 1."""
    order = sorted(pvalues, key=lambda key: pvalues[key])
    m, running, out = len(order), 0.0, {}
    for k, key in enumerate(order):
        running = max(running, min(1.0, (m - k) * pvalues[key]))
        out[key] = running
    return out


@dataclass(frozen=True)
class Comparison:
    hypothesis: str
    metric: str
    a: str
    b: str
    alternative: str
    scenarios: int
    mean_a: float
    mean_b: float
    mean_diff: float
    ci_low: float
    ci_high: float
    hodges_lehmann: float
    rank_biserial: float
    wins: int  # scenarios where a > b
    losses: int
    statistic: float
    p: float
    p_holm: float


def compare(
    rows: Sequence[Mapping[str, str]],
    plan: Sequence[tuple[str, str, str, str]],
    *,
    alternative: Alternative = "two-sided",
    seed: int = 42,
) -> list[Comparison]:
    """plan: (hypothesis, metric, a, b) rows. Holm runs over every row of the plan together."""
    raw = []
    for hypothesis, metric, a, b in plan:
        means = scenario_means(rows, metric)
        diff = differences(means, a, b)
        d = list(diff.values())
        if not d:
            raise ValueError(f"{hypothesis}: нет общих сценариев у {a} и {b} по {metric}")
        low, high = bootstrap_ci(d, seed=seed)
        stat, p = wilcoxon(d, alternative)
        raw.append(
            dict(
                hypothesis=hypothesis,
                metric=metric,
                a=a,
                b=b,
                alternative=alternative,
                scenarios=len(d),
                mean_a=float(np.mean([means[a][s] for s in diff])),
                mean_b=float(np.mean([means[b][s] for s in diff])),
                mean_diff=float(np.mean(d)),
                ci_low=low,
                ci_high=high,
                hodges_lehmann=hodges_lehmann(d),
                rank_biserial=rank_biserial(d),
                wins=sum(x > 0 for x in d),
                losses=sum(x < 0 for x in d),
                statistic=stat,
                p=p,
            )
        )
    adjusted = holm({str(i): float(r["p"]) for i, r in enumerate(raw)})  # type: ignore[arg-type]
    return [Comparison(**r, p_holm=adjusted[str(i)]) for i, r in enumerate(raw)]  # type: ignore[arg-type]


# --- power -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Spread:
    """Spread of the a − b gap measured on dev runs, in the metric's own units."""

    metric: str
    sigma: float  # sd of the gap of one paired cell (same scenario, character, IT level, repeat)
    tau: float  # sd of the gap across scenarios beyond what sigma explains
    cells_per_scenario: float  # mean paired cells per scenario in the measured matrices
    scenarios: int
    observed_gap_sd: float  # sd of the per-scenario mean gaps


def _cell(row: Mapping[str, str]) -> tuple[str, str, str, str]:
    return (
        row["scenario"],
        row.get("character", ""),
        row.get("it_level", "3"),
        row.get("repeat", "1"),
    )


def spread(rows: Sequence[Mapping[str, str]], metric: str, a: str, b: str) -> Spread:
    """Runs of a and b are paired by cell, so the character and the IT level, which both methods
    meet in every scenario, do not count as noise. sigma — the pooled sd of the cell gaps inside a
    scenario; tau from var(scenario gap) = tau² + sigma² / cells.

    With 3 dev scenarios tau is a rough number: the plan should show power for several taus."""
    by: dict[str, dict[tuple[str, str, str, str], float]] = {a: {}, b: {}}
    for r in rows:
        value = _value(r, metric)
        if value is not None and r["method"] in by:
            by[r["method"]][_cell(r)] = value
    gaps: dict[str, list[float]] = defaultdict(list)
    for cell in sorted(set(by[a]) & set(by[b])):
        gaps[cell[0]].append(by[a][cell] - by[b][cell])
    ss = sum(float(np.sum((np.asarray(v) - np.mean(v)) ** 2)) for v in gaps.values())
    dof = sum(len(v) - 1 for v in gaps.values())
    sigma = math.sqrt(ss / dof) if dof > 0 else 0.0
    means = [float(np.mean(v)) for v in gaps.values()]
    cells = float(np.mean([len(v) for v in gaps.values()])) if gaps else 0.0
    gap_sd = float(np.std(means, ddof=1)) if len(means) > 1 else 0.0
    tau = math.sqrt(max(0.0, gap_sd**2 - (sigma**2 / cells if cells else 0.0)))
    return Spread(metric, sigma, tau, cells, len(gaps), gap_sd)


def _null_upper(n: int) -> npt.NDArray[np.float64]:
    """P(W+ >= w) for w = 0..n(n+1)/2 under H0, exact (counts of sign patterns)."""
    top = n * (n + 1) // 2
    counts = np.zeros(top + 1)
    counts[0] = 1
    for rank in range(1, n + 1):
        counts[rank:] = counts[rank:] + counts[:-rank].copy()
    upper: npt.NDArray[np.float64] = np.cumsum(counts[::-1])[::-1] / 2**n
    return upper


def _wilcoxon_p(d: npt.NDArray[np.float64], alternative: Alternative) -> npt.NDArray[np.float64]:
    """Exact p for each row of d (sims × scenarios) without ties or zeros, as scipy gives it."""
    n = d.shape[1]
    ranks = np.argsort(np.argsort(np.abs(d), axis=1), axis=1) + 1
    plus = np.where(d > 0, ranks, 0).sum(axis=1)
    upper = _null_upper(n)
    top = n * (n + 1) // 2
    greater: npt.NDArray[np.float64] = upper[plus]
    less: npt.NDArray[np.float64] = upper[top - plus]
    if alternative == "greater":
        return greater
    if alternative == "less":
        return less
    both: npt.NDArray[np.float64] = np.minimum(1.0, 2 * np.minimum(greater, less))
    return both


def power(
    delta: float,
    *,
    sigma: float,
    tau: float,
    scenarios: int = 12,
    runs: int = 3,
    alpha: float = 0.05,
    alternative: Alternative = "two-sided",
    sims: int = 2000,
    seed: int = 42,
) -> float:
    """Share of simulated matrices where Wilcoxon on scenario means rejects at alpha.

    Gap of scenario s: delta + tau·z_s + sigma·e_s / sqrt(runs), `runs` paired cells per scenario.
    Normal noise is an approximation: recall is a share, bounded by 0 and 1."""
    rng = np.random.default_rng(seed)
    sd = math.sqrt(tau**2 + sigma**2 / runs)
    d = delta + sd * rng.standard_normal((sims, scenarios))
    return float(np.mean(_wilcoxon_p(d, alternative) < alpha))


def min_detectable(
    *,
    sigma: float,
    tau: float,
    target: float = 0.8,
    scenarios: int = 12,
    runs: int = 3,
    alpha: float = 0.05,
    alternative: Alternative = "two-sided",
    sims: int = 4000,
    step: float = 0.01,
    top: float = 0.5,
    seed: int = 42,
) -> float | None:
    """The smallest gap (on a grid of `step`) with power ≥ target; None if not reached by `top`."""
    for i in range(1, round(top / step) + 1):
        delta = i * step
        got = power(
            delta,
            sigma=sigma,
            tau=tau,
            scenarios=scenarios,
            runs=runs,
            alpha=alpha,
            alternative=alternative,
            sims=sims,
            seed=seed,
        )
        if got >= target:
            return round(delta, 4)
    return None


def as_rows(items: Iterable[object]) -> list[dict[str, object]]:
    return [asdict(x) for x in items]  # type: ignore[call-overload]


def write(rows: Sequence[Mapping[str, object]], path: Path) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def markdown(comparisons: Sequence[Comparison]) -> str:
    lines = [
        "# Сравнение методов по сценариям (T-614)",
        "",
        "Единица анализа — сценарий: у каждого метода одно число на сценарий "
        "(среднее его прогонов). "
        "Тест — Wilcoxon по парам сценариев; p после Холма — по всем строкам таблицы вместе. "
        "Разница — a − b; интервал — бутстреп 95% по сценариям; r — ранговая бисериальная.",
        "",
        "| Гипотеза | Метрика | a − b | Сценариев | a | b | Разница [95%] | HL | r | a>b / a<b "
        "| p | p (Холм) |",
        "|---" * 12 + "|",
    ]
    for c in comparisons:
        lines.append(
            f"| {c.hypothesis} | {c.metric} | {c.a} − {c.b} | {c.scenarios} | {c.mean_a:.3f} "
            f"| {c.mean_b:.3f} | {c.mean_diff:+.3f} [{c.ci_low:+.3f}; {c.ci_high:+.3f}] "
            f"| {c.hodges_lehmann:+.3f} | {c.rank_biserial:+.2f} | {c.wins} / {c.losses} "
            f"| {c.p:.4f} | {c.p_holm:.4f} |"
        )
    return "\n".join(lines) + "\n"


def selection_markdown(chosen: Selection, *, failed: str = "zero") -> str:
    zero = (
        f"упали (сбой метода или второй сбой провайдера) и вошли с метрикой 0 — "
        f"{chosen.failed_as_zero}"
        if failed == "zero"
        else "упавшие не вошли (проверка устойчивости)"
    )
    return (
        f"\nПрогонов в анализе: {len(chosen.rows)}; {zero}; первый сбой провайдера, ждут "
        f"перезапуска — {chosen.restart}; не начаты из-за лимита $ — {chosen.not_started}; без "
        f"прогонов с запасной моделью — {chosen.fallback_left_out}.\n"
    )
