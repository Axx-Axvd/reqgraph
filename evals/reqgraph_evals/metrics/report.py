"""The S6 report (T-605): the confirmatory tests of the analysis plan, the descriptive tables and
the charts of one matrix, as one JSON file for the /eval page and a Markdown report for the text.

Everything is computed from results-*.csv by the rules of `evals/validity/analysis-plan.md`:
which runs enter (section 4, `stats.select`), the unit of analysis (the scenario, section 1), the
family of tests with Holm (section 2) and the descriptive parts (section 3). The plan is the
author's; this module only carries it out, so a change of the plan is a change of `PLAN` here.

A matrix of dev scenarios is a check of the tool, not a result: the verdict of every test is then
«dev» and the report says so at the top. Only the 12 test scenarios of S6 give verdicts."""

from __future__ import annotations

import dataclasses
import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import numpy as np

from reqgraph_evals.metrics import stats
from reqgraph_evals.metrics.context import shared_from_results

VERSION = 1  # the format of the JSON file the /eval page reads; a change of fields = a new version
# plan 9 (items 2, 3, 4, 7, 8): limitations that do not depend on the data; the other items are
# written from the inputs next to them (judge, pilot, 4a, retractions, T-607, ablations)
LIMITS = (
    "Общая таксономия эталона, M2 и симулятора (план, 4в): часть выигрыша M2 по recall может быть "
    "заложена устройством оценки; выводы H1 — «на эталонах, размеченных по 9 областям».",
    "Поправка судьи (план, 4б): Se и Sp измерены при 3 кандидатах и перенесены на 10 без проверки.",
    "Судья и симулятор — одна модель (Qwen) от разных провайдеров Polza (план, 4г); модель другой "
    "семьи не прошла T-610; кто ответил — колонка `upstreams`.",
    "`grounded` = 100% по построению и выдумки не ловит; обоснованность по смыслу не измерена "
    "(план, 2).",
    "Один прогон на случай: разброс одного случая не измерен; мощность оценена по 3 dev-сценариям "
    "(план, 0 и 5).",
)
ALPHA = 0.05  # the family's level (plan, section 2)
# (hypothesis, metric, a, b, what it says): the confirmatory family, Holm over all rows together
PLAN: tuple[tuple[str, str, str, str, str], ...] = (
    ("H1a", "recall_k12", "M2", "B3", "покрытие помогает при равном числе вопросов"),
    ("H1b", "recall_k30", "M2", "M1", "покрытие помогает на полном интервью"),
    ("H2a", "validity", "M1", "B2", "ремонт повышает долю корректных моделей"),
    ("H2b", "soundness", "M1", "B2", "ремонт повышает долю корректных моделей"),
    ("H3", "trace_coverage", "M1", "B2", "трассировка снимает рассогласование"),
)
METHODS = ("M2", "M1", "B1", "B2", "B3", "A1", "A2", "A3")
ABLATIONS = ("A1", "A2", "A3")
KS = (6, 12, 20, 30, 40)
# the descriptive table (plan, section 3): column of results.csv -> its name in the report
DESCRIPTIVE = {
    "recall": "recall",
    "recall_k12": "recall после 12",
    "recall_k30": "recall после 30",
    "grounded": "обоснованность",  # T-611; 100% by construction (prompt and TRC-006)
    # T-611, option B (author 29.12): beside recall, descriptive, from the columns of results.csv
    "assumption_share": "допущений",
    "brief_share": "только из брифа",
    "per_matched": "требований на найденное",
    "validity": "validity",
    "soundness": "soundness",
    "trace_coverage": "trace coverage",
    "orphan_rate": "сироты",
    "ambiguity": "неоднозначность",
    "turns": "вопросов",
    "cost_usd": "$ за прогон",
    "minutes": "минут",
}
LOWER_BETTER = {"orphan_rate", "ambiguity"}
DERIVED = {"assumption_share", "brief_share", "per_matched"}  # not scores: a failed run has none
# T-611: an integrity check, not a score — a failed run has no graph to check, so none
NO_SCORE = DERIVED | {"grounded"}
NOT_ZEROED = LOWER_BETTER | NO_SCORE | {"turns", "cost_usd", "minutes"}
Verdict = Literal["dev", "подтверждена", "обратный эффект", "не обнаружено"]


