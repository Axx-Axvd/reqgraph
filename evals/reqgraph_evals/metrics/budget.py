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
from collections import defaultdict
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
