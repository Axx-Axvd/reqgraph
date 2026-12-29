"""Recall corrected for the judge's errors (T-608 protocol, decision of the author 27.12.2026).

The judge failed the T-608 rule (B3 κ 0.58 < 0.6), so recall in S6 is reported with the
Rogan–Gladen correction: with the judge's sensitivity Se (a match the author marked «full» the
judge also marks «full») and specificity Sp («not full» kept as «not full») measured on the
author's labels,

    recall_corrected = (recall + Sp − 1) / (Se + Sp − 1), clipped to [0, 1].

- the main number uses one Se and Sp over all labels;
- the robustness check uses each method's own Se and Sp (its labels only);
- the raw recall is shown next to both;
- the interval resamples both the paired cases (runs) and the labels, so the uncertainty of Se and
  Sp is in it.

Se and Sp are not constants of the code: they come from the labels and the key of the judge check,
so a new judge (T-610) or a new choice of candidates gives new rates without a code change. Each
run's recall is corrected on its own, then averaged; a failed run counts as 0 before the correction
(analysis plan, section 4)."""

import csv
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt

from reqgraph_evals.metrics.stats import FAILED

CASE = ("scenario", "character", "it_level", "repeat")  # the same case of two methods


@dataclass(frozen=True)
class Label:
    method: str
    human: bool  # the author: «full»
    judge: bool  # the judge: «full»


@dataclass(frozen=True)
class Rates:
    tp: int
    fn: int
    tn: int
    fp: int

    @property
    def sensitivity(self) -> float:
        return self.tp / (self.tp + self.fn)

    @property
    def specificity(self) -> float:
        return self.tn / (self.tn + self.fp)


def read_labels(labels: Path, key: Path) -> list[Label]:
    """The author's labels (`code,level`) joined with the judge check key (`code,method,judge`)."""
    with key.open(encoding="utf-8") as fh:
        judged = {r["code"]: r for r in csv.DictReader(fh)}
    with labels.open(encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("level")]
    return [
        Label(
            judged[r["code"]]["method"],
            human=r["level"] == "full",
            judge=judged[r["code"]]["judge"] == "full",
        )
        for r in rows
    ]


def rates(items: Iterable[Label], method: str | None = None) -> Rates:
    chosen = [x for x in items if method is None or x.method == method]
    return Rates(
        tp=sum(x.human and x.judge for x in chosen),
        fn=sum(x.human and not x.judge for x in chosen),
        tn=sum(not x.human and not x.judge for x in chosen),
        fp=sum(not x.human and x.judge for x in chosen),
    )


def _correct(p: npt.ArrayLike, se: npt.ArrayLike, sp: npt.ArrayLike) -> npt.NDArray[np.float64]:
    out: npt.NDArray[np.float64] = np.clip(
        (np.asarray(p) + sp - 1) / (np.asarray(se) + sp - 1), 0.0, 1.0
    )
    return out


def corrected(p: float, r: Rates) -> float:
    if r.sensitivity + r.specificity <= 1:
        raise ValueError("судья не лучше случайного (Se + Sp ≤ 1): поправка невозможна")
    return float(_correct(p, r.sensitivity, r.specificity))


@dataclass(frozen=True)
class Corrected:
    metric: str
    a: str
    b: str
    cases: int
    raw_a: float
    raw_b: float
    raw_diff: float
    corrected_a: float
    corrected_b: float
    diff: float  # one Se and Sp over all labels: the main number
    ci_low: float
    ci_high: float
    by_method_diff: float | None  # each method's own Se and Sp: the robustness check
    by_method_low: float | None
    by_method_high: float | None


def _value(row: Mapping[str, str], metric: str) -> float | None:
    if row.get(FAILED):
        return 0.0
    text = row.get(metric, "")
    return float(text) if text else None


def _pairs(
    rows: Iterable[Mapping[str, str]], metric: str, a: str, b: str
) -> list[tuple[float, float]]:
    found: dict[str, dict[tuple[str, ...], float]] = {a: {}, b: {}}
    for r in rows:
        value = _value(r, metric)
        if r["method"] in found and value is not None:
            found[r["method"]][tuple(r.get(c, "") for c in CASE)] = value
    return [(found[a][c], found[b][c]) for c in sorted(set(found[a]) & set(found[b]))]


