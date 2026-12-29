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
    def grounded(self) -> float:
        told = self.requirements - self.assumptions
        return round(self.sourced / told, 4) if told else 0.0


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
    grounded: float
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
        out[method] = {
            "runs": n,
            "recall": sum(r.recall for r in mine) / n,
            "grounded": sum(r.grounded for r in mine) / n,
            "grounded_min": min(r.grounded for r in mine),
            "requirements": sum(r.requirements for r in mine) / n,
            "assumptions": sum(r.assumptions for r in mine) / sum(r.requirements for r in mine),
            "from_brief": sum(r.from_brief for r in mine) / told if told else 0.0,
        }
    return out


def markdown(name: str, rows: Sequence[Row], skipped: Sequence[str], order: Sequence[str]) -> str:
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
        "## По методам",
        "",
        "Среднее по прогонам без ошибки. Допущений — доля от всех требований метода; только из "
        "брифа — доля от требований без допущений.",
        "",
        "| Метод | Прогонов | recall | grounded | min grounded | Требований | Допущений "
        "| Только из брифа |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for method, s in by_method(rows, order).items():
        lines.append(
            f"| {method} | {s['runs']} | {s['recall']:.0%} | {s['grounded']:.1%} "
            f"| {s['grounded_min']:.1%} | {s['requirements']:.1f} | {s['assumptions']:.1%} "
            f"| {s['from_brief']:.1%} |"
        )
    lines += [
        "",
        "## По прогонам",
        "",
        "| Прогон | recall | grounded | Требований | Допущений | Из реплик | только из брифа "
        "| Только от интервьюера | Без источника |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r.run} | {r.recall:.0%} | {r.grounded:.1%} | {r.requirements} | {r.assumptions} "
            f"| {r.sourced} | {r.from_brief} | {r.agent_only} | {r.no_source} |"
        )
    lines += ["", f"Исключено прогонов: {len(skipped)}."]
    lines += [f"- {s}" for s in skipped]
    return "\n".join(lines) + "\n"
