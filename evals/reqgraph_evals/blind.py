"""T-613: is a process true to the conversation? A blind package for two raters and their agreement.

The protocol is evals/validity/models-protocol.md (written before any rating). A rater sees, under a
random code, the conversation and the process in plain words — not the method, the scenario or the
checks. The key «code → method, run, process» is kept apart and opened after both ratings."""

import csv
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from reqgraph.dsl.process import EVENTS, GATEWAYS, TASKS, ProcessDSL, parse_process
from reqgraph.graph.graph import ArtifactGraph
from reqgraph.graph.nodes import InterviewTurn, ProcessNode
from reqgraph.graph.store import FileStore

from reqgraph_evals.metrics.agreement import cohen_kappa

CRITERIA = ("steps", "actors", "order", "branches", "invented", "clear")
TITLES = {
    "steps": "Шаги: всё сказанное есть",
    "actors": "Исполнители верны",
    "order": "Порядок верен",
    "branches": "Развилки и условия верны",
    "invented": "Ничего не выдумано",
    "clear": "Понятно человеку без ИТ",
}
NA = {"н/п", "na", ""}
SEED = 42


def process_text(dsl: ProcessDSL) -> list[str]:
    """The process as a rater reads it: participants, then the steps in reading order (depth-first
    from the start along the flows); a step reached by a labelled branch says so. No ids."""
    names = {e.id: e for e in dsl.nodes}
    out: dict[str, list[tuple[str, str]]] = {}
    for flow in dsl.flow_list():
        out.setdefault(flow.src, []).append((flow.label, flow.dst))
    lines = [f"Участники: {', '.join(dsl.lanes)}"] if dsl.lanes else []
    seen: set[str] = set()

    def visit(element_id: str, via: str) -> None:
        if element_id in seen or element_id not in names:
            return
        seen.add(element_id)
        e, name = names[element_id], names[element_id].name.strip()
        prefix = f"если «{via}»: " if via else ""
        branches = out.get(element_id, [])
        if e.type == "start":
            lines.append(f"- Начало: {name or 'старт'}")
        elif e.type == "end":
            lines.append(f"- {prefix}Итог: {name or 'процесс завершён'}")
        elif e.type in TASKS:
            who = f"{e.lane}: " if e.lane else ""
            lines.append(f"- {prefix}{who}{name}")
        elif e.type in EVENTS:
            lines.append(f"- {prefix}Ждём: {name}")
        elif e.type in GATEWAYS and (name or any(label for label, _ in branches)):
            ways = "; ".join(
                f"{label} → {names[dst].name or 'дальше'}" for label, dst in branches if label
            )
            lines.append(
                f"- {prefix}Развилка «{name or 'без названия'}»" + (f": {ways}" if ways else "")
            )
        for label, dst in branches:
            visit(dst, label)

    for e in dsl.nodes:
        if e.type == "start":
            visit(e.id, "")
    for e in dsl.nodes:
        visit(e.id, "")
    return lines


def conversation(graph: ArtifactGraph) -> list[str]:
    """The brief and the interview, in the order the turns were said."""
    turns = sorted(
        (n for n in graph.nodes_of("TURN") if isinstance(n, InterviewTurn)), key=lambda t: t.id
    )
    lines, asked = [], 0
    for t in turns:
        if t.role == "agent":
            asked += 1
            lines.append(f"**Вопрос {asked}.** {t.text}")
        elif asked == 0:
            lines.append(f"**Бриф.** {t.text}")
        else:
            lines.append(f"**Ответ.** {t.text}")
    return lines


@dataclass(frozen=True)
class Item:
    code: str
    method: str
    run: str  # the case folder: dev-01-cooperative-r1
    process: str  # PRC-01


def _processes(project: Path) -> list[str]:
    graph = FileStore(project).load().graph
    ids = []
    for node in graph.nodes_of("PRC"):
        if isinstance(node, ProcessNode) and node.dsl and parse_process(node.dsl).nodes:
            ids.append(node.id)
    return sorted(ids)


def sample(
    runs: Path, methods: Sequence[str], per_method: int, per_run: int, seed: int = SEED
) -> list[tuple[str, str, str]]:
    """Processes of the cases every method has: at most `per_run` from a run, then `per_method`
    from each method's pool — seeded, so the package is the same each time."""
    rnd = random.Random(seed)
    folders = [{p.name for p in (runs / m).iterdir() if p.is_dir()} for m in methods]
    cases = sorted(set.intersection(*folders)) if folders else []
    chosen: list[tuple[str, str, str]] = []
    for method in methods:
        pool = []
        for case in cases:
            ids = _processes(runs / method / case)
            rnd.shuffle(ids)
            pool += [(method, case, pid) for pid in ids[:per_run]]
        chosen += sorted(rnd.sample(pool, min(per_method, len(pool))))
    return chosen


