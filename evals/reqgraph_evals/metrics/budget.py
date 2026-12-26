"""recall after k questions for a matrix already run (T-612), without new interviews.

The graphs of old runs were not kept, so the exact measure (`recall.found_after`, the requirement's
derived_from turns) is not available for them. The estimate puts together what was saved:
- the judged pairs (`labels/pairs-<name>.csv`): which hidden requirements the system found fully;
- the dialogs (`dialogs/<name>/<method>/<case>.md`): after which question the simulated client told
  each of them.

A hidden requirement counts at k when it was found and told within the first k answers. That is an
estimate, and an optimistic one for long interviews: the Analyst wrote the requirement having seen
the whole interview, not its first k answers. B1, the one-shot, reads the M1 interview of its case,
so its timing comes from the M1 dialog."""

import csv
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from reqgraph_evals.metrics.recall import KS

REPORTS = Path(__file__).resolve().parents[2] / "reports"

QUESTION = re.compile(r"^## Вопрос (\d+)\b")
TOLD = re.compile(r"^- (H-\d+) \([^)]*\)(?: ⚠)? — ([^:]+):")
FULL = {"рассказал", "уточнил", "поправил число"}  # the modes that give the whole requirement
DIALOG_OF = {"B1": "M1"}  # the one-shot has no interview of its own


def told_at(dialog: str) -> dict[str, int]:
    """The first question after which the client had told each hidden requirement in full; one only
    mentioned in general words counts from that mention."""
    question = 0
    full: dict[str, int] = {}
    any_mode: dict[str, int] = {}
    for line in dialog.splitlines():
        if m := QUESTION.match(line):
            question = int(m.group(1))
        elif m := TOLD.match(line):
            hid, mode = m.group(1), m.group(2).strip()
            any_mode.setdefault(hid, question)
            if mode in FULL:
                full.setdefault(hid, question)
    return {hid: full.get(hid, q) for hid, q in any_mode.items()}


def _case(run: str, method: str) -> str:
    """dev-01-cooperative-it0-M2-r1 → dev-01-cooperative-it0-r1."""
    return run.replace(f"-{method}-", "-")


def estimate(name: str, *, reports: Path = REPORTS, ks: Sequence[int] = KS) -> list[dict[str, Any]]:
    """One row per run of `results-…` (`name` without .csv): the estimate of recall after each k
    and the run's own recall."""
    with (reports / f"{name}.csv").open(encoding="utf-8") as fh:
        runs = [r for r in csv.DictReader(fh) if not r.get("error")]
    found: dict[str, set[str]] = defaultdict(set)
    with (reports / "labels" / f"pairs-{name}.csv").open(encoding="utf-8") as fh:
        for p in csv.DictReader(fh):
            if p["judge"] == "True" and p["level"] == "full":
                found[p["run"]].add(p["hidden_id"])
    rows = []
    for r in runs:
        method = r["method"]
        dialog = reports / "dialogs" / name / DIALOG_OF.get(method, method)
        path = dialog / f"{_case(r['run'], method)}.md"
        if not path.exists():
            continue
        told = told_at(path.read_text(encoding="utf-8"))
        hidden = int(r["hidden"])
        row: dict[str, Any] = {
            "run": r["run"],
            "scenario": r["scenario"],
            "character": r["character"],
            "method": method,
            "it_level": r.get("it_level", "3"),
            "turns": int(r["turns"]),
            "hidden": hidden,
        }
        for k in ks:
            hits = sum(1 for h in found[r["run"]] if h in told and told[h] <= k)
            row[f"recall_k{k}"] = round(hits / hidden, 4) if hidden else 0.0
        row["recall"] = float(r["recall"])
        rows.append(row)
    return rows


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def by_method(
    rows: Sequence[Mapping[str, Any]], ks: Sequence[int] = KS
) -> dict[str, dict[str, float]]:
    """Means per method, in the order the methods first appear."""
    out: dict[str, dict[str, float]] = {}
    for method in dict.fromkeys(r["method"] for r in rows):
        mine = [r for r in rows if r["method"] == method]
        out[method] = {"runs": len(mine), "recall": _mean([r["recall"] for r in mine])}
        for k in ks:
            out[method][f"recall_k{k}"] = _mean([r[f"recall_k{k}"] for r in mine])
    return out


