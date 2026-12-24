"""T-608: is the judge right? A blind package for two people and three agreements.

The protocol is evals/validity/judge-protocol.md (written before any label). A rater sees, under a
random code, a reference requirement and the candidates the judge saw, in a shuffled order — not
the method, the run, the similarity or the judge's verdict. The key «code → run, method, judge» is
kept apart (.key.csv, in .gitignore) and opened after both labellings.

Three steps, as the protocol says:
1. `build` — the sample: references of the saved dev matrix, stratified by method, character and
   the judge's verdict (proportional allocation, so the plain kappa estimates the matrix's one);
2. `agree` — the two people with each other; their disagreements go to a consensus file that the
   raters fill after discussing; with the consensus, the judge against it, per method too, and the
   decision rule;
3. `full` — on 40 references of runs with saved projects the rater looks for the match among every
   requirement of the final graph, not only the candidates: what the embedding step loses.
"""

import csv
import json
import math
import random
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from reqgraph_evals.metrics.agreement import agreement, cohen_kappa
from reqgraph_evals.metrics.label import read_pairs

METHODS = ("M2", "M1", "B1", "B2", "B3")
CHARACTERS = ("cooperative", "vague", "contradictory")
LEVELS = ("full", "partial", "none")
SHORT = {"f": "full", "p": "partial", "n": "none"}
SEED = 42
REPEATS = 10_000
# the only saved matrix with all five methods on the three dev scenarios (judge = today's judge)
SOURCE = "pairs-results-2026-11-05-cheap-dev-v1-cheap.csv"
RUN = re.compile(
    r"^(?P<scenario>[a-z]+-\d{2})-(?P<character>[a-z]+)-(?P<method>[A-Z]\d)-r(?P<rep>\d+)$"
)
# the decision rule of the backlog (T-608), written before the labels
KAPPA_LOW = 0.6  # the lower bound of the judge's 95% interval
BELOW_HUMANS = 0.1  # the judge's point estimate may be at most this below the people's kappa
METHOD_KAPPA = 0.6  # every method's own kappa
OUTSIDE_SHARE = 0.05  # matches outside the candidates

Ask = Callable[[str], str]
Echo = Callable[[str], None]


@dataclass(frozen=True)
class Candidate:
    id: str
    text: str
    similarity: float
    judge: bool  # (a part of) what the judge matched


@dataclass(frozen=True)
class Reference:
    run: str
    scenario: str
    character: str
    method: str
    hidden_id: str
    hidden: str
    level: str  # the judge's verdict for the whole reference
    candidates: tuple[Candidate, ...]


def parse_run(run: str) -> dict[str, str]:
    """dev-01-cooperative-M2-r1 → scenario, character, method, repeat. A test run is refused: the
    test scenarios stay sealed until the final matrix."""
    m = RUN.match(run)
    if not m:
        raise ValueError(f"не разобрать имя прогона: {run}")
    if not m["scenario"].startswith("dev"):
        raise ValueError(f"в проверку судьи идут только dev-прогоны: {run}")
    return m.groupdict()


def load(pairs: Path) -> list[Reference]:
    """The judged references of a pairs file, each with its candidates, in file order."""
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in read_pairs(pairs):
        grouped[(row["run"], row["hidden_id"])].append(row)
    refs = []
    for (run, hidden_id), rows in grouped.items():
        meta = parse_run(run)
        refs.append(
            Reference(
                run=run,
                scenario=meta["scenario"],
                character=meta["character"],
                method=meta["method"],
                hidden_id=hidden_id,
                hidden=rows[0]["hidden"],
                level=rows[0].get("level") or "none",
                candidates=tuple(
                    Candidate(
                        r["found_id"], r["found"], float(r["similarity"]), r["judge"] == "True"
                    )
                    for r in rows
                ),
            )
        )
    return refs


def allocate(sizes: Mapping[Hashable, int], total: int) -> dict[Hashable, int]:
    """Proportional allocation of `total` over the cells (largest remainder, ties by cell order):
    the sample keeps the shares of the population, so no weights are needed."""
    population = sum(sizes.values())
    if total >= population:
        return dict(sizes)
    exact = {cell: total * n / population for cell, n in sizes.items()}
    out = {cell: math.floor(x) for cell, x in exact.items()}
    order = sorted(sizes, key=lambda c: -(exact[c] - out[c]))
    for cell in order[: total - sum(out.values())]:
        out[cell] += 1
    return out


