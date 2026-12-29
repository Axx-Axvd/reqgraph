"""Groundedness of the requirements (T-611, author 27.12): counted by code from the graph, no LLM.

grounded — the share of the final graph's requirements (BR, UR, FR, NFR, CON), the Analyst's
assumptions left out, that are derived from a client turn: an answer of the client or a paragraph
of the brief (the brief comes in as the client's turns before the first question). It shows whether
the system wrote requirements nobody told it; whether the requirement says what the turn said is
not checked (the judge's opinion is only descriptive, people did not check it).

`grounded-<name>.csv` and `.md` come from the projects of a saved matrix, without a new interview.
"""

import csv
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from reqgraph.graph.edges import Rel
from reqgraph.graph.graph import ArtifactGraph
from reqgraph.graph.store import FileStore

from reqgraph_evals.interview import case_key
from reqgraph_evals.metrics.recall import KINDS, question_of


@dataclass
class Grounded:
    requirements: int = 0  # all of them, assumptions included
    assumptions: int = 0  # marked as the Analyst's assumption: not in the share
    sourced: int = 0  # not assumptions, derived from at least one client turn
    from_brief: int = 0  # of those, derived from the brief only
    agent_only: int = 0  # derived only from the interviewer's turns
    no_source: int = 0  # derived from no turn at all

    @property
    def grounded(self) -> float | None:
        """None: nothing to measure (no requirements, or all of them assumptions)."""
        told = self.requirements - self.assumptions
        return round(self.sourced / told, 4) if told else None


def grounded(graph: ArtifactGraph) -> Grounded:
    asked = question_of(graph)  # every client turn: 0 — the brief, n — the answer to question n
    sources: dict[str, set[str]] = defaultdict(set)
    for edge in graph.edges:
        if edge.rel is Rel.DERIVED_FROM:
            sources[edge.src].add(edge.dst)
    out = Grounded()
    for kind in KINDS:
        for node in graph.nodes_of(kind):
            out.requirements += 1
            if node.assumption:
                out.assumptions += 1
                continue
            client = [t for t in sources[node.id] if t in asked]
            if client:
                out.sourced += 1
                out.from_brief += all(asked[t] == 0 for t in client)
            elif sources[node.id]:
                out.agent_only += 1
            else:
                out.no_source += 1
    return out


@dataclass
class Row:
    run: str
    method: str
    scenario: str
    character: str
    recall: float
    matched: int  # hidden requirements found in full (results.csv)
    grounded: float | None
    requirements: int
    assumptions: int
    sourced: int
    from_brief: int
    agent_only: int
    no_source: int


ROW_FIELDS = [f.name for f in fields(Row)]


def _level(value: str) -> int | None:
    return None if value == "persona" else int(value or 3)


def rescore(results: Path, runs: Path) -> tuple[list[Row], list[str]]:
    """grounded of every run of a results-*.csv from its kept project (`runs/<method>/<case>`).
    Runs with an error or without a project are left out and named in the second list."""
    rows, skipped = [], []
    with results.open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            case = case_key(r["scenario"], r["character"], int(r["repeat"]), _level(r["it_level"]))
            project = runs / r["method"] / case
            if r["error"] or not project.is_dir():
                skipped.append(f"{r['run']}: {r['error'] or 'нет проекта'}")
                continue
            g = grounded(FileStore(project).load().graph)
            rows.append(
                Row(
                    r["run"],
                    r["method"],
                    r["scenario"],
                    r["character"],
                    float(r["recall"]),
                    int(r["matched"] or 0),
                    g.grounded,
                    **asdict(g),
                )
            )
    return rows, skipped