def _boot_rates(
    items: Sequence[Label], rng: np.random.Generator, n: int
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """Se and Sp of n resamples of the labels (the same number of labels each time)."""
    human = np.array([x.human for x in items])
    judge = np.array([x.judge for x in items])
    idx = rng.integers(0, len(items), size=(n, len(items)))
    h, j = human[idx], judge[idx]
    with np.errstate(invalid="ignore", divide="ignore"):
        se = (h & j).sum(1) / h.sum(1)
        sp = (~h & ~j).sum(1) / (~h).sum(1)
    return se, sp


def _interval(values: npt.NDArray[np.float64], level: float = 0.95) -> tuple[float, float]:
    ok = values[np.isfinite(values)]
    tail = (1 - level) / 2 * 100
    low, high = np.percentile(ok, [tail, 100 - tail])
    return float(low), float(high)


def compare(
    rows: Sequence[Mapping[str, str]],
    items: Sequence[Label],
    metric: str,
    a: str,
    b: str,
    *,
    seed: int = 42,
    n: int = 10_000,
) -> Corrected:
    """a − b of the raw and the corrected recall over the cases both methods have."""
    pairs = _pairs(rows, metric, a, b)
    if not pairs:
        raise ValueError(f"нет общих случаев у {a} и {b} по {metric}")
    pa = np.array([x for x, _ in pairs])
    pb = np.array([y for _, y in pairs])
    whole = rates(items)
    ca = _correct(pa, whole.sensitivity, whole.specificity)
    cb = _correct(pb, whole.sensitivity, whole.specificity)
    rng = np.random.default_rng(seed)
    cases = rng.integers(0, len(pairs), size=(n, len(pairs)))
    se, sp = _boot_rates(items, rng, n)
    with np.errstate(invalid="ignore", divide="ignore"):
        youden_ok = se + sp > 1
        boot = (
            _correct(pa[cases], se[:, None], sp[:, None])
            - _correct(pb[cases], se[:, None], sp[:, None])
        ).mean(1)
    low, high = _interval(np.where(youden_ok, boot, np.nan))

    own = {m: [x for x in items if x.method == m] for m in (a, b)}
    by_diff = by_low = by_high = None
    if own[a] and own[b]:
        ra, rb = rates(own[a]), rates(own[b])
        by_diff = float(
            (
                _correct(pa, ra.sensitivity, ra.specificity)
                - _correct(pb, rb.sensitivity, rb.specificity)
            ).mean()
        )
        sea, spa = _boot_rates(own[a], rng, n)
        seb, spb = _boot_rates(own[b], rng, n)
        with np.errstate(invalid="ignore", divide="ignore"):
            ok = (sea + spa > 1) & (seb + spb > 1)
            boot_m = (
                _correct(pa[cases], sea[:, None], spa[:, None])
                - _correct(pb[cases], seb[:, None], spb[:, None])
            ).mean(1)
        by_low, by_high = _interval(np.where(ok, boot_m, np.nan))
    return Corrected(
        metric=metric,
        a=a,
        b=b,
        cases=len(pairs),
        raw_a=float(pa.mean()),
        raw_b=float(pb.mean()),
        raw_diff=float((pa - pb).mean()),
        corrected_a=float(ca.mean()),
        corrected_b=float(cb.mean()),
        diff=float((ca - cb).mean()),
        ci_low=low,
        ci_high=high,
        by_method_diff=by_diff,
        by_method_low=by_low,
        by_method_high=by_high,
    )


def _pp(x: float | None) -> str:
    return "—" if x is None else f"{100 * x:+.1f}"


def markdown(
    results: Sequence[tuple[str, Corrected]], items: Sequence[Label], *, source: str, labels: str
) -> str:
    whole = rates(items)
    lines = [
        "# recall с поправкой на ошибку судьи (Роган — Гладен; T-608, T-614)",
        "",
        f"Источник: {source}. Метки: {labels} (автор, «полностью» против остального) "
        "и ключ проверки судьи.",
        "recall_испр = (recall + Sp − 1) / (Se + Sp − 1), в [0, 1], у каждого прогона; "
        "упавший прогон — 0 до поправки.",
        "Интервал 95% — бутстреп: заново выбираются и случаи (пары прогонов), и метки "
        "(10 000, seed 42).",
        "",
        "| Метки | n | Se | Sp |",
        "|---|---|---|---|",
        f"| все | {whole.tp + whole.fn + whole.tn + whole.fp} "
        f"| {whole.sensitivity:.3f} ({whole.tp}/{whole.tp + whole.fn}) "
        f"| {whole.specificity:.3f} ({whole.tn}/{whole.tn + whole.fp}) |",
    ]
    for m in sorted({x.method for x in items}):
        r = rates(items, m)
        lines.append(
            f"| {m} | {r.tp + r.fn + r.tn + r.fp} | {r.sensitivity:.3f} | {r.specificity:.3f} |"
        )
    lines += [
        "",
        "Разницы в п. п.; «по методам» — проверка устойчивости, не основной результат.",
        "",
        "| Гипотеза | Метрика | Разница | Случаев | Сырая | С поправкой | 95% | По методам | 95% |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for name, c in results:
        by_ci = (
            "—" if c.by_method_low is None else f"{_pp(c.by_method_low)}…{_pp(c.by_method_high)}"
        )
        lines.append(
            f"| {name} | {c.metric} | {c.a} − {c.b} | {c.cases} | {_pp(c.raw_diff)} "
            f"| {_pp(c.diff)} "
            f"| {_pp(c.ci_low)}…{_pp(c.ci_high)} | {_pp(c.by_method_diff)} | {by_ci} |"
        )
    return "\n".join(lines) + "\n"
