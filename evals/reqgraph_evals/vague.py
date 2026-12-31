"""T-806: where the requirements of the vague client are lost — from kept dialogs and judged pairs.

For every hidden requirement outside the brief the dialog (interview.dialog_markdown) says how the
client told it, and the pairs file says whether the project has it in full, partly or not at all.
The loss splits into three parts: never told (no question reached it), told only in general words
(the details were never asked for), told in full but not written in full (the Analyst). No LLM, no
network: it reads what earlier runs kept.

    uv run python -m reqgraph_evals.vague --run <dialogs folder>=<pairs.csv> ... --out <report.md>
"""

import argparse
import csv
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from reqgraph_evals.scenario import SCENARIOS, load_scenario

FULL = ("рассказал", "уточнил", "поправил число")  # interview.MODES of a told item
GENERAL = "упомянул в общих словах"
_ITEM = re.compile(r"^- (H-\d+) \([a-z]+\)(?: ⚠)? — ([^:]+):")
_CASE = re.compile(r"^(dev-\d+)-(cooperative|vague|contradictory)-r(\d+)$")
UNTOLD = "## Не рассказано"  # the tail of a dialog lists what was never told


def told(dialog: str) -> dict[str, list[str]]:
    """Every hidden requirement the dialog names, with the ways it was told, in order."""
    found: dict[str, list[str]] = {}
    for line in dialog.split(UNTOLD)[0].splitlines():
        match = _ITEM.match(line)
        if match:
            found.setdefault(match.group(1), []).append(match.group(2).strip())
    return found


def state(modes: Sequence[str]) -> str:
    """full — told in full at some point; general — only in general words; untold — never."""
    if any(m in FULL for m in modes):
        return "full"
    return "general" if GENERAL in modes else "untold"


def levels(pairs: Path) -> dict[str, dict[str, int]]:
    """run -> hidden id -> the best match: 2 full, 1 partial, 0 none."""
    best: dict[str, dict[str, int]] = {}
    with pairs.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            level = {"full": 2, "partial": 1}.get(row["level"], 0) if row["judge"] == "True" else 0
            run = best.setdefault(row["run"], {})
            run[row["hidden_id"]] = max(run.get(row["hidden_id"], 0), level)
    return best


@dataclass(frozen=True)
class Item:
    method: str
    character: str
    state: str  # full, general, untold
    first_general: bool  # told in general words before the details
    level: int  # 2 full, 1 partial, 0 none


def items(dialogs: Path, pairs: Path, root: Path = SCENARIOS) -> list[Item]:
    """Every hidden requirement outside the brief of every dev dialog under <dialogs>/<method>."""
    best = levels(pairs)
    out: list[Item] = []
    for path in sorted(dialogs.glob("*/*.md")):
        method, match = path.parent.name, _CASE.match(path.stem)
        if match is None:
            continue  # a test scenario or another file: not read
        scenario, character, repeat = match.groups()
        run = best.get(f"{scenario}-{character}-{method}-r{repeat}")
        if run is None:
            continue
        hidden = load_scenario(scenario, root).hidden.requirements
        modes = told(path.read_text(encoding="utf-8"))
        for req in hidden:
            if req.in_brief:
                continue
            seen = modes.get(req.id, [])
            first = bool(seen) and seen[0] == GENERAL
            out.append(Item(method, character, state(seen), first, run.get(req.id, 0)))
    return out


def table(found: Mapping[str, Sequence[Item]]) -> str:
    lines = [
        "| Прогон | Метод | Характер | Требований | Не рассказано | Только в общих словах | "
        "Рассказано полностью | из них записано полностью | частично | нет |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for label, run in found.items():
        groups: dict[tuple[str, str], list[Item]] = {}
        for item in run:
            groups.setdefault((item.method, item.character), []).append(item)
        for (method, character), group in sorted(groups.items()):
            n = len(group)
            c = Counter(i.state for i in group)
            full = [i for i in group if i.state == "full"]
            lv = Counter(i.level for i in full)
            k = len(full) or 1
            lines.append(
                f"| {label} | {method} | {character} | {n} | {c['untold'] / n:.0%} | "
                f"{c['general'] / n:.0%} | {c['full'] / n:.0%} | {lv[2] / k:.0%} | "
                f"{lv[1] / k:.0%} | {lv[0] / k:.0%} |"
            )
    return "\n".join(lines)


def by_path(found: Mapping[str, Sequence[Item]], methods: Sequence[str]) -> str:
    """Told in full: written in full when it came at once and when general words came first."""
    groups: dict[tuple[str, str], list[Item]] = {}
    for run in found.values():
        for item in run:
            if item.state == "full" and item.method in methods:
                way = "сначала в общих словах" if item.first_general else "сразу полностью"
                groups.setdefault((item.character, way), []).append(item)
    lines = [
        "| Характер | Как рассказано | Требований | Записано полностью | частично | нет |",
        "|---|---|---|---|---|---|",
    ]
    for (character, way), group in sorted(groups.items()):
        n = len(group)
        lv = Counter(i.level for i in group)
        lines.append(
            f"| {character} | {way} | {n} | {lv[2] / n:.0%} | {lv[1] / n:.0%} | {lv[0] / n:.0%} |"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m reqgraph_evals.vague", description=__doc__)
    parser.add_argument(
        "--run", action="append", required=True, help="метка=папка диалогов=файл пар судьи"
    )
    parser.add_argument("--methods", default="M2,M1", help="методы второй таблицы")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    found: dict[str, list[Item]] = {}
    for spec in args.run:
        label, dialogs, pairs = spec.split("=", 2)
        found[label] = items(Path(dialogs), Path(pairs))
    text = "\n\n".join([table(found), by_path(found, args.methods.split(","))]) + "\n"
    if args.out is not None:
        args.out.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
