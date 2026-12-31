"""T-802: the hybrid «questionnaire, then the tracker» (HY) against M2 on dev — the decision rule.

The rule is written before the run (evals/validity/hybrid-protocol.md) and counted here, by code,
from the results.csv of one `matrix --methods HY,M2` run: pairs by case (scenario, character,
repeat, IT level), the difference HY − M2 of recall after 30 questions, the noise as two standard
errors of the mean difference, and the sign of the mean in every scenario. No LLM, no network.

    uv run python -m reqgraph_evals.hybrid evals/reports/results-<name>.csv --name <name>
"""

import argparse
import csv
import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from reqgraph_evals.metrics.harness import LIMIT_SPENT

PRIMARY = "recall_k30"
DESCRIPTIVE = ("recall_k12", "recall_k20", "recall", "soundness", "ambiguity", "validity")
WORST = {"ambiguity": 1.0}  # a failed run gets the worst value: 0, ambiguity 1
MAX_FAILED = 1  # failed runs in an arm above this: no conclusion
CASES = 9  # dev-01…03 × three characters × one repeat


@dataclass
class Arm:
    rows: dict[tuple[str, str, str, str], Mapping[str, str]] = field(default_factory=dict)

    def failed(self) -> list[str]:
        return [r["run"] for r in self.rows.values() if r.get("error")]

    def budget_stops(self) -> list[str]:
        """Runs stopped by their own token budget (#235): they count as they are, and are named."""
        return [r["run"] for r in self.rows.values() if "budget@" in (r.get("stops") or "")]

    def fallback(self) -> list[str]:
        return [r["run"] for r in self.rows.values() if int(r.get("fallback_calls") or 0) > 0]


def value(row: Mapping[str, str], metric: str) -> float:
    if row.get("error"):
        return WORST.get(metric, 0.0)
    text = row.get(metric) or ""
    if not text:  # a finished run without the metric is broken data, not a result
        raise ValueError(f"{row.get('run')}: нет значения {metric}")
    return float(text)


def case_of(row: Mapping[str, str]) -> tuple[str, str, str, str]:
    return (row["scenario"], row["character"], row["repeat"], row.get("it_level") or "3")


def arms(rows: Sequence[Mapping[str, str]], a: str = "HY", b: str = "M2") -> tuple[Arm, Arm]:
    found = {a: Arm(), b: Arm()}
    for row in rows:
        if str(row.get("error") or "").startswith(LIMIT_SPENT):
            continue  # not started for the run's $ limit: not a pair (protocol, section 4)
        if row.get("method") in found:
            found[row["method"]].rows[case_of(row)] = row  # a re-run replaces the first attempt
    return found[a], found[b]


@dataclass
class Diff:
    metric: str
    n: int
    mean_a: float
    mean_b: float
    mean: float
    noise: float
    by_scenario: dict[str, float]
    by_character: dict[str, float]


def diff(a: Arm, b: Arm, metric: str) -> Diff:
    cases = sorted(set(a.rows) & set(b.rows))
    d = [value(a.rows[c], metric) - value(b.rows[c], metric) for c in cases]
    n = len(d)
    sd = statistics.stdev(d) if n > 1 else 0.0

    def mean_by(i: int) -> dict[str, float]:
        groups: dict[str, list[float]] = {}
        for c, x in zip(cases, d, strict=True):
            groups.setdefault(c[i], []).append(x)
        return {k: statistics.fmean(v) for k, v in sorted(groups.items())}

    return Diff(
        metric,
        n,
        statistics.fmean(value(a.rows[c], metric) for c in cases) if n else 0.0,
        statistics.fmean(value(b.rows[c], metric) for c in cases) if n else 0.0,
        statistics.fmean(d) if n else 0.0,
        2 * sd / math.sqrt(n) if n else 0.0,
        mean_by(0),
        mean_by(1),
    )


