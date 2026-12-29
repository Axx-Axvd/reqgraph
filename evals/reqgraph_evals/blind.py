"""T-613: is a process true to the conversation? A blind package for two raters and their agreement.

The protocol is evals/validity/models-protocol.md (written before any rating). A rater sees, under a
random code, the conversation and the process in plain words — not the method, the scenario or the
checks. The key «code → method, run, process» is kept apart and opened after both ratings."""

import csv
import html
import json
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from reqgraph.dsl.process import EVENTS, GATEWAYS, TASKS, ProcessDSL, parse_process
from reqgraph.graph.graph import ArtifactGraph
from reqgraph.graph.nodes import InterviewTurn, ProcessNode
from reqgraph.graph.store import FileStore

from reqgraph_evals.labelpage import store_js
from reqgraph_evals.metrics.agreement import cohen_kappa, weighted_kappa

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
MARKS = {"0", "1", "2"} | NA
SEED = 42
DROP_BELOW = 0.2  # a criterion whose kappa is lower is excluded (the protocol's decision rule)
USABLE_FROM = 0.4  # the measure is usable when the kappa's lower 95% bound is at least this


class RatingsError(ValueError):
    """A ratings file a rater cannot hand in as it is: the message says what to fix."""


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


def _processes(project: Path) -> tuple[list[str], int]:
    """Processes with steps, and how many have none (empty DSL): those stay out of the sample."""
    graph = FileStore(project).load().graph
    ids, empty = [], 0
    for node in graph.nodes_of("PRC"):
        if not isinstance(node, ProcessNode):
            continue
        if node.dsl and parse_process(node.dsl).nodes:
            ids.append(node.id)
        else:
            empty += 1
    return sorted(ids), empty


def _cases(runs: Path, methods: Sequence[str]) -> list[str]:
    folders = [{p.name for p in (runs / m).iterdir() if p.is_dir()} for m in methods]
    return sorted(set.intersection(*folders)) if folders else []


def census(runs: Path, methods: Sequence[str] = ("M1", "B2")) -> dict[str, dict[str, int]]:
    """Per method, over the cases every method has: runs, processes with steps, empty ones — the
    protocol writes the number of empty processes down apart from the sample."""
    cases = _cases(runs, methods)
    out: dict[str, dict[str, int]] = {}
    for method in methods:
        found = [_processes(runs / method / case) for case in cases]
        out[method] = {
            "runs": len(cases),
            "processes": sum(len(ids) for ids, _ in found),
            "empty": sum(empty for _, empty in found),
        }
    return out