def markdown(rows: Sequence[Mapping[str, Any]], ks: Sequence[int] = KS) -> str:
    means = by_method(rows, ks)
    head = " | ".join(f"после {k}" for k in ks)
    lines = [
        "# recall после k вопросов — оценка по сохранённым диалогам (T-612)",
        "",
        "Скрытое требование засчитывается на шаге k, если судья нашёл его полностью и заказчик "
        "рассказал его в первых k ответах (по диалогу). Это оценка: Analyst записывал требование, "
        "видя всё интервью, поэтому у длинных интервью она завышена. Кроме того, в парах судьи не "
        "записано, взято ли совпавшее требование со слов заказчика или это допущение Analyst, "
        "поэтому на полной длине интервью оценка бывает выше «своего recall». B1 — по интервью M1 "
        "того же случая. «Свой recall» — из results.csv прогона. Сравнивать методы между собой при "
        "одном k; точные значения дают новые прогоны (колонки recall_k* в results.csv).",
        "",
        f"| Метод | Прогонов | {head} | свой recall |",
        "|---" * (len(ks) + 3) + "|",
    ]
    for method, m in means.items():
        cells = " | ".join(f"{m[f'recall_k{k}']:.0%}" for k in ks)
        lines.append(f"| {method} | {int(m['runs'])} | {cells} | {m['recall']:.0%} |")
    return "\n".join(lines) + "\n"


def write(rows: Sequence[Mapping[str, Any]], path: Path) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


# The exact measure (T-612). Runs scored since T-612 carry recall_k* in results.csv: a hidden
# requirement counts at k once every found requirement that matched it is derived from the first k
# client answers (`recall.found_after` on the final graph). The functions below only read that
# file and the judge's pairs; they add the spread over cases, paired differences per case and a
# line chart, no new interviews and no tests of the hypotheses (that is `stats compare`, T-614).

PAIRS = (("M2", "B3"), ("M2", "M1"), ("M1", "B2"))
MAIN_KS = (12, 30)  # H1a at the questionnaire's length, H1b at the S6 limit (analysis-plan.md)
COLORS = ("#1f5fbf", "#c0392b", "#2e8b57", "#8e44ad", "#d68910", "#555555")
DASHES = ("", "6 3", "2 3", "8 3 2 3", "4 4", "1 2")
TUNING = {  # how much tuning each method got on dev (09_eval, «Методы сравнения»; docs/journal.md)
    "M2": "больше всех: интервьюер с покрытием настраивался на dev — T-305 (29.10), T-318 (17.11), "
    "T-319 (18.11) приняты; T-317 (две попытки, 17–18.11) и T-320 (22.11) отвергнуты; плюс общие "
    "с M1 промпты агентов",
    "M1": "промпты агентов (T-311–T-314, 03.11); интервьюер без покрытия сам не настраивался — "
    "в T-305 он был только базой для сравнения (решение автора 26.12)",
    "B1": "промпт Analyst — общий с M1 и M2; свой промпт one-shot поправлен один раз, чтобы "
    "процессы не отбрасывались (T-405, 04–07.11, коммит 2b01e6e)",
    "B2": "промпты агентов — общие с M1 (T-311–T-314); своей настройки нет",
    "B3": "анкета из 12 вопросов написана один раз (T-405, 03.11) и не менялась; конвейер — общий "
    "с M1",
}
JOURNAL = {  # the journal entries behind TUNING, by heading
    "M2": [
        "2026-10-29 · T-305: интервьюер без повторов",
        "2026-11-17 · T-318: замер «до» и «после» — правка принята",
        "2026-11-17 · T-317: замер «до» и «после» — правка интервьюера отвергнута",
        "2026-11-18 · T-317, попытка 2: замер шума и «после» — правка отвергнута",
        "2026-11-18 · T-319: глубина интервью — замер «после», правка принята",
        "2026-11-22 · T-320: вопросы простым языком — правка отвергнута",
    ],
    "M1": [
        "2026-11-03 · T-311: разброс Analyst на одном брифе",
        "2026-11-03 · T-313: атомарные требования у Analyst",
        "2026-11-03 · T-314: ограничения в ТЗ по типу",
    ],
    "B1": [
        "2026-11-04 · T-405 и T-406: пробные прогоны после исправлений",
        "2026-11-07 · Матрица dev-v1-cheap: первый полный прогон на dev",
    ],
    "B2": ["2026-11-03 · T-405: бейзлайны B1, B2, B3 в матрице"],
    "B3": ["2026-11-03 · T-405: бейзлайны B1, B2, B3 в матрице"],
}