def is_dev(rows: Sequence[Mapping[str, str]]) -> bool:
    """Any run outside the test scenarios makes the whole matrix a dev one."""
    return not rows or any(not r["scenario"].startswith("test-") for r in rows)


def verdict(c: stats.Comparison, *, dev: bool, alpha: float = ALPHA) -> Verdict:
    """Two-sided test (author, 24.12): significant with a > b confirms, with a < b is the
    opposite effect; otherwise the effect is «not detected», which is not «equal» (plan, 5). The
    direction is the sign of the Hodges-Lehmann estimate, the one that goes with the rank test
    (author, 29.12): one odd scenario can turn the mean but hardly moves it."""
    if dev:
        return "dev"
    if c.p_holm < alpha and c.hodges_lehmann > 0:
        return "подтверждена"
    if c.p_holm < alpha and c.hodges_lehmann < 0:
        return "обратный эффект"
    return "не обнаружено"


def _plan_rows(rows: Sequence[Mapping[str, str]]) -> list[tuple[str, str, str, str]]:
    """The rows of the plan the matrix can test: both methods have runs with the metric."""
    out = []
    for h, metric, a, b, _ in PLAN:
        means = stats.scenario_means(rows, metric)
        if stats.differences(means, a, b):
            out.append((h, metric, a, b))
    return out


def _clean(value: float) -> float | None:
    return None if math.isnan(value) else float(f"{value:.6g}")  # p can be tiny


def _comparisons(
    rows: Sequence[Mapping[str, str]], plan: Sequence[tuple[str, str, str, str]], *, dev: bool
) -> list[dict[str, Any]]:
    if not plan:
        return []
    says = {h: s for h, _, _, _, s in PLAN}
    tested = stats.compare(rows, plan)
    # Holm runs over the whole family of the plan: a row the files cannot test counts as p = 1,
    # so a missing method never makes the correction milder than the plan's (section 2)
    family = {h: 1.0 for h, *_ in PLAN} | {c.hypothesis: c.p for c in tested}
    adjusted = stats.holm(family)
    out = []
    for c in tested:
        c = dataclasses.replace(c, p_holm=adjusted[c.hypothesis])
        item = {k: (_clean(v) if isinstance(v, float) else v) for k, v in vars(c).items()}
        out.append({**item, "says": says[c.hypothesis], "verdict": verdict(c, dev=dev)})
    return out


def _mean(values: Sequence[float]) -> float | None:
    """Mean of the values that are numbers; NaN would break the JSON of the page."""
    clean = [v for v in values if not math.isnan(v)]
    return round(float(np.mean(clean)), 6) if clean else None


def _value(r: Mapping[str, str], metric: str) -> float | None:
    """The metric of one run. A failed run counts as 0 where more is better (plan, section 4); where
    less is better (orphans, ambiguity) a 0 would flatter it, and for turns and cost it is not a
    score, so there the run's own value stays, or none if it has none."""
    if r.get(stats.FAILED) and metric not in NOT_ZEROED:
        return 0.0
    if r.get(stats.FAILED) and metric in LOWER_BETTER | NO_SCORE:
        return None
    if metric in DERIVED:
        return _derived(r, metric)
    text = r.get(metric, "")
    return float(text) if text not in ("", None) else None


def _derived(r: Mapping[str, str], metric: str) -> float | None:
    """The descriptive ratios of T-611 from the columns of one run; none where a column is empty
    or the denominator is 0."""

    def num(key: str) -> float | None:
        text = r.get(key, "")
        return float(text) if text not in ("", None) else None

    total, assumed, brief, matched = (
        num(k) for k in ("requirements", "assumptions", "from_brief", "matched")
    )
    if metric == "assumption_share":
        part, whole = assumed, total
    elif metric == "brief_share":
        part = brief
        whole = None if total is None or assumed is None else total - assumed
    else:
        part, whole = total, matched
    return part / whole if part is not None and whole else None