def sample(refs: Sequence[Reference], per_method: int = 40, seed: int = SEED) -> list[Reference]:
    """`per_method` references of every method, spread over «character × judge's verdict» in
    proportion to the matrix; seeded, so the sample is the same each time."""
    rnd = random.Random(seed)
    chosen: list[Reference] = []
    for method in METHODS:
        cells: dict[Hashable, list[Reference]] = {(c, lv): [] for c in CHARACTERS for lv in LEVELS}
        for ref in refs:
            if ref.method == method:
                cells[(ref.character, ref.level)].append(ref)
        quota = allocate({cell: len(v) for cell, v in cells.items()}, per_method)
        for cell, items in cells.items():
            chosen += rnd.sample(items, quota[cell])
    return chosen


def _code(prefix: str, number: int, total: int) -> str:
    return f"{prefix}{number:0{max(3, len(str(total)))}d}"


RULES = [
    "Есть ли среди требований системы то же требование, что эталон, одно или несколько вместе?",
    "",
    "- **f — полностью:** тот же смысл (действие или правило, роль, объект) и всё главное "
    "эталона, включая каждое число и условие (где, когда, кто, сколько).",
    "- **p — частично:** та же тема и намерение, но нет числа или главного условия эталона; "
    "другое число, единица или период — тоже частично.",
    "- **n — нет:** другое действие, правило или случай, даже если слова похожи; общая область "
    "(запись, данные) — ещё не совпадение.",
    "- Система могла разложить одно требование на части: решайте по тому, что они дают вместе.",
    "- Отвечайте по тексту, а не по тому, что система «наверняка имела в виду».",
]


def build(
    pairs: Path,
    out: Path,
    key: Path,
    *,
    per_method: int = 40,
    seed: int = SEED,
) -> list[dict[str, Any]]:
    """package.md, package.json (for the labeller) and labels-template.csv in `out`; the key in
    `key`, apart from them. Candidate order is shuffled: the judge's order is by similarity."""
    picked = sample(load(pairs), per_method, seed)
    rnd = random.Random(seed + 1)
    rnd.shuffle(picked)
    items, keys = [], []
    for number, ref in enumerate(picked, 1):
        code = _code("J", number, len(picked))
        shown = list(ref.candidates)
        rnd.shuffle(shown)
        items.append({"code": code, "reference": ref.hidden, "candidates": [c.text for c in shown]})
        keys.append(
            {
                "code": code,
                "run": ref.run,
                "scenario": ref.scenario,
                "character": ref.character,
                "method": ref.method,
                "hidden_id": ref.hidden_id,
                "judge": ref.level,
                "shown": ";".join(c.id for c in shown),
                "judge_matches": ";".join(str(i) for i, c in enumerate(shown, 1) if c.judge),
                "similarity": ";".join(f"{c.similarity:.4f}" for c in shown),
            }
        )
    _write_package(out, "То ли это требование — пакет для разметки (T-608)", items)
    _write_csv(
        out / "labels-template.csv",
        ["code", "level", "comment"],
        [{"code": i["code"], "level": "", "comment": ""} for i in items],
    )
    _write_csv(key, list(keys[0]) if keys else ["code"], keys)
    return keys