def failed(name: str, *, reports: Path = REPORTS) -> int:
    """How many runs of `results-…` ended with an error: `exact` leaves them out."""
    with (reports / f"{name}.csv").open(encoding="utf-8") as fh:
        return sum(1 for r in csv.DictReader(fh) if r.get("error"))


def exact(name: str, *, reports: Path = REPORTS, ks: Sequence[int] = KS) -> list[dict[str, Any]]:
    """The runs of `results-…` (`name` without .csv) without an error, with their recall_k*."""
    with (reports / f"{name}.csv").open(encoding="utf-8") as fh:
        runs = [r for r in csv.DictReader(fh) if not r.get("error")]
    rows = []
    for r in runs:
        row: dict[str, Any] = {
            "run": r["run"],
            "scenario": r["scenario"],
            "character": r["character"],
            "method": r["method"],
            "repeat": int(r.get("repeat") or 1),
            "turns": int(r["turns"]),
            "hidden": int(r["hidden"]),
            "matched": int(r["matched"]),
            "recall": float(r["recall"]),
            "fallback_calls": int(r.get("fallback_calls") or 0),
            "rescored": r.get("rescored") == "True",
            # roles where the fallback answered: "role=primary+fallback" (ADR-017)
            "fallback_roles": [m for m in r.get("models", "").split("; ") if "+" in m],
        }
        for k in ks:
            if not r.get(f"recall_k{k}"):
                raise ValueError(f"{r['run']}: нет recall_k{k} — прогон посчитан до T-612")
            row[f"recall_k{k}"] = float(r[f"recall_k{k}"])
        rows.append(row)
    return rows


def _stats(values: Sequence[float]) -> dict[str, float]:
    n = len(values)
    mean = _mean(values)
    sd = (sum((v - mean) ** 2 for v in values) / (n - 1)) ** 0.5 if n > 1 else 0.0
    return {
        "n": n,
        "mean": round(mean, 4),
        "sd": round(sd, 4),
        "min": min(values),
        "max": max(values),
    }


def spread(rows: Sequence[Mapping[str, Any]], ks: Sequence[int] = KS) -> dict[str, dict[str, Any]]:
    """Per method: n, mean, sample sd, min and max of recall_k* and of the run's own recall, and
    how many runs asked fewer than k questions (their recall_k is that of the final graph)."""
    out: dict[str, dict[str, Any]] = {}
    for method in dict.fromkeys(r["method"] for r in rows):
        mine = [r for r in rows if r["method"] == method]
        out[method] = {"recall": _stats([r["recall"] for r in mine])}
        for k in ks:
            out[method][f"recall_k{k}"] = _stats([r[f"recall_k{k}"] for r in mine])
            out[method][f"short_k{k}"] = sum(r["turns"] < k for r in mine)
    return out


def paired(rows: Sequence[Mapping[str, Any]], a: str, b: str, metric: str) -> dict[str, Any]:
    """a − b per common case (scenario × character × repeat): the differences, their mean, wins,
    losses and ties of a; and the mean without cases where a fallback model answered in either."""
    of = {
        m: {(r["scenario"], r["character"], r["repeat"]): r for r in rows if r["method"] == m}
        for m in (a, b)
    }
    common = [key for key in of[a] if key in of[b]]
    diffs = [round(of[a][key][metric] - of[b][key][metric], 4) for key in common]
    backup = [bool(of[a][key]["fallback_calls"] or of[b][key]["fallback_calls"]) for key in common]
    clean = [d for d, f in zip(diffs, backup, strict=True) if not f]
    return {
        "a": a,
        "b": b,
        "metric": metric,
        "cases": [(s, c, d) for (s, c, _), d in zip(common, diffs, strict=True)],
        "n": len(diffs),
        "mean": round(_mean(diffs), 4),
        "wins": sum(d > 0 for d in diffs),
        "losses": sum(d < 0 for d in diffs),
        "ties": sum(d == 0 for d in diffs),
        "fallback": sum(backup),
        "mean_no_fallback": round(_mean(clean), 4),
    }


