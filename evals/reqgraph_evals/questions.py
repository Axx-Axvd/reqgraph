"""What the questions of a run gave after k of them (T-321): told by the client, then written.

Built from what a matrix saves, without new calls: the dialogs (`dialogs/<name>/<method>/<case>.md`,
the simulator's marks of what it told after each question) and the judged pairs
(`labels/pairs-<name>.csv`, or another pairs file, e.g. with 10 candidates). Per method:
- told: the share of hidden requirements the client had told within the first k answers;
- found: told within k and judged found in full in the run's graph;
- written: found / told, what the Analyst kept of what was told;
- what the first question about each area gave (M2 names the area; B3 asks in the fixed order of
  its questionnaire), and how many questions the check of T-321 would send back.

Run: uv run python -m reqgraph_evals.questions results-2026-12-24-polza-dev-shared --k 12 \\
    --pairs evals/reports/labels/verdicts-2026-12-24-polza-dev-shared-k3-k10.csv --level level_k10
"""

import argparse
import csv
import re
import sys
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from reqgraph.agents.question_check import flaws

from reqgraph_evals.metrics.budget import REPORTS, told_at
from reqgraph_evals.scenario import load_scenario

QUESTION = re.compile(r"^## Вопрос (\d+)(?: \((\w+)\))?", re.M)
ASKED = re.compile(r"^\*\*Интервьюер:\*\* (.*)$", re.M)
TOLD_FULL = re.compile(r"^- H-\d+ \([^)]*\)(?: ⚠)? — (?:рассказал|уточнил|поправил число):", re.M)
# B3 asks its questionnaire in this order (agents/prompts/interviewer/questionnaire.md)
B3_AREAS = (
    "goals",
    "stakeholders",
    "scenarios",
    "scenarios",
    "exceptions",
    "data",
    "rules",
    "integrations",
    "nfr",
    "nfr",
    "constraints",
    None,
)


@dataclass
class Question:
    number: int
    area: str | None
    text: str
    told: int  # hidden requirements told in full in the answer


def questions(dialog: str, method: str) -> list[Question]:
    """The questions of one dialog, with their area (B3: by its place in the questionnaire)."""
    heads = list(QUESTION.finditer(dialog))
    out = []
    for i, head in enumerate(heads):
        block = dialog[head.end() : heads[i + 1].start() if i + 1 < len(heads) else len(dialog)]
        number = int(head.group(1))
        area = head.group(2)
        if method == "B3" and number <= len(B3_AREAS):
            area = B3_AREAS[number - 1]
        asked = ASKED.search(block)
        text = asked.group(1).strip() if asked else ""
        out.append(Question(number, area, text, len(TOLD_FULL.findall(block))))
    return out


@dataclass
class Totals:
    hidden: int = 0
    told: int = 0
    found: int = 0
    asked: int = 0
    flawed: int = 0
    first: dict[str, list[int]] = field(default_factory=lambda: defaultdict(list))


def _cases(dialogs: Path, method: str) -> Iterator[tuple[str, str]]:
    for path in sorted((dialogs / method).glob("*.md")):
        yield path.stem, path.read_text(encoding="utf-8")


def _run(case: str, method: str) -> str:
    """dev-01-cooperative-r1 → dev-01-cooperative-M2-r1 (the run id in the pairs)."""
    head, _, rep = case.rpartition("-")
    return f"{head}-{method}-{rep}"


def found_in_full(pairs: Path, column: str | None = None) -> dict[str, set[str]]:
    """Hidden requirements found in full per run: from judged pairs (`judge`, `level`) or from a
    verdicts file of T-608 with a level per variant (`column`, e.g. level_k10)."""
    found: dict[str, set[str]] = defaultdict(set)
    with pairs.open(encoding="utf-8") as fh:
        for p in csv.DictReader(fh):
            full = p[column] == "full" if column else p["judge"] == "True" and p["level"] == "full"
            if full:
                found[p["run"]].add(p["hidden_id"])
    return found


def summarize(
    dialogs: Path,
    found: Mapping[str, set[str]],
    hidden: Mapping[str, Sequence[str]],
    methods: Sequence[str],
    k: int,
) -> dict[str, Totals]:
    """`hidden` — the ids not in the brief, per scenario."""
    out: dict[str, Totals] = {}
    for method in methods:
        t = out.setdefault(method, Totals())
        for case, text in _cases(dialogs, method):
            ids = hidden[case[:6]]
            at = told_at(text)
            told = {h for h in ids if h in at and at[h] <= k}
            t.hidden += len(ids)
            t.told += len(told)
            t.found += len(told & found.get(_run(case, method), set()))
            seen: set[str | None] = set()
            for q in questions(text, method)[:k]:
                t.asked += 1
                t.flawed += bool(flaws(q.text))
                if q.area is not None and q.area not in seen:
                    t.first[q.area].append(q.told)
                seen.add(q.area)
    return out


def _pct(a: int, b: int) -> str:
    return f"{100 * a / b:.1f}%" if b else "—"


def markdown(totals: Mapping[str, Totals], k: int, name: str) -> str:
    methods = list(totals)
    lines = [
        f"# Что дали первые {k} вопросов — {name} (T-321)",
        "",
        "Рассказано — доля скрытых требований (вне брифа), которые заказчик рассказал за первые "
        f"{k} ответов (по отметкам симулятора); найдено — из них судья нашёл в графе полностью; "
        "записано — найдено / рассказано.",
        "",
        "| Метод | Рассказано | Найдено | Записано | Вопросы с замечаниями проверки T-321 |",
        "|---|---|---|---|---|",
    ]
    for m in methods:
        t = totals[m]
        lines.append(
            f"| {m} | {_pct(t.told, t.hidden)} | {_pct(t.found, t.hidden)} | "
            f"{_pct(t.found, t.told)} | {t.flawed} из {t.asked} |"
        )
    areas = sorted({a for t in totals.values() for a in t.first})
    lines += [
        "",
        "Первый вопрос об области: сколько требований заказчик рассказал полностью, в среднем.",
        "",
        "| Область | " + " | ".join(methods) + " |",
        "|---|" + "---|" * len(methods),
    ]
    for area in areas:
        cells = []
        for m in methods:
            told = totals[m].first.get(area, [])
            cells.append(f"{sum(told) / len(told):.2f}" if told else "—")
        lines.append(f"| {area} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name", help="results-… without .csv")
    parser.add_argument("--k", type=int, default=12)
    parser.add_argument("--methods", default="M2,B3")
    parser.add_argument("--pairs", type=Path, help="default: reports/labels/pairs-<name>.csv")
    parser.add_argument(
        "--level", help="a verdicts file's column instead of judge/level, e.g. level_k10"
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    dialogs = REPORTS / "dialogs" / args.name
    pairs = args.pairs or REPORTS / "labels" / f"pairs-{args.name}.csv"
    methods = args.methods.split(",")
    scenarios = {path.stem[:6] for m in methods for path in (dialogs / m).glob("*.md")}
    hidden = {
        s: [h.id for h in load_scenario(s).hidden.requirements if not h.in_brief] for s in scenarios
    }
    totals = summarize(dialogs, found_in_full(pairs, args.level), hidden, methods, args.k)
    command = " ".join(["python -m reqgraph_evals.questions", *(argv or sys.argv[1:])])
    text = markdown(totals, args.k, args.name) + f"\nКоманда: `{command}`.\n"
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