def _write_package(out: Path, title: str, items: Sequence[dict[str, Any]]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "package.json").write_text(
        json.dumps(items, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    lines = [
        f"# {title}",
        "",
        "Правила — evals/validity/judge-protocol.md. Размечать в терминале: "
        "`uv run reqgraph-evals judge-check label <эта папка> --rater <имя>`, или вписать "
        "f / p / n в копию labels-template.csv.",
        "",
        *RULES,
    ]
    for item in items:
        lines += ["", f"## {item['code']}", "", f"**Эталон.** {item['reference']}", ""]
        shown = item.get("candidates") or item.get("requirements") or []
        lines += [f"{i}. {text}" for i, text in enumerate(shown, 1)]
    (out / "package.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_csv(path: Path, fields: Sequence[str], rows: Iterable[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(fields), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def level_of(value: str) -> str | None:
    """f / p / n or the full words; empty — not labelled yet."""
    v = (value or "").strip().lower()
    if not v:
        return None
    v = SHORT.get(v, v)
    if v not in LEVELS:
        raise ValueError(f"уровень должен быть f, p или n, а не «{value}»")
    return v


def label(package: Path, out: Path, ask: Ask, *, echo: Echo = print) -> int:
    """Ask about every item of the package not labelled yet; the answer is a level, then an
    optional comment («p нет 3 часов»); in the full-list package the numbers of the matching
    requirements follow the level («f 4 17»). «q» stops; every answer is saved at once."""
    items = json.loads((package / "package.json").read_text(encoding="utf-8"))
    full = bool(items) and "requirements" in items[0]
    fields = ["code", "level", "matches", "comment"] if full else ["code", "level", "comment"]
    done = {r["code"]: r for r in _read_csv(out) if level_of(r.get("level", ""))}
    todo = [i for i in items if i["code"] not in done]
    echo(f"к разметке {len(todo)} (уже размечено {len(done)})")
    for number, item in enumerate(todo, 1):
        echo(f"\n[{number}/{len(todo)}] {item['code']}\n  эталон: {item['reference']}")
        shown = item["requirements"] if full else item["candidates"]
        for i, text in enumerate(shown, 1):
            echo(f"  {i}. {text}")
        hint = "f 3 7" if full else "p нет 3 часов"
        question = f"  f — полностью, p — частично, n — нет, q — закончить (пример: {hint}): "
        while True:
            answer = ask(question).strip()
            if answer == "q":
                return len(done)
            row = _answer(item["code"], answer, len(shown), full)
            if row is not None:
                break
            echo("  ответ: f, p или n, затем номера (в полном списке) и комментарий")
        done[item["code"]] = row
        _write_csv(out, fields, [done[i["code"]] for i in items if i["code"] in done])
    return len(done)


def _answer(code: str, answer: str, count: int, full: bool) -> dict[str, str] | None:
    head, _, rest = answer.partition(" ")
    if head not in SHORT:
        return None
    if not full:
        return {"code": code, "level": SHORT[head], "comment": rest.strip()}
    words = rest.split()
    numbers = [w for w in words if w.isdigit()]
    if any(not 1 <= int(n) <= count for n in numbers) or (head != "n") != bool(numbers):
        return None  # a match needs its numbers, «no» has none
    comment = " ".join(w for w in words if not w.isdigit())
    return {"code": code, "level": SHORT[head], "matches": ";".join(numbers), "comment": comment}


def read_labels(path: Path) -> dict[str, str]:
    return {r["code"]: lv for r in _read_csv(path) if (lv := level_of(r.get("level", "")))}


def _full(levels: Iterable[str]) -> list[bool]:
    return [lv == "full" for lv in levels]


def kappa_interval(
    a: Mapping[str, str],
    b: Mapping[str, str],
    codes: Sequence[str],
    *,
    binary: bool,
    clusters: Mapping[str, str] | None = None,
    repeats: int = REPEATS,
    seed: int = SEED,
) -> dict[str, float]:
    """Cohen's kappa of two labellings on `codes` — «fully or not» (what recall counts) or the
    three levels — with its 95% bootstrap interval over references, or over `clusters` (runs)
    when given: references of one run are not independent."""

    def kappa(of: Sequence[str]) -> float:
        x, y = [a[c] for c in of], [b[c] for c in of]
        return cohen_kappa(_full(x), _full(y)) if binary else cohen_kappa(x, y)

    if not codes:
        return {"n": 0, "kappa": 0.0, "agreement": 0.0, "low": 0.0, "high": 0.0}
    rnd = random.Random(seed)
    groups: dict[str, list[str]] = defaultdict(list)
    for c in codes:
        groups[clusters[c] if clusters else c].append(c)
    names = sorted(groups)
    boot = []
    for _ in range(repeats):
        drawn = [c for _ in names for c in groups[rnd.choice(names)]]
        boot.append(kappa(drawn))
    boot.sort()
    x, y = [a[c] for c in codes], [b[c] for c in codes]
    same = agreement(_full(x), _full(y)) if binary else agreement(x, y)
    return {
        "n": len(codes),
        "kappa": round(kappa(codes), 4),
        "agreement": round(same, 4),
        "low": round(boot[int(0.025 * len(boot))], 4),
        "high": round(boot[min(len(boot) - 1, int(0.975 * len(boot)))], 4),
    }


def consensus_template(a: Mapping[str, str], b: Mapping[str, str], out: Path) -> int:
    """Every reference both labelled: where they agree the level is filled, where they disagree
    it is empty for the discussion, with both answers beside it. Returns the disagreements."""
    rows, open_ = [], 0
    for code in sorted(a.keys() & b.keys()):
        same = a[code] == b[code]
        open_ += not same
        rows.append(
            {"code": code, "a": a[code], "b": b[code], "level": a[code] if same else "", "note": ""}
        )
    _write_csv(out, ["code", "a", "b", "level", "note"], rows)
    return open_


def agree(
    a: Path,
    b: Path,
    key: Path,
    consensus: Path | None = None,
    *,
    repeats: int = REPEATS,
    seed: int = SEED,
) -> dict[str, Any]:
    """The people with each other; with the consensus — the judge against it, by method and by
    character, the sensitivity by runs and the decision rule of the protocol."""
    first, second = read_labels(a), read_labels(b)
    keys = {r["code"]: r for r in _read_csv(key)}
    codes = sorted(first.keys() & second.keys() & keys.keys())
    runs = {c: keys[c]["run"] for c in codes}
    opt: dict[str, Any] = {"repeats": repeats, "seed": seed}
    result: dict[str, Any] = {
        "labelled": {"a": len(first), "b": len(second), "both": len(codes), "key": len(keys)},
        "humans": kappa_interval(first, second, codes, binary=True, **opt),
        "humans_3": kappa_interval(first, second, codes, binary=False, **opt),
        "humans_by_run": kappa_interval(first, second, codes, binary=True, clusters=runs, **opt),
        "disagreements": sum(first[c] != second[c] for c in codes),
    }
    if consensus is None:
        return result
    agreed = read_labels(consensus)
    missing = [c for c in codes if c not in agreed]
    if missing:
        raise ValueError(f"в общем решении нет уровня у {len(missing)}: {', '.join(missing[:5])}")
    judge = {c: keys[c]["judge"] for c in codes}
    result["judge"] = kappa_interval(judge, agreed, codes, binary=True, **opt)
    result["judge_3"] = kappa_interval(judge, agreed, codes, binary=False, **opt)
    result["judge_by_run"] = kappa_interval(judge, agreed, codes, binary=True, clusters=runs, **opt)
    for field, values in (("method", METHODS), ("character", CHARACTERS)):
        result[f"by_{field}"] = {
            v: kappa_interval(
                judge, agreed, [c for c in codes if keys[c][field] == v], binary=True, **opt
            )
            for v in values
        }
    result["confusion"] = dict(
        Counter(f"{judge[c]}→{agreed[c]}" for c in codes if judge[c] != agreed[c])
    )
    result["rule"] = decide(result)
    return result


def decide(r: Mapping[str, Any]) -> dict[str, bool]:
    """The protocol's rule: the judge fits the S6 matrix only if all three hold."""
    out = {
        "low": r["judge"]["low"] >= KAPPA_LOW,
        "vs_humans": r["judge"]["kappa"] >= r["humans"]["kappa"] - BELOW_HUMANS,
        "methods": all(m["n"] and m["kappa"] >= METHOD_KAPPA for m in r["by_method"].values()),
    }
    out["fits"] = all(out.values())
    return out


def report(r: Mapping[str, Any], outside_result: Mapping[str, Any] | None = None) -> str:
    def k(x: Mapping[str, Any]) -> str:
        return f"{x['kappa']} (95% интервал {x['low']}–{x['high']}, n = {x['n']})"

    lines = [
        "# Проверка судьи (T-608)",
        "",
        "Протокол — evals/validity/judge-protocol.md.",
        "",
        f"- Размечено обоими: {r['labelled']['both']} из {r['labelled']['key']}; "
        f"расхождений людей: {r['disagreements']}.",
        f"- Люди между собой, «полностью или нет»: κ {k(r['humans'])}; по трём уровням: "
        f"κ {k(r['humans_3'])}; бутстреп по прогонам: {k(r['humans_by_run'])}.",
    ]
    if "judge" in r:
        rule = r["rule"]
        yes = {True: "да", False: "нет"}
        lines += [
            f"- Судья против общего решения людей, «полностью или нет»: κ {k(r['judge'])}; "
            f"по трём уровням: κ {k(r['judge_3'])}; бутстреп по прогонам: {k(r['judge_by_run'])}.",
            "",
            "| Метод | κ судьи | 95% интервал | n |",
            "|---|---|---|---|",
            *[
                f"| {m} | {v['kappa']} | {v['low']}–{v['high']} | {v['n']} |"
                for m, v in r["by_method"].items()
            ],
            "",
            "| Характер | κ судьи | 95% интервал | n |",
            "|---|---|---|---|",
            *[
                f"| {m} | {v['kappa']} | {v['low']}–{v['high']} | {v['n']} |"
                for m, v in r["by_character"].items()
            ],
            "",
            "Расхождения судьи с людьми (судья→люди): "
            + (", ".join(f"{p} {n}" for p, n in sorted(r["confusion"].items())) or "нет"),
            "",
            "## Правило решения",
            "",
            f"- нижняя граница κ судьи ≥ {KAPPA_LOW}: {yes[rule['low']]};",
            f"- κ судьи ≥ κ людей − {BELOW_HUMANS}: {yes[rule['vs_humans']]};",
            f"- κ каждого метода ≥ {METHOD_KAPPA}: {yes[rule['methods']]};",
            f"- **судья годится для матрицы S6: {yes[rule['fits']]}.**",
        ]
    if outside_result is not None:
        o = outside_result
        lines += [
            "",
            "## Совпадения вне кандидатов",
            "",
            f"- Эталонов: {o['n']}; совпадение вне кандидатов: {o['outside']} "
            f"({o['share']:.1%}, 95% интервал Уилсона {o['low']:.1%}–{o['high']:.1%}); "
            f"порог {OUTSIDE_SHARE:.0%}: {'пройден' if o['passes'] else 'не пройден'}.",
            f"- Потеряно для recall (человек — полностью, судья — нет, часть совпадения вне "
            f"кандидатов): {o['lost']} ({o['lost_share']:.1%}).",
        ]
    return "\n".join(lines) + "\n"


# --- the full list: what the embedding step loses ---------------------------------------------


def build_full(
    pairs: Path,
    runs: Path,
    out: Path,
    key: Path,
    *,
    hidden: Callable[[str], Sequence[tuple[str, str]]],
    found: Callable[[Path], Sequence[tuple[str, str]]],
    per_method: int = 8,
    seed: int = SEED,
) -> list[dict[str, Any]]:
    """`per_method` references of every method among the runs whose projects are saved in
    `runs/<method>/<scenario>-<character>-r<n>/` — every hidden requirement of the scenario, with
    or without candidates (`hidden(scenario)` gives id and text). The rater sees the reference and
    every requirement of the final graph (`found(project)` gives id and text), shuffled."""
    judged = {(r.run, r.hidden_id): r for r in load(pairs)}
    rnd = random.Random(seed)
    pool: dict[str, list[tuple[str, str, str, Path]]] = defaultdict(list)
    for run in sorted({r.run for r in judged.values()}):
        meta = parse_run(run)
        project = runs / meta["method"] / f"{meta['scenario']}-{meta['character']}-r{meta['rep']}"
        if project.is_dir():
            for hid, text in hidden(meta["scenario"]):
                pool[meta["method"]].append((run, hid, text, project))
    picked = []
    for method in METHODS:
        items = pool.get(method, [])
        picked += rnd.sample(items, min(per_method, len(items)))
    rnd.shuffle(picked)
    items_out, keys = [], []
    for number, (run, hid, text, project) in enumerate(picked, 1):
        code = _code("F", number, len(picked))
        shown = list(found(project))
        rnd.shuffle(shown)
        ref = judged.get((run, hid))
        items_out.append({"code": code, "reference": text, "requirements": [t for _, t in shown]})
        keys.append(
            {
                "code": code,
                "run": run,
                "method": parse_run(run)["method"],
                "hidden_id": hid,
                "judge": ref.level if ref else "none",
                "candidates": ";".join(c.id for c in ref.candidates) if ref else "",
                "judge_matches": ";".join(c.id for c in ref.candidates if c.judge) if ref else "",
                "shown": ";".join(i for i, _ in shown),
            }
        )
    _write_package(out, "Есть ли совпадение во всём списке — пакет для разметки (T-608)", items_out)
    _write_csv(
        out / "labels-template.csv",
        ["code", "level", "matches", "comment"],
        [{"code": i["code"], "level": "", "matches": "", "comment": ""} for i in items_out],
    )
    _write_csv(key, list(keys[0]) if keys else ["code"], keys)
    return keys


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if not n:
        return 0.0, 0.0
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def outside(labels: Path, key: Path) -> dict[str, Any]:
    """Share of references whose match (full or partial) takes a requirement the embeddings did not
    show the judge, and of those lost for recall: the person says «fully», the judge did not."""
    keys = {r["code"]: r for r in _read_csv(key)}
    rows = [r for r in _read_csv(labels) if level_of(r.get("level", "")) and r["code"] in keys]
    count = lost = 0
    for row in rows:
        k = keys[row["code"]]
        shown = k["shown"].split(";")
        ids = {shown[int(n) - 1] for n in row.get("matches", "").split(";") if n}
        out_ = bool(ids - set(filter(None, k["candidates"].split(";"))))
        count += out_
        lost += out_ and level_of(row["level"]) == "full" and k["judge"] != "full"
    n = len(rows)
    low, high = wilson(count, n)
    share = count / n if n else 0.0
    return {
        "n": n,
        "outside": count,
        "share": share,
        "low": low,
        "high": high,
        "lost": lost,
        "lost_share": lost / n if n else 0.0,
        "passes": share <= OUTSIDE_SHARE,
    }