def _pooled(rows: Sequence[Mapping[str, str]], metric: str) -> float | None:
    """A ratio of T-611 over all the runs of a method: the sums of its parts, so a run with
    one requirement found does not weigh as much as a run with forty."""
    totals = {
        k: sum(float(r[k]) for r in rows if r.get(k) not in ("", None))
        for k in ("requirements", "assumptions", "from_brief", "matched")
    }
    if any(not r.get(k) for r in rows for k in ("assumptions", "from_brief")):
        return (
            None if metric != "per_matched" else _ratio(totals["requirements"], totals["matched"])
        )
    whole = {
        "assumption_share": totals["requirements"],
        "brief_share": totals["requirements"] - totals["assumptions"],
        "per_matched": totals["matched"],
    }[metric]
    part = {
        "assumption_share": totals["assumptions"],
        "brief_share": totals["from_brief"],
        "per_matched": totals["requirements"],
    }[metric]
    return _ratio(part, whole)


def _ratio(part: float, whole: float) -> float | None:
    return round(part / whole, 6) if whole else None


def with_grounded(
    rows: Sequence[Mapping[str, str]], grounded: Sequence[Mapping[str, str]]
) -> list[dict[str, str]]:
    """Runs scored before T-611 with the columns of `reqgraph-evals grounded` (grounded-*.csv),
    by the run's name; a value results.csv already has is kept."""
    by_run = {g["run"]: g for g in grounded}
    keys = ("grounded", "assumptions", "from_brief")
    out = []
    for r in rows:
        extra = by_run.get(r["run"], {})
        out.append({**r, **{k: extra[k] for k in keys if not r.get(k) and extra.get(k)}})
    return out


def _order(methods: Sequence[str]) -> list[str]:
    known = [m for m in METHODS if m in methods]
    return known + sorted(m for m in methods if m not in METHODS)


def descriptive(rows: Sequence[Mapping[str, str]]) -> list[dict[str, Any]]:
    """Per method: number of runs and the mean of each column that the files have."""
    columns = [
        c
        for c in DESCRIPTIVE
        if any((_derived(r, c) if c in DERIVED else r.get(c)) not in ("", None) for r in rows)
    ]
    out = []
    for m in _order(list(dict.fromkeys(r["method"] for r in rows))):
        mine = [r for r in rows if r["method"] == m]
        item: dict[str, Any] = {"method": m, "runs": len(mine)}
        for c in columns:
            if c in DERIVED:  # pooled over the method's runs, as in grounded-*.md (T-611)
                item[c] = _pooled([r for r in mine if not r.get(stats.FAILED)], c)
            else:
                item[c] = _mean([v for r in mine if (v := _value(r, c)) is not None])
        out.append(item)
    return out


def recall_by_k(rows: Sequence[Mapping[str, str]]) -> dict[str, list[float | None]]:
    """Per method: mean recall after k questions, k = 6 … 40 (plan, section 3; T-612)."""
    out = {}
    for m in _order(list(dict.fromkeys(r["method"] for r in rows))):
        mine = [r for r in rows if r["method"] == m]
        series = [
            _mean([v for r in mine if (v := _value(r, f"recall_k{k}")) is not None]) for k in KS
        ]
        if any(v is not None for v in series):
            out[m] = series
    return out


def by_it_level(rows: Sequence[Mapping[str, str]]) -> dict[str, dict[str, float | None]]:
    """H5, descriptive: mean recall of M2, M1 and B3 by IT level; empty with a single level."""
    levels = sorted({r.get("it_level", "") for r in rows} - {""})
    if len(levels) < 2:
        return {}
    out: dict[str, dict[str, float | None]] = defaultdict(dict)
    for m in ("M2", "M1", "B3"):
        for level in levels:
            mine = [r for r in rows if r["method"] == m and r.get("it_level") == level]
            values = [v for r in mine if (v := _value(r, "recall")) is not None]
            if values:
                out[m][level] = _mean(values)
    return dict(out)


NO_ABLATIONS = (
    "Не запускались (решение автора 30.12, план анализа, раздел 0): вклад отдельных частей системы "
    "(ремонт, TRC-*, Reviewer) внутри M2 не измерен; "
    "вклад ремонта на уровне конвейера — только через H2 (M1 − B2)."
)