def decide(a: Arm, b: Arm, cases: int = CASES) -> tuple[str, str]:
    """The outcome of the rule (section 4 of the protocol) and why."""
    pairs = len(set(a.rows) & set(b.rows))
    if pairs < cases:
        return "нет вывода", f"пар {pairs} из {cases}"
    for name, arm in (("HY", a), ("M2", b)):
        if len(arm.failed()) > MAX_FAILED:
            return "нет вывода", f"у {name} упало {len(arm.failed())} прогона (можно {MAX_FAILED})"
    d = diff(a, b, PRIMARY)
    signs = list(d.by_scenario.values())
    if d.mean > d.noise and all(x > 0 for x in signs):
        return "лучше", "среднее больше шума и больше нуля в каждом сценарии"
    if d.mean < -d.noise and all(x < 0 for x in signs):
        return "хуже", "среднее меньше минус шума и меньше нуля в каждом сценарии"
    return "неразличимы", "разность в пределах шума или знак не один во всех сценариях"


MEANING = {
    "лучше": "гибрид — кандидат в интервьюер продукта; перенос проверяется отдельно (люди, "
    "публичные данные), выводы S6 не меняются",
    "хуже": "анкета в начале мешает трекеру; интервьюер M2 остаётся как есть",
    "неразличимы": "выигрыша у гибрида на этих данных нет; M2 остаётся (один режим проще)",
    "нет вывода": "замер не отвечает на вопрос; повтор — только новым решением автора",
}


def pp(x: float) -> str:
    return f"{x * 100:+.1f}".replace(".", ",")


def pct(x: float) -> str:
    return f"{x * 100:.1f}%".replace(".", ",")


def cost(arm: Arm) -> float:
    costs = [float(r.get("cost_usd") or 0) for r in arm.rows.values()]
    return statistics.fmean(costs) if costs else 0.0


def mean_turns(arm: Arm) -> float:
    turns = [float(r.get("turns") or 0) for r in arm.rows.values()]
    return statistics.fmean(turns) if turns else 0.0


def summary_markdown(name: str, rows: Sequence[Mapping[str, str]]) -> str:
    a, b = arms(rows)
    outcome, why = decide(a, b)
    d = diff(a, b, PRIMARY)
    lines = [
        f"# T-802: гибрид «анкета → трекер» против M2 на dev — {name}",
        "",
        "Правило записано до запуска (`evals/validity/hybrid-protocol.md`), считает код "
        "(`reqgraph_evals.hybrid`). Dev — направление, не вывод.",
        "",
        f"**Итог: {outcome}** — {why}. Что это значит: {MEANING[outcome]}.",
        "",
        f"Пар: {d.n}. Упали: HY {len(a.failed())}, M2 {len(b.failed())}. "
        f"Запасная модель: HY {len(a.fallback())}, M2 {len(b.fallback())}. "
        f"Остановлены бюджетом прогона: HY {len(a.budget_stops())}, M2 {len(b.budget_stops())}.",
        "",
        "| Метрика | HY | M2 | HY − M2, п. п. | шум (2 SE), п. п. | по сценариям | по характерам |",
        "|---|---|---|---|---|---|---|",
    ]
    for metric in (PRIMARY, *DESCRIPTIVE):
        x = diff(a, b, metric)
        scen = ", ".join(f"{k} {pp(v)}" for k, v in x.by_scenario.items())
        char = ", ".join(f"{k} {pp(v)}" for k, v in x.by_character.items())
        label = f"**{metric}** (решает)" if metric == PRIMARY else metric
        lines.append(
            f"| {label} | {pct(x.mean_a)} | {pct(x.mean_b)} | {pp(x.mean)} | "
            f"±{pp(x.noise)[1:]} | {scen} | {char} |"
        )
    lines += [
        "",
        f"Цена за прогон по results.csv: HY ${cost(a):.4f}, M2 ${cost(b):.4f}. "
        f"Вопросов в среднем: HY {mean_turns(a):.1f}, M2 {mean_turns(b):.1f}.",
        "",
    ]
    return "\n".join(lines)


def read(paths: Sequence[Path]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for path in paths:
        with path.open(encoding="utf-8", newline="") as f:
            rows += list(csv.DictReader(f))
    return rows


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("results", nargs="+", type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--out", type=Path, default=Path("evals/reports"))
    args = parser.parse_args(argv)
    rows = read(args.results)
    if any(not r["scenario"].startswith("dev-") for r in rows):
        raise SystemExit("T-802 считается только на dev-сценариях")
    text = summary_markdown(args.name, rows)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"hybrid-{args.name}.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