def write_csv(rows: Sequence[Row], path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=ROW_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(asdict(r) for r in rows)


def by_method(rows: Sequence[Row], order: Sequence[str]) -> dict[str, dict[str, Any]]:
    groups: defaultdict[str, list[Row]] = defaultdict(list)
    for r in rows:
        groups[r.method].append(r)
    out = {}
    for method in [*order, *sorted(set(groups) - set(order))]:
        mine = groups.get(method, [])
        if not mine:
            continue
        n = len(mine)
        told = sum(r.requirements - r.assumptions for r in mine)
        total = sum(r.requirements for r in mine)
        matched = sum(r.matched for r in mine)
        known = [r.grounded for r in mine if r.grounded is not None]
        out[method] = {
            "runs": n,
            "recall": sum(r.recall for r in mine) / n,
            "grounded": sum(known) / len(known) if known else None,
            "grounded_min": min(known) if known else None,
            "requirements": total / n,
            "assumptions": sum(r.assumptions for r in mine) / total if total else None,
            "from_brief": sum(r.from_brief for r in mine) / told if told else None,
            # requirements written for one hidden requirement found in full: not a precision
            # (requirements outside the reference may be right), only how many were written
            "per_matched": total / matched if matched else None,
        }
    return out


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def _num(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}"


def markdown(name: str, rows: Sequence[Row], skipped: Sequence[str], order: Sequence[str]) -> str:
    stats = by_method(rows, order)
    every = [r.grounded for r in rows if r.grounded is not None]
    lines = [
        f"# Обоснованность требований по проектам прогона {name} (T-611)",
        "",
        "> Описательно, рядом с recall; без проверки значимости "
        "(`evals/validity/analysis-plan.md`). На dev-сценариях это проверка инструмента, "
        "а не вывод.",
        "",
        f"Воспроизвести: `uv run reqgraph-evals grounded {name} --runs <проекты>` (без сети и LLM; "
        "проекты — из архива запуска). Рядом: "
        f"`grounded-{name.removeprefix('results-')}.csv` (по прогонам).",
        "",
        "## Как считается",
        "",
        "`grounded` — доля требований итогового графа (BR, UR, FR, NFR, CON), кроме допущений "
        "Analyst, у которых есть `derived_from` на реплику заказчика или абзац брифа (бриф входит "
        "репликами заказчика до первого вопроса). Код, без LLM (решение автора 27.12). Что "
        "требование говорит то же, что реплика, не проверяется: обоснованность по смыслу на людях "
        "не проверена.",
        "",
        "**Мера выполняется по построению.** Ссылку на реплику ставит сама модель: промпт Analyst "
        "(`agents/prompts/analyst/extract.md`, правила 5 и `sources`) велит писать требование без "
        "реплики только как допущение, а проверка TRC-006 считает требование без источника "
        "ошибкой. Поэтому `grounded` проверяет целостность конвейера, а не выдумки: значение ниже "
        "100% — дефект прогона, а не результат метода. Методы различают только описательные "
        "столбцы рядом.",
        "",
    ]
    if every and min(every) == 1.0:
        lines += [f"В этом запуске `grounded` = 100% во всех {len(every)} прогонах.", ""]
    lines += [
        "## По методам",
        "",
        "Среднее по прогонам без ошибки. Допущений — доля от всех требований метода; только из "
        "брифа — доля от требований без допущений; требований на найденное — все требования "
        "метода на одно скрытое требование, найденное полностью (`matched`). Последнее — не "
        "точность: требования вне эталона могут быть верными; оно показывает, сколько записано.",
        "",
        "| Метод | Прогонов | recall | grounded | min grounded | Требований | Допущений "
        "| Только из брифа | Требований на найденное |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for method, st in stats.items():
        lines.append(
            f"| {method} | {st['runs']} | {st['recall']:.0%} | {_pct(st['grounded'])} "
            f"| {_pct(st['grounded_min'])} | {st['requirements']:.1f} | {_pct(st['assumptions'])} "
            f"| {_pct(st['from_brief'])} | {_num(st['per_matched'])} |"
        )
    lines += [
        "",
        "## По прогонам",
        "",
        "| Прогон | recall | Найдено | grounded | Требований | Допущений | Из реплик "
        "| Только из брифа | Только от интервьюера | Без источника |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r.run} | {r.recall:.0%} | {r.matched} | {_pct(r.grounded)} | {r.requirements} "
            f"| {r.assumptions} | {r.sourced} | {r.from_brief} | {r.agent_only} | {r.no_source} |"
        )
    lines += ["", f"Исключено прогонов: {len(skipped)}."]
    lines += [f"- {item}" for item in skipped]
    return "\n".join(lines) + "\n"