def ablations(rows: Sequence[Mapping[str, str]]) -> list[dict[str, Any]]:
    """A1–A3 minus M2 by scenario, with a bootstrap interval and no p (plan, section 3)."""
    out = []
    for a in ABLATIONS:
        for metric in ("recall_k12", "recall_k30"):
            diff = stats.differences(stats.scenario_means(rows, metric), a, "M2")
            if not diff:
                continue
            d = list(diff.values())
            low, high = stats.bootstrap_ci(d)
            out.append(
                {
                    "a": a,
                    "metric": metric,
                    "scenarios": len(d),
                    "mean_diff": _mean(d),
                    "ci_low": round(low, 6),
                    "ci_high": round(high, 6),
                }
            )
    return out


def judge_context(data: Mapping[str, Any]) -> dict[str, Any]:
    """κ of the judge with the author (T-608), from a `judge-check` JSON report."""
    agree = data.get("agree", data)
    judge = agree["judge"]
    return {
        "kappa": judge["kappa"],
        "low": judge["low"],
        "high": judge["high"],
        "n": judge["n"],
        "by_method": {m: v["kappa"] for m, v in agree.get("by_method", {}).items()},
    }


def build(
    paths: Sequence[Path],
    *,
    judge: Mapping[str, Any] | None = None,
    correction: Sequence[Mapping[str, str]] | None = None,
    inputs: Mapping[str, str | list[str]] | None = None,
    grounded: Sequence[Mapping[str, str]] | None = None,
    context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The whole report of one matrix as a JSON-ready dict (`VERSION`); `inputs` — the paths of
    the input files, for the line that rebuilds the report; `context` — what goes next to the
    conclusions (`metrics/context.py`): shared matches, retractions, the T-306 pilot, T-607."""

    def joined(rows: Sequence[Mapping[str, str]]) -> list[dict[str, str]]:
        return with_grounded(rows, grounded) if grounded else [dict(r) for r in rows]

    main = stats.select(paths)
    rows = joined(main.rows)
    dev = is_dev(rows)
    plan = _plan_rows(rows)
    drop = joined(stats.select(paths, failed="drop").rows)
    no_reserve = joined(stats.select(paths, fallback=False).rows)
    first = next(iter(rows), {})
    return {
        "version": VERSION,
        "dev": dev,
        "sources": [_source(p) for p in paths],
        "inputs": dict(inputs or {}),
        "scenarios": len({r["scenario"] for r in rows}),
        "runs": len(rows),
        "package_version": sorted({r.get("package_version", "") for r in rows} - {""}),
        "models": first.get("models", ""),
        "judge_model": first.get("judge_model", ""),
        "alpha": ALPHA,
        "selection": {
            "failed_as_zero": main.failed_as_zero,
            "restart": main.restart,
            "not_started": main.not_started,
            "fallback_runs": sum(int(r.get("fallback_calls") or 0) > 0 for r in rows),
            # edge case of 30.12 (author's decision): the agents stopped on the run budget and
            # ended with a report; such a run enters as it is, the report names how many
            "budget_stopped": _budget_stopped(rows),
        },
        "confirmatory": _comparisons(rows, plan, dev=dev),
        "sensitivity": {
            "failed_dropped": _comparisons(drop, _plan_rows(drop), dev=dev),
            "without_fallback": _comparisons(no_reserve, _plan_rows(no_reserve), dev=dev),
        },
        "correction": [dict(r) for r in correction or []],
        "methods": descriptive(rows),
        "ks": list(KS),
        "recall_by_k": recall_by_k(rows),
        "it_levels": by_it_level(rows),
        "ablations": ablations(rows),
        "judge": judge_context(judge) if judge else None,
        "context": {
            **{k: (context or {}).get(k) for k in ("shared", "retracts", "pilot", "expert")},
            # plan 4a from results.csv itself when the harness wrote it (the final matrix);
            # budget-*.csv only for runs scored before the column existed
            **({"shared": by_results} if (by_results := shared_from_results(rows)) else {}),
            "shared_source": "results"
            if by_results
            else ("budget" if (context or {}).get("shared") else None),
        },
    }


def _budget_stopped(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Runs whose agents stopped on the run budget (`stops` budget@<node>), by method in the
    order of the matrix; a method without such runs is left out."""
    counts: dict[str, int] = {}
    for r in rows:
        if any(s.startswith("budget@") for s in str(r.get("stops") or "").split(";")):
            counts[r["method"]] = counts.get(r["method"], 0) + 1
    order = {m: i for i, m in enumerate(METHODS)}
    return dict(sorted(counts.items(), key=lambda kv: order.get(kv[0], len(order))))


def _source(path: Path) -> str:
    """A results file as the report names it: relative to evals/reports (the final matrix lies in
    its final/ folder), or just the name of a file elsewhere."""
    reports = Path(__file__).resolve().parents[2] / "reports"
    try:
        return path.resolve().relative_to(reports).as_posix()
    except ValueError:
        return path.name


# --- Markdown and SVG --------------------------------------------------------------------------


def _pct(v: Any) -> str:
    return "—" if v in (None, "") else f"{float(v) * 100:.1f}%"


def _pp(v: Any) -> str:
    return "—" if v in (None, "") else f"{float(v) * 100:+.1f}"


def _num(v: Any, digits: int = 2) -> str:
    return "—" if v in (None, "") else f"{float(v):.{digits}f}"


SHARE = {"recall", "recall_k12", "recall_k30", "grounded", "validity", "soundness"}
SHARE |= {"assumption_share", "brief_share"}
SHARE |= {"trace_coverage", "orphan_rate", "ambiguity"}


def markdown(report: Mapping[str, Any], *, name: str) -> str:
    dev = report["dev"]
    lines = [f"# Результаты матрицы {name} (T-605)", ""]
    if dev:
        lines += [
            f"> **dev-данные: {report['scenarios']} dev-сценария, не вывод по H1–H3.** "
            "Это проверка инструмента и заготовка отчёта: гипотезы проверяются только на 12 "
            "test-сценариях S6 (`evals/validity/analysis-plan.md`). p и интервалы ниже — "
            "не результат.",
            "",
        ]
    lines += [
        f"Источник: {', '.join(f'`{s}`' for s in report['sources'])}. Прогонов в анализе: "
        f"{report['runs']}, сценариев: {report['scenarios']}. Пакет: "
        f"{', '.join(report['package_version']) or '—'}; судья: {report['judge_model'] or '—'}.",
        "",
        f"Воспроизвести: `uv run reqgraph-evals stats report "
        f"{' '.join('evals/reports/' + s for s in report['sources'])} --name {name}"
        + "".join(
            f" --{k} {v}"
            for k, vs in report.get("inputs", {}).items()
            for v in (vs if isinstance(vs, list) else [vs])
        )
        + "` (без сети).",
        "",
        "## Подтверждающие сравнения",
        "",
        "Единица — сценарий (среднее прогонов метода в нём); Wilcoxon, двусторонний; поправка "
        f"Холма по всем строкам вместе, уровень {report['alpha']}; разница a − b в п. п. с "
        "бутстрепом 95% по сценариям; HL — оценка Ходжеса — Лемана; r — ранговая бисериальная.",
        "",
        "| Гипотеза | Метрика | a − b | Сценариев | a | b | Разница [95%] | HL | r | a>b / a<b "
        "| p | p (Холм) | Вывод |",
        "|---" * 13 + "|",
    ]
    for c in report["confirmatory"]:
        lines.append(
            f"| {c['hypothesis']} — {c['says']} | {c['metric']} | {c['a']} − {c['b']} "
            f"| {c['scenarios']} | {_pct(c['mean_a'])} | {_pct(c['mean_b'])} "
            f"| {_pp(c['mean_diff'])} [{_pp(c['ci_low'])}; {_pp(c['ci_high'])}] "
            f"| {_pp(c['hodges_lehmann'])} | {_num(c['rank_biserial'])} "
            f"| {c['wins']} / {c['losses']} | {_num(c['p'], 4)} | {_num(c['p_holm'], 4)} "
            f"| {c['verdict']} |"
        )
    tested = {c["hypothesis"] for c in report["confirmatory"]}
    missing = [h for h, *_ in PLAN if h not in tested]
    if missing:
        lines += ["", f"Не проверены — нет обоих методов в файлах: {', '.join(missing)}."]
    sel = report["selection"]
    lines += [
        "",
        f"Упавшие прогоны с метрикой 0: {sel['failed_as_zero']}; ждут перезапуска после первого "
        f"сбоя провайдера: {sel['restart']}; не начаты из-за лимита $: {sel['not_started']}; "
        f"с запасной моделью: {sel['fallback_runs']}.",
        *(
            [
                "Остановлены бюджетом прогона (входят как есть): "
                + ", ".join(f"{m} {n}" for m, n in stopped.items())
                + "."
            ]
            if (stopped := sel.get("budget_stopped"))
            else []
        ),
        "",
        "### Проверка устойчивости (раздел 4 плана)",
        "",
        "| Гипотеза | без упавших: разница, p (Холм) | без запасной модели: разница, p (Холм) |",
        "|---|---|---|",
    ]
    drop = {c["hypothesis"]: c for c in report["sensitivity"]["failed_dropped"]}
    clean = {c["hypothesis"]: c for c in report["sensitivity"]["without_fallback"]}
    for c in report["confirmatory"]:
        h = c["hypothesis"]
        cells = [
            f"{_pp(x[h]['mean_diff'])}, {_num(x[h]['p_holm'], 4)}" if h in x else "—"
            for x in (drop, clean)
        ]
        lines.append(f"| {h} | {cells[0]} | {cells[1]} |")
    if report["correction"]:
        lines += [
            "",
            "### recall с поправкой на ошибку судьи (раздел 4б)",
            "",
            "| Гипотеза | Метрика | сырая разница | с общей поправкой [95%] | по методам [95%] |",
            "|---|---|---|---|---|",
        ]
        for r in report["correction"]:
            lines.append(
                f"| {r.get('hypothesis', '')} | {r.get('metric', '')} | {_pp(r.get('raw_diff'))} "
                f"| {_pp(r.get('diff'))} [{_pp(r.get('ci_low'))}; {_pp(r.get('ci_high'))}] "
                f"| {_pp(r.get('by_method_diff'))} [{_pp(r.get('by_method_low'))}; "
                f"{_pp(r.get('by_method_high'))}] |"
            )
    judge = report["judge"]
    lines += ["", "## Рядом с выводами", ""]
    if judge:
        per = ", ".join(f"{m} {k:.2f}" for m, k in judge["by_method"].items())
        lines.append(
            f"- Судья против разметки автора (T-608): κ «полностью или нет» {judge['kappa']:.3f} "
            f"(95% {judge['low']:.3f}–{judge['high']:.3f}, {judge['n']} эталонов); по методам: "
            f"{per}."
        )
    else:
        lines.append("- Согласие судьи (T-608): файл проверки судьи не передан (`--judge`).")
    lines += _context_lines(report.get("context") or {}, report.get("inputs"))
    lines += [
        "- H2 и H3 считаются проверками, которые цикл ремонта сам чинит: выигрыш M1 почти "
        "предопределён (мера T-613 не прошла правило 27.12); внешняя оценка — T-607, описательно.",
        *(f"- {limit}" for limit in LIMITS),
        "",
        "## Методы (описательно)",
        "",
    ]
    methods = report["methods"]
    cols = [c for c in DESCRIPTIVE if any(c in m for m in methods)]
    lines += [
        "| Метод | Прогонов | " + " | ".join(DESCRIPTIVE[c] for c in cols) + " |",
        "|---" * (len(cols) + 2) + "|",
    ]
    for m in methods:
        cells = [
            _pct(m.get(c)) if c in SHARE else _num(m.get(c), 4 if c == "cost_usd" else 1)
            for c in cols
        ]
        lines.append(f"| {m['method']} | {m['runs']} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## recall после k вопросов",
        "",
        f"![recall после k](s6-{name}-recall-k.svg)",
        "",
        "| Метод | " + " | ".join(f"k = {k}" for k in report["ks"]) + " |",
        "|---" * (len(report["ks"]) + 1) + "|",
    ]
    for m, series in report["recall_by_k"].items():
        lines.append(f"| {m} | " + " | ".join(_pct(v) for v in series) + " |")
    lines += ["", f"![разницы методов](s6-{name}-effects.svg)", ""]
    if report["it_levels"]:
        levels = sorted({lv for v in report["it_levels"].values() for lv in v})
        lines += [
            "## Уровни ИТ (H5, описательно)",
            "",
            "| Метод | " + " | ".join(f"ИТ {lv}" for lv in levels) + " |",
            "|---" * (len(levels) + 1) + "|",
        ]
        for m, v in report["it_levels"].items():
            lines.append(f"| {m} | " + " | ".join(_pct(v.get(lv)) for lv in levels) + " |")
        lines.append("")
    if report["ablations"]:
        lines += [
            "## Абляции (разница с M2, без p)",
            "",
            "| Абляция | Метрика | Сценариев | Разница [95%] |",
            "|---|---|---|---|",
        ]
        for a in report["ablations"]:
            lines.append(
                f"| {a['a']} | {a['metric']} | {a['scenarios']} | {_pp(a['mean_diff'])} "
                f"[{_pp(a['ci_low'])}; {_pp(a['ci_high'])}] |"
            )
        lines.append("")
    else:
        lines += ["## Абляции", "", NO_ABLATIONS, ""]
    return "\n".join(lines).rstrip() + "\n"


EXPERT_POINTS = {
    "trace": "трассировка",
    "impact": "взаимное влияние",
    "complete": "полнота",
    "clear": "однозначность",
}
EXPERT_VERDICT = {"yes": "да", "rework": "после доработки", "no": "нет"}


def _context_lines(ctx: Mapping[str, Any], inputs: Mapping[str, Any] | None = None) -> list[str]:
    """The lines next to the conclusions; each names its file or says that it was not given."""
    lines: list[str] = []
    inputs = inputs or {}
    pilot = ctx.get("pilot")
    if pilot:
        lines.append(
            "- Все выводы — «на симуляторе заказчика»: сессий с людьми T-609 нет (решение автора "
            f"27.12). Пилот T-306 на одном случае ({pilot['case']}, другой профиль моделей, "
            f"{pilot['human_turns']:.0f} и {pilot['sim_turns']:.0f} вопросов): recall с человеком "
            f"{_pct(pilot['human_recall'])}, с симулятором {_pct(pilot['sim_recall'])}; "
            f"с частичными {_pct(pilot['human_partial'])} и {_pct(pilot['sim_partial'])} "
            f"(`{'`, `'.join(pilot['sources'])}`)."
        )
    else:
        lines.append(
            "- Все выводы — «на симуляторе заказчика»; файлы пилота T-306 не переданы (`--pilot`)."
        )
    shared = ctx.get("shared")
    where = (
        "колонка `matched_shared` результатов"
        if ctx.get("shared_source") == "results"
        else "по `budget-*.csv`"
    )
    if shared:
        per = "; ".join(
            f"{m} {shared[m]['shared']} из {shared[m]['matched']} ({_pct(shared[m]['share'])})"
            for m in _order(list(shared))
        )
        lines.append(
            "- Найденный узел засчитан нескольким эталонам (раздел 4а, совпадения «полностью» "
            f"вне брифа; {where}): {per}. recall такого метода может быть завышен."
        )
    elif "budget" in inputs:
        lines.append(
            "- Засчёт одного узла нескольким эталонам (4а): в файле `--budget` нет строк засчёта "
            "(`budget --exact` пропускает запечатанные test-эталоны)."
        )
    else:
        lines.append("- Засчёт одного узла нескольким эталонам (4а): `--budget` не передан.")
    back = ctx.get("retracts")
    if back:
        per = "; ".join(
            f"{m} {back[m]['with_retract']} из {back[m]['runs']}" for m in _order(list(back))
        )
        lines.append(
            "- Симулятор отрицает свои прежние слова (список выражений приложения В SRS), "
            f"прогонов с такой репликой: {per}."
        )
    elif "retracts" in inputs:
        lines.append("- Отрицания симулятора: в файле `--retracts` нет прогонов.")
    else:
        lines.append("- Отрицания симулятора: `--retracts` не передан.")
    expert = ctx.get("expert")
    if expert:
        scores = ", ".join(
            f"{EXPERT_POINTS.get(k, k)} {v} из 2" for k, v in expert["scores"].items()
        )
        r = expert["remarks"]
        lines.append(
            f"- Рядом с H2 и H3 — T-607, один специалист, пакет одного случая dev-прогона 24.12: "
            f"{scores}; замечаний "
            f"критичных {r['critical']}, существенных {r['major']}, мелких {r['minor']}; итог — "
            f"{EXPERT_VERDICT.get(expert['verdict'], expert['verdict'])} (`{expert['source']}`)."
        )
    else:
        lines.append("- T-607: форма специалиста не передана (`--expert`).")
    return lines


def recall_chart(report: Mapping[str, Any]) -> str:
    from reqgraph_evals.metrics.budget import line_svg

    # line_svg draws every k: a missing value would read as a real 0, so such a method is left out
    series = {m: s for m, s in report["recall_by_k"].items() if all(v is not None for v in s)}
    title = "recall после k вопросов" + (" — dev, не вывод" if report["dev"] else "")
    return line_svg(series, report["ks"], title=title)


def effects_chart(report: Mapping[str, Any]) -> str:
    """A forest plot: a − b of each confirmatory comparison with its 95% interval, in p. p."""
    items = report["confirmatory"]
    w, left, right, top, row = 640, 170, 30, 50, 34
    h = top + row * max(len(items), 1) + 50
    pw = w - left - right
    bound = max([1.0] + [abs(c[k]) * 100 for c in items for k in ("ci_low", "ci_high")])
    bound = math.ceil(bound / 10) * 10

    def x(v: float) -> float:
        return left + (v * 100 + bound) / (2 * bound) * pw

    title = "Разница методов a − b, п. п., 95% бутстреп" + (" — dev" if report["dev"] else "")
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" font-family="sans-serif" font-size="12">',
        f'<rect width="{w}" height="{h}" fill="white"/>',
        f'<text x="{w / 2}" y="22" text-anchor="middle" font-size="14">{title}</text>',
    ]
    bottom = top + row * max(len(items), 1)
    for tick in range(-bound, bound + 1, max(bound // 4, 5)):
        tx = x(tick / 100)
        out.append(
            f'<line x1="{tx:.1f}" y1="{top - 8}" x2="{tx:.1f}" y2="{bottom}" '
            f'stroke="{"black" if tick == 0 else "#ddd"}"/>'
        )
        out.append(f'<text x="{tx:.1f}" y="{bottom + 18}" text-anchor="middle">{tick:+d}</text>')
    for i, c in enumerate(items):
        cy = top + row * i + row / 2
        label = f"{c['hypothesis']} {c['a']}−{c['b']} {c['metric']}"
        out.append(f'<text x="{left - 10}" y="{cy + 4:.1f}" text-anchor="end">{label}</text>')
        out.append(
            f'<line x1="{x(c["ci_low"]):.1f}" y1="{cy:.1f}" x2="{x(c["ci_high"]):.1f}" '
            f'y2="{cy:.1f}" stroke="#1f5fbf" stroke-width="2"/>'
        )
        out.append(
            f'<rect x="{x(c["mean_diff"]) - 4:.1f}" y="{cy - 4:.1f}" width="8" height="8" '
            'fill="#1f5fbf"/>'
        )
    out.append(f'<text x="{left + pw / 2}" y="{h - 8}" text-anchor="middle">a − b, п. п.</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def write(report: Mapping[str, Any], *, name: str, out: Path, web: Path | None = None) -> None:
    """s6-<name>.json, .md and the two charts into `out`; the JSON also to `web` if given."""
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    (out / f"s6-{name}.json").write_text(text, encoding="utf-8")
    (out / f"s6-{name}.md").write_text(markdown(report, name=name), encoding="utf-8")
    (out / f"s6-{name}-recall-k.svg").write_text(recall_chart(report), encoding="utf-8")
    (out / f"s6-{name}-effects.svg").write_text(effects_chart(report), encoding="utf-8")
    if web is not None:
        web.parent.mkdir(parents=True, exist_ok=True)
        web.write_text(
            json.dumps({**report, "name": name}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