def build(
    runs: Path,
    out: Path,
    key: Path,
    *,
    methods: Sequence[str] = ("M1", "B2"),
    per_method: int = 15,
    per_run: int = 2,
    seed: int = SEED,
) -> list[Item]:
    """package.md and ratings-template.csv in `out`; the key in `key`, apart from them."""
    picked = sample(runs, methods, per_method, per_run, seed)
    random.Random(seed + 1).shuffle(picked)
    items = [Item(f"P{i:02d}", m, c, p) for i, (m, c, p) in enumerate(picked, 1)]
    out.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Верен ли процесс разговору — пакет для оценки (T-613)",
        "",
        "Правила и чек-лист — evals/validity/models-protocol.md. По каждому процессу прочитайте "
        "разговор, затем процесс, и поставьте в ratings-<ваше имя>.csv по каждому пункту "
        "2 (да), 1 (частично), 0 (нет) или н/п (неприменимо).",
        "",
        "| Пункт | Что проверяем |",
        "|---|---|",
        *[f"| {c} | {TITLES[c]} |" for c in CRITERIA],
    ]
    for item in items:
        graph = FileStore(runs / item.method / item.run).load().graph
        node = graph.nodes[item.process]
        assert isinstance(node, ProcessNode) and node.dsl
        dsl = parse_process(node.dsl)
        lines += [
            "",
            f"## {item.code} · {dsl.name}",
            "",
            "### Разговор",
            "",
            *conversation(graph),
            "",
            "### Процесс",
            "",
            *process_text(dsl),
        ]
    (out / "package.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with (out / "ratings-template.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["code", *CRITERIA, "comment"])
        writer.writerows([[i.code, *[""] * len(CRITERIA), ""] for i in items])
    key.parent.mkdir(parents=True, exist_ok=True)
    with key.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["code", "method", "run", "process"])
        writer.writerows([[i.code, i.method, i.run, i.process] for i in items])
    return items


def _read(path: Path) -> dict[str, dict[str, str]]:
    with path.open(encoding="utf-8") as fh:
        return {
            r["code"]: {c: (r.get(c) or "").strip().lower() for c in CRITERIA}
            for r in csv.DictReader(fh)
        }


def _score(marks: Mapping[str, str]) -> float | None:
    values = [int(v) for v in marks.values() if v not in NA]
    return sum(values) / (2 * len(values)) if values else None


def agree(a: Path, b: Path, *, repeats: int = 10_000, seed: int = SEED) -> dict[str, Any]:
    """Cohen's kappa over every «process × criterion» both rated (0/1/2), its 95% bootstrap interval
    by processes, kappa per criterion, and each process's score — the mean of the two raters."""
    first, second = _read(a), _read(b)
    codes = sorted(first.keys() & second.keys())

    def pairs(of: Sequence[str], only: Sequence[str] = CRITERIA) -> tuple[list[str], list[str]]:
        x, y = [], []
        for code in of:
            for c in only:
                u, v = first[code][c], second[code][c]
                if u not in NA and v not in NA:
                    x.append(u)
                    y.append(v)
        return x, y

    x, y = pairs(codes)
    kappa = round(cohen_kappa(x, y), 4) if x else 0.0
    rnd = random.Random(seed)
    boot = []
    for _ in range(repeats):
        bx, by = pairs([rnd.choice(codes) for _ in codes])
        if bx:
            boot.append(cohen_kappa(bx, by))
    boot.sort()
    low = round(boot[int(0.025 * len(boot))], 4) if boot else 0.0
    high = round(boot[min(len(boot) - 1, int(0.975 * len(boot)))], 4) if boot else 0.0
    by_criterion = {}
    for c in CRITERIA:
        cx, cy = pairs(codes, (c,))
        by_criterion[c] = round(cohen_kappa(cx, cy), 4) if cx else None
    scores = {}
    for code in codes:
        s = [v for v in (_score(first[code]), _score(second[code])) if v is not None]
        if s:
            scores[code] = round(sum(s) / len(s), 4)
    return {
        "processes": len(codes),
        "pairs": len(x),
        "kappa": kappa,
        "low": low,
        "high": high,
        "by_criterion": by_criterion,
        "scores": scores,
    }