def shared_matches(
    pairs: Sequence[Mapping[str, str]],
    *,
    in_brief: Mapping[str, set[str]],
    matched: Mapping[str, int],
) -> dict[str, dict[str, Any]]:
    """Per run: how many hidden requirements outside the brief, matched fully, share a found node
    with another one (analysis-plan.md, 4a). The pairs do not say whether a match rests on an
    assumption of the Analyst, so the matches are rebuilt from the pairs; `exact` — the rebuilt
    count equals `matched` of results.csv, otherwise `shared` is an upper bound."""
    found: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for p in pairs:
        full = p["judge"] == "True" and p["level"] == "full"
        if full and p["hidden_id"] not in in_brief.get(p["run"], set()):
            found[p["run"]][p["hidden_id"]].add(p["found_id"])
    out: dict[str, dict[str, Any]] = {}
    for run, count in matched.items():
        mine = found.get(run, {})
        uses: dict[str, int] = defaultdict(int)
        for ids in mine.values():
            for i in ids:
                uses[i] += 1
        shared = sum(any(uses[i] > 1 for i in ids) for ids in mine.values())
        out[run] = {"shared": shared, "rebuilt": len(mine), "exact": len(mine) == count}
    return out


def line_svg(
    series: Mapping[str, Sequence[float]],
    ks: Sequence[int] = KS,
    *,
    title: str = "recall после k вопросов, средние по случаям",
) -> str:
    """A line per method, k on the x axis at its own scale, recall 0–100% on the y axis; plain SVG
    without libraries (colour and dash differ, so it reads in grey too)."""
    w, h, left, right, top, bottom = 640, 400, 60, 110, 40, 50
    pw, ph = w - left - right, h - top - bottom
    lo, hi = min(ks), max(ks)

    def x(k: float) -> float:
        return left + (k - lo) / (hi - lo) * pw if hi > lo else left + pw / 2

    def y(v: float) -> float:
        return top + (1 - v) * ph

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" font-family="sans-serif" font-size="12">',
        f'<rect width="{w}" height="{h}" fill="white"/>',
        f'<text x="{w / 2}" y="22" text-anchor="middle" font-size="14">{title}</text>',
    ]
    for tick in range(0, 101, 20):
        ty = y(tick / 100)
        out.append(
            f'<line x1="{left}" y1="{ty:.1f}" x2="{left + pw}" y2="{ty:.1f}" stroke="#ddd"/>'
        )
        out.append(f'<text x="{left - 6}" y="{ty + 4:.1f}" text-anchor="end">{tick}%</text>')
    for k in ks:
        out.append(
            f'<line x1="{x(k):.1f}" y1="{top}" x2="{x(k):.1f}" y2="{top + ph}" stroke="#eee"/>'
        )
        out.append(f'<text x="{x(k):.1f}" y="{top + ph + 18}" text-anchor="middle">{k}</text>')
    out.append(
        f'<text x="{left + pw / 2}" y="{h - 8}" text-anchor="middle">число вопросов k</text>'
    )
    out.append(
        f'<line x1="{left}" y1="{top + ph}" x2="{left + pw}" y2="{top + ph}" stroke="black"/>'
    )
    out.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + ph}" stroke="black"/>')
    for i, (method, values) in enumerate(series.items()):
        color, dash = COLORS[i % len(COLORS)], DASHES[i % len(DASHES)]
        points = " ".join(f"{x(k):.1f},{y(v):.1f}" for k, v in zip(ks, values, strict=True))
        style = f' stroke-dasharray="{dash}"' if dash else ""
        out.append(
            f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2"{style}/>'
        )
        for k, v in zip(ks, values, strict=True):
            out.append(f'<circle cx="{x(k):.1f}" cy="{y(v):.1f}" r="3" fill="{color}"/>')
        ly = top + 10 + i * 20
        out.append(
            f'<line x1="{left + pw + 12}" y1="{ly}" x2="{left + pw + 40}" y2="{ly}" '
            f'stroke="{color}" stroke-width="2"{style}/>'
        )
        out.append(f'<text x="{left + pw + 46}" y="{ly + 4}">{method}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def exact_chart(rows: Sequence[Mapping[str, Any]], ks: Sequence[int] = KS) -> str:
    """The chart of the report: mean recall_k per method."""
    series = {m: [st[f"recall_k{k}"]["mean"] for k in ks] for m, st in spread(rows, ks).items()}
    return line_svg(series, ks)


def _pct(v: float) -> str:
    return f"{v * 100:.0f}%"


def _pp(v: float) -> str:
    return f"{v * 100:+.1f}"


def exact_markdown(
    name: str,
    rows: Sequence[Mapping[str, Any]],
    *,
    shared: Mapping[str, Mapping[str, Any]],
    ks: Sequence[int] = KS,
    chart: str | None = None,
    failed: int = 0,
) -> str:
    """The T-612 report on one results file: what it is computed from, the means and spread per
    method, paired differences at k = 12 and 30, the limits of the measure and the tuning."""
    stem = name.removeprefix("results-")
    chart = chart or f"budget-{stem}.svg"
    s = spread(rows, ks)
    methods = list(s)
    per_method = Counter(r["method"] for r in rows)
    scenarios = sorted({r["scenario"] for r in rows})
    rescored = [r["run"] for r in rows if r["rescored"]]
    backup = [r["run"] for r in rows if r["fallback_calls"]]
    n_min = min(per_method.values()) if per_method else 0
    lines = [
        f"# recall после k вопросов по графам прогона {stem} (T-612)",
        "",
        (
            f"> **dev-сценариев: {len(scenarios)}, n={n_min} на метод — не вывод по H1, только "
            "проверка инструмента и риск.** Проверка гипотез — только на 12 test-сценариях S6 "
            "(`evals/validity/analysis-plan.md`); здесь нет p и интервалов как вывода."
            if all(sc.startswith("dev-") for sc in scenarios)
            else f"> **Сценариев: {len(scenarios)} (не только dev), n={n_min} на метод — "
            "описательный отчёт.** Проверка гипотез — по плану анализа "
            "(`evals/validity/analysis-plan.md`, `reqgraph-evals stats`), не этой командой."
        ),
        "",
        f"Прогонов с ошибкой исключено: {failed}. Правило плана анализа для упавших прогонов "
        "(0 по метрике) здесь не применяется: отчёт описательный.",
        "",
        f"Воспроизвести: `uv run reqgraph-evals budget {name} --exact` (без сети). "
        f"Посчитано из `evals/reports/{name}.csv` (колонки `recall_k*`, `turns`, `recall`, "
        f"`matched`, `fallback_calls`, `rescored`) и `evals/reports/labels/pairs-{name}.csv` "
        "(совпадения судьи, для раздела «один узел — несколько эталонов»); `in_brief` — из "
        "`hidden.yaml` dev-сценариев. Рядом: `budget-"
        + stem
        + ".csv` (те же числа) и `"
        + chart
        + "` (график).",
        "",
        "## Как считается recall после k",
        "",
        "Харнес (`metrics/harness.py`, `RecallEvaluator`) сопоставляет эталон с **конечным** "
        "графом прогона один раз (эмбеддинги → судья). Для каждого найденного требования "
        "`recall.found_after` берёт номер вопроса последней реплики заказчика, из которой оно "
        "выведено (`derived_from`; бриф — вопрос 0). `recall_at` засчитывает скрытое требование на "
        "шаге k, если все совпавшие с ним узлы выведены из первых k ответов. Отсюда:",
        "",
        "- это не «граф после каждого ответа», а конечный граф с отметкой, из каких ответов "
        "выведен каждый узел: текст узла — конечный (Analyst мог уточнить его позже), а узел, "
        "выведенный из раннего ответа, но записанный позже, засчитывается на раннем шаге;",
        "- если интервью короче k (закончилось само или анкета B3 из 12 вопросов), все "
        "`found_after` ≤ числа вопросов, и recall_k равен recall последнего графа — "
        "столбцы «раньше k» ниже считают такие прогоны;",
        "- в `matched` входят только требования со слов заказчика, у каждого есть `derived_from` "
        "на реплику, поэтому recall_k при k ≥ длины интервью равен «своему» recall (в этом файле — "
        + (
            "во всех прогонах"
            if all(r[f"recall_k{max(ks)}"] == r["recall"] for r in rows)
            else "не во всех прогонах, см. таблицу"
        )
        + ").",
        "",
        "## Средние по методам",
        "",
        "Среднее по случаям (сценарий × характер), в скобках min–max и ст. откл. (выборочное).",
        "",
        "| Метод | Прогонов | " + " | ".join(f"после {k}" for k in ks) + " | конечный recall |",
        "|---" * (len(ks) + 3) + "|",
    ]

    def cell(st: Mapping[str, float]) -> str:
        return f"{_pct(st['mean'])} ({_pct(st['min'])}–{_pct(st['max'])}; {st['sd'] * 100:.0f})"

    for m in methods:
        cells = " | ".join(cell(s[m][f"recall_k{k}"]) for k in ks)
        lines.append(f"| {m} | {per_method[m]} | {cells} | {cell(s[m]['recall'])} |")
    lines += [
        "",
        f"![recall от числа вопросов]({chart})",
        "",
        "### Прогоны, закончившиеся раньше k",
        "",
        "Число прогонов метода, где вопросов меньше k; их recall_k — recall последнего графа.",
        "",
        "| Метод | " + " | ".join(f"k={k}" for k in ks) + " | длины интервью |",
        "|---" * (len(ks) + 2) + "|",
    ]
    for m in methods:
        turns = ", ".join(str(r["turns"]) for r in rows if r["method"] == m)
        shorts = " | ".join(str(s[m][f"short_k{k}"]) for k in ks)
        lines.append(f"| {m} | {shorts} | {turns} |")
    lines += [
        "",
        "## Парные разности при одинаковом k",
        "",
        "a − b по общим случаям (сценарий × характер), в процентных пунктах; «лучше / хуже / "
        "поровну» — число случаев, где a выше, ниже, равен b; «короче k» — сколько прогонов a и b "
        "задали меньше k вопросов (их значение — recall последнего графа). Описательно: без p, без "
        "вывода. В плане анализа на этих парах стоят H1a (M2 − B3, k=12) и H1b (M2 − M1, k=30); "
        "M1 − B2 там — H2/H3 по другой мере (T-613), здесь — только recall для полноты.",
        "",
        "| Разность | k | Случаев | Среднее, п. п. | лучше / хуже / поровну | короче k (a / b) "
        "| без запасной модели |",
        "|---|---|---|---|---|---|---|",
    ]
    diffs = {(a, b, k): paired(rows, a, b, f"recall_k{k}") for a, b in PAIRS for k in MAIN_KS}
    for (a, b, k), d in diffs.items():
        if not d["n"]:
            continue
        nf = (
            f"{_pp(d['mean_no_fallback'])} ({d['n'] - d['fallback']} сл.)" if d["fallback"] else "—"
        )
        lines.append(
            f"| {a} − {b} | {k} | {d['n']} | {_pp(d['mean'])} | {d['wins']} / {d['losses']} / "
            f"{d['ties']} | {s[a][f'short_k{k}']} / {s[b][f'short_k{k}']} | {nf} |"
        )
    shown = [d for d in diffs.values() if d["n"]]
    if shown:
        lines += [
            "",
            "По случаям, п. п.:",
            "",
            "| Сценарий | Характер | "
            + " | ".join(f"{d['a']} − {d['b']}, k={d['metric'][8:]}" for d in shown)
            + " |",
            "|---" * (len(shown) + 2) + "|",
        ]
        for sc, ch, _ in shown[0]["cases"]:
            values = []
            for d in shown:
                match = [v for s2, c2, v in d["cases"] if (s2, c2) == (sc, ch)]
                values.append(_pp(match[0]) if match else "—")
            lines.append(f"| {sc} | {ch} | " + " | ".join(values) + " |")
    lines += [
        "",
        "## Ограничения и учёт особых прогонов",
        "",
        "- **Один найденный узел может засчитаться нескольким эталонам** (решение автора 24.12, "
        "план анализа, 4а): правило recall не меняется. Доля совпадений «полностью» (вне брифа), "
        "у которых общий найденный узел с другим эталоном:",
        "",
        "| Метод | таких / совпавших | доля |",
        "|---|---|---|",
    ]
    for m in methods:
        mine = [r for r in rows if r["method"] == m]
        got = [shared[r["run"]] for r in mine if r["run"] in shared]
        if not got:
            lines.append(f"| {m} | — | — |")
            continue
        n_shared = sum(g["shared"] for g in got)
        total = sum(r["matched"] for r in mine)
        bound = "" if all(g["exact"] or not g["shared"] for g in got) else " (оценка сверху)"
        share = n_shared / total if total else 0.0
        lines.append(f"| {m} | {n_shared} / {total} | {share:.0%}{bound} |")
    lines += [
        "",
        "  Совпадения восстановлены из пар судьи; где их число не равно `matched` (часть опиралась "
        "на допущения Analyst), в таблице — оценка сверху; если в таком прогоне общих узлов нет, "
        "число точное.",
        f"- **rescored (прогонов: {len(rescored)}):** "
        + (", ".join(f"`{r}`" for r in rescored) or "нет")
        + ". Метрики пересчитаны по сохранённым проектам тем же кодом (journal прогона); "
        "recall_k у них из того же конечного графа, они входят в таблицы наравне с остальными.",
        "- **Запасная модель (прогонов: "
        + str(len(backup))
        + "):** "
        + (
            ", ".join(
                f"`{r['run']}` ({', '.join(r['fallback_roles']) or 'роль не записана'})"
                for r in rows
                if r["fallback_calls"]
            )
            or "нет"
        )
        + ". По плану анализа (4) такой прогон в S6 повторяется; в dev-прогоне повтора не было, "
        "прогон оставлен, а разности с ним показаны и без него (столбец «без запасной модели»)."
        + (
            " B1 читает стенограмму M1 того же случая, но его собственные вызовы шли без запаса."
            if any(r["method"] == "M1" for r in rows if r["fallback_calls"])
            and not any(r["method"] == "B1" for r in rows if r["fallback_calls"])
            and any(r["method"] == "B1" for r in rows)
            else ""
        ),
        "- Один прогон на случай: разброс одного случая (недетерминизм модели и провайдера) не "
        "измерен; разброс в таблице — между сценариями и характерами.",
        "",
        "## Сколько настройки получил каждый метод",
        "",
        "Из `docs/tech-design/09_eval.md` («Методы сравнения») и записей `docs/journal.md`. Вся "
        "настройка — на dev-сценариях (тех же, что здесь), поэтому dev-числа завышают методы, "
        "которые настраивали больше (прежде всего M2).",
        "",
    ]
    for m in methods:
        if m in TUNING:
            refs = "; ".join(f"«{j}»" for j in JOURNAL.get(m, []))
            lines.append(f"- **{m}** — {TUNING[m]}. Journal: {refs}.")
    return "\n".join(lines) + "\n"


def exact_csv(
    rows: Sequence[Mapping[str, Any]],
    path: Path,
    ks: Sequence[int] = KS,
    *,
    shared: Mapping[str, Mapping[str, Any]] | None = None,
) -> None:
    """Every number of the report in long form: means and spread, runs shorter than k, paired
    differences, and per method the matches sharing a found node (`n` — matched, `mean` — their
    share, `short` — the shared ones)."""
    s = spread(rows, ks)
    fields = [
        "section",
        "name",
        "k",
        "n",
        "mean",
        "sd",
        "min",
        "max",
        "wins",
        "losses",
        "ties",
        "short",
        "mean_no_fallback",
    ]
    out: list[dict[str, Any]] = []
    for m, st in s.items():
        for k in ks:
            out.append(
                {
                    "section": "recall",
                    "name": m,
                    "k": k,
                    **st[f"recall_k{k}"],
                    "short": st[f"short_k{k}"],
                }
            )
        out.append({"section": "recall", "name": m, "k": "final", **st["recall"]})
    for a, b in PAIRS:
        for k in MAIN_KS:
            d = paired(rows, a, b, f"recall_k{k}")
            if d["n"]:
                out.append(
                    {
                        "section": "diff",
                        "name": f"{a}-{b}",
                        "k": k,
                        "n": d["n"],
                        "mean": d["mean"],
                        "wins": d["wins"],
                        "losses": d["losses"],
                        "ties": d["ties"],
                        "mean_no_fallback": d["mean_no_fallback"],
                    }
                )
    for m in s:
        mine = [r for r in rows if r["method"] == m and r["run"] in (shared or {})]
        if mine and shared is not None:
            total = sum(r["matched"] for r in mine)
            n_shared = sum(shared[r["run"]]["shared"] for r in mine)
            share = round(n_shared / total, 4) if total else 0.0
            out.append(
                {
                    "section": "shared",
                    "name": m,
                    "k": "",
                    "n": total,
                    "mean": share,
                    "short": n_shared,
                }
            )
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fields)
        writer.writeheader()
        writer.writerows(out)