def sample(
    runs: Path, methods: Sequence[str], per_method: int, per_run: int, seed: int = SEED
) -> list[tuple[str, str, str]]:
    """Processes of the cases every method has: at most `per_run` from a run, then `per_method`
    from each method's pool — seeded, so the package is the same each time."""
    rnd = random.Random(seed)
    cases = _cases(runs, methods)
    chosen: list[tuple[str, str, str]] = []
    for method in methods:
        pool = []
        for case in cases:
            ids, _ = _processes(runs / method / case)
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
    # A conversation is shown once with its processes (the author's decision of 25.12): the groups
    # go in a random order, and the codes run through them, so a code says nothing of the method.
    groups: dict[tuple[str, str], list[str]] = {}
    for m, c, pid in picked:
        groups.setdefault((m, c), []).append(pid)
    order = sorted(groups)
    rnd = random.Random(seed + 1)
    rnd.shuffle(order)
    items: list[Item] = []
    talks: list[tuple[str, list[Item]]] = []
    for number, (m, c) in enumerate(order, 1):
        ids = groups[(m, c)]
        rnd.shuffle(ids)
        start = len(items) + 1
        mine = [Item(f"P{start + i:02d}", m, c, pid) for i, pid in enumerate(ids)]
        items += mine
        talks.append((f"R{number:02d}", mine))
    out.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Верен ли процесс разговору — пакет для оценки (T-613)",
        "",
        "Правила и чек-лист — evals/validity/models-protocol.md. Прочитайте разговор, затем "
        "каждый процесс после него, и поставьте в ratings-<ваше имя>.csv по каждому пункту "
        "2 (да), 1 (частично), 0 (нет) или н/п (неприменимо).",
        "",
        "| Пункт | Что проверяем |",
        "|---|---|",
        *[f"| {c} | {TITLES[c]} |" for c in CRITERIA],
    ]
    sections: list[tuple[str, list[str], list[tuple[str, str, list[str]]]]] = []
    for talk_code, mine in talks:
        graph = FileStore(runs / mine[0].method / mine[0].run).load().graph
        said = conversation(graph)
        processes: list[tuple[str, str, list[str]]] = []
        lines += [
            "",
            f"## Разговор {talk_code}",
            "",
            *[part for line in said for part in (line, "")],
        ]
        for item in mine:
            node = graph.nodes[item.process]
            assert isinstance(node, ProcessNode) and node.dsl
            dsl = parse_process(node.dsl)
            processes.append((item.code, dsl.name, process_text(dsl)))
            lines += ["", f"### {item.code} · {dsl.name} (разговор {talk_code})", ""]
            lines += process_text(dsl)
        sections.append((talk_code, said, processes))
    (out / "package.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "package.html").write_text(page(sections), encoding="utf-8")
    with (out / "ratings-template.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["code", *CRITERIA, "comment"])
        writer.writerows([[i.code, *[""] * len(CRITERIA), ""] for i in items])
    key.parent.mkdir(parents=True, exist_ok=True)
    with key.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["code", "method", "run", "process"])
        writer.writerows([[i.code, i.method, i.run, i.process] for i in items])
    counts = {"runs": str(runs), "seed": seed, "per_method": per_method, "per_run": per_run}
    sample_file = key.with_name(".sample.json")  # per method, kept with the key
    sample_file.write_text(
        json.dumps({**counts, "methods": census(runs, methods)}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    return items


def read_ratings(path: Path, codes: Sequence[str] | None = None) -> dict[str, dict[str, str]]:
    """A rater's file, checked: every column of the template, a mark 0 / 1 / 2 / н/п in each cell
    (an empty cell is н/п), each code once and — with `codes` — exactly the package's codes.
    Excel's UTF-8 with BOM reads too."""
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in ("code", *CRITERIA) if c not in (reader.fieldnames or [])]
        if missing:
            raise RatingsError(f"{path.name}: нет столбцов {', '.join(missing)}")
        rows = list(reader)
    problems: list[str] = []
    marks: dict[str, dict[str, str]] = {}
    for number, row in enumerate(rows, 2):
        code = (row.get("code") or "").strip().upper()
        if not code:
            continue
        if code in marks:
            problems.append(f"строка {number}: код {code} второй раз")
        values = {c: (row.get(c) or "").strip().lower() for c in CRITERIA}
        for c, v in values.items():
            if v not in MARKS:
                problems.append(f"строка {number}, {code}, {c}: «{v}» — нужно 0, 1, 2 или н/п")
        marks[code] = values
    if codes is not None:
        lost = sorted(set(codes) - marks.keys())
        extra = sorted(marks.keys() - set(codes))
        if lost:
            problems.append(f"нет оценок процессов: {', '.join(lost)}")
        if extra:
            problems.append(f"коды не из пакета: {', '.join(extra)}")
    if problems:
        raise RatingsError(f"{path.name}: " + "; ".join(problems))
    return marks


def template_codes(template: Path) -> list[str]:
    with template.open(encoding="utf-8-sig", newline="") as fh:
        return [r["code"].strip().upper() for r in csv.DictReader(fh) if r.get("code")]


def blanks(path: Path) -> list[str]:
    """«P03 steps» for every empty cell: an empty cell counts as н/п, so it is better said out
    loud than left by mistake."""
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return [
            f"{(r.get('code') or '').strip().upper()} {c}"
            for r in csv.DictReader(fh)
            if (r.get("code") or "").strip()
            for c in CRITERIA
            if not (r.get(c) or "").strip()
        ]


def unrated(marks: Mapping[str, Mapping[str, str]]) -> list[str]:
    """Codes with every criterion left as н/п or empty: most likely not rated yet."""
    return sorted(code for code, m in marks.items() if all(v in NA for v in m.values()))


def _score(marks: Mapping[str, str], only: Sequence[str] = CRITERIA) -> float | None:
    values = [int(marks[c]) for c in only if marks[c] not in NA]
    return sum(values) / (2 * len(values)) if values else None


def _interval(values: Sequence[float]) -> tuple[float, float]:
    ordered = sorted(values)
    if not ordered:
        return 0.0, 0.0
    low = ordered[int(0.025 * len(ordered))]
    high = ordered[min(len(ordered) - 1, int(0.975 * len(ordered)))]
    return round(low, 4), round(high, 4)


def agree(
    a: Path,
    b: Path,
    *,
    codes: Sequence[str] | None = None,
    repeats: int = 10_000,
    seed: int = SEED,
) -> dict[str, Any]:
    """Cohen's kappa over every «process × criterion» both rated (0/1/2), its 95% bootstrap interval
    by processes, kappa per criterion, the criteria the protocol drops (kappa below 0.2) and each
    process's score — the mean of the two raters over the criteria kept. With `codes` (the
    package's), both files must rate exactly those processes."""
    first, second = read_ratings(a, codes), read_ratings(b, codes)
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
    # supplementary (addendum of 24.12): not in the decision rule
    weighted = round(weighted_kappa([int(v) for v in x], [int(v) for v in y], 3), 4) if x else None
    applicability = {
        c: sum((first[code][c] in NA) != (second[code][c] in NA) for code in codes)
        for c in CRITERIA
    }
    rnd = random.Random(seed)
    boot = []
    for _ in range(repeats):
        bx, by = pairs([rnd.choice(codes) for _ in codes])
        if bx:
            boot.append(cohen_kappa(bx, by))
    low, high = _interval(boot)
    by_criterion: dict[str, float | None] = {}
    for c in CRITERIA:
        cx, cy = pairs(codes, (c,))
        by_criterion[c] = round(cohen_kappa(cx, cy), 4) if cx else None
    dropped = [c for c, k in by_criterion.items() if k is not None and k < DROP_BELOW]
    kept = [c for c in CRITERIA if c not in dropped]
    scores = {}
    for code in codes:
        s = [v for v in (_score(first[code], kept), _score(second[code], kept)) if v is not None]
        if s:
            scores[code] = round(sum(s) / len(s), 4)
    by_code_criterion: dict[str, dict[str, float]] = {}
    for c in CRITERIA:
        for code in codes:
            s = [
                v for v in (_score(first[code], (c,)), _score(second[code], (c,))) if v is not None
            ]
            if s:
                by_code_criterion.setdefault(c, {})[code] = round(sum(s) / len(s), 4)
    return {
        "processes": len(codes),
        "pairs": len(x),
        "kappa": kappa,
        "low": low,
        "high": high,
        "usable": bool(x) and low >= USABLE_FROM,
        "weighted_kappa": weighted,
        "applicability": applicability,  # «н/п» against a mark, per criterion: left out of kappa
        "by_criterion": by_criterion,
        "dropped": dropped,
        "scores": scores,
        "criterion_scores": by_code_criterion,  # per criterion: code → mean of the raters, 0…1
    }


def read_key(key: Path) -> dict[str, tuple[str, str]]:
    """code → (method, run), from the key opened after both ratings are handed in."""
    with key.open(encoding="utf-8", newline="") as fh:
        return {r["code"]: (r["method"], r["run"]) for r in csv.DictReader(fh)}


def compare(
    scores: Mapping[str, float],
    key: Mapping[str, tuple[str, str]],
    *,
    methods: tuple[str, str] = ("M1", "B2"),
    repeats: int = 10_000,
    seed: int = SEED,
) -> dict[str, Any]:
    """The difference of means first − second over the processes' scores with a 95% bootstrap
    interval by runs: up to two processes come from one run and are not independent, so a bootstrap
    sample draws a method's runs with replacement and takes all their processes (the author's
    decision of 24.12). The test and its correction come from the analysis plan (T-614)."""
    runs: dict[str, dict[str, list[float]]] = {m: {} for m in methods}
    for code, value in scores.items():
        method, run = key.get(code, ("", ""))
        if method in runs:
            runs[method].setdefault(run, []).append(value)
    if not all(runs.values()):
        empty = [m for m, by_run in runs.items() if not by_run]
        raise ValueError(f"нет оценённых процессов метода: {', '.join(empty)}")

    def mean(values: Sequence[float]) -> float:
        return sum(values) / len(values)

    pooled = {m: [v for values in by_run.values() for v in values] for m, by_run in runs.items()}
    clusters = {m: [by_run[r] for r in sorted(by_run)] for m, by_run in runs.items()}
    rnd = random.Random(seed)

    def draw(method: str) -> float:
        chosen = [rnd.choice(clusters[method]) for _ in clusters[method]]
        return mean([v for values in chosen for v in values])

    first, second = methods
    boot = [draw(first) - draw(second) for _ in range(repeats)]
    low, high = _interval(boot)
    return {
        "n": {m: len(pooled[m]) for m in methods},
        "runs": {m: len(clusters[m]) for m in methods},
        "mean": {m: round(mean(pooled[m]), 4) for m in methods},
        "difference": round(mean(pooled[first]) - mean(pooled[second]), 4),
        "low": low,
        "high": high,
    }


_PAGE = Path(__file__).with_name("blind_page.html")


def page(
    sections: Sequence[tuple[str, Sequence[str], Sequence[tuple[str, str, Sequence[str]]]]],
) -> str:
    """package.html: the same package as a page a rater fills in a browser with no network — a
    conversation once, its processes beside it; marks are kept in the browser and saved as
    ratings-<name>.csv in the template's columns."""

    def line(text: str) -> str:
        escaped = html.escape(text)
        if escaped.startswith("**"):
            head, _, rest = escaped[2:].partition("**")
            return f"<p><b>{head}</b>{rest}</p>"
        if escaped.startswith("- "):
            return f"<li>{escaped[2:]}</li>"
        return f"<p>{escaped}</p>"

    def process(lines: Sequence[str]) -> str:
        items = [line(t) for t in lines]
        head = [i for i in items if not i.startswith("<li>")]
        steps = [i for i in items if i.startswith("<li>")]
        return "".join(head) + (f"<ol>{''.join(steps)}</ol>" if steps else "")

    cards = []
    for talk_code, talk, processes in sections:
        procs = "".join(
            f'<article class="item" data-code="{html.escape(code)}">'
            f"<h3>{html.escape(code)} · {html.escape(name)}</h3>"
            f'<div class="proc">{process(steps)}</div><div class="marks"></div></article>'
            for code, name, steps in processes
        )
        cards.append(
            f'<section class="conv"><h2>Разговор {html.escape(talk_code)}</h2>'
            f'<div class="cols"><div class="talk">{"".join(line(t) for t in talk)}</div>'
            f'<div class="procs">{procs}</div></div></section>'
        )
    criteria = json.dumps([[c, TITLES[c]] for c in CRITERIA], ensure_ascii=False)
    return (
        _PAGE.read_text(encoding="utf-8")
        .replace("/*STORE*/", store_js())
        .replace("/*CRITERIA*/[]", criteria)
        .replace("<!--ITEMS-->", "\n".join(cards))
    )
