"""T-805: how ISO-006 behaves on the key of T-804 and on kept dev projects (no network, no LLM).

    python -m reqgraph_evals.iso006 --key <folder of T-804 documents> \
        --projects <folder of a matrix run> --name <name> [--without-roles]

- key: every contradiction of the T-804 key (`<folder>/key.json`) is found when one ISO-006
  finding on the variant names both the twin and its original;
- projects: every `dev-*` project under the folder (all methods), findings per project.

`--without-roles` turns the role filter off: the first version of the check, as measured before
the filter was added (journal 31.12). Test scenarios are never opened: only `dev-*` and garage61.
Writes evals/reports/iso006-<name>.csv (one row per finding) and .md (the summary).
"""

import argparse
import csv
import json
import re
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

from reqgraph.checks import iso
from reqgraph.checks.base import CheckContext, Finding
from reqgraph.graph.store import FileStore

REPORTS = Path(__file__).resolve().parents[1] / "reports"
_ALLOWED = re.compile(r"^(dev-\d+-[a-z]+-r\d+|garage61)$")


def _findings(folder: Path) -> tuple[list[Finding], dict[str, str]]:
    project = FileStore(folder).load()
    found = iso.SameNumbers().run(project.graph, CheckContext(project, offline=True))
    texts = {
        f_id: str(getattr(project.graph.get(f_id), "statement", ""))
        for f in found
        for f_id in f.node_ids
    }
    return found, texts


def _projects(root: Path) -> Iterator[tuple[str, Path]]:
    for folder in sorted(root.glob("*/dev-*")) + sorted(root.glob("dev-*")):
        if not folder.is_dir() or not _ALLOWED.match(folder.name):
            continue
        yield f"{folder.parent.name}/{folder.name}", folder


def measure(key_root: Path, projects_root: Path) -> tuple[dict[str, int], list[dict[str, str]]]:
    rows: list[dict[str, str]] = []
    key = json.loads((key_root / "key.json").read_text(encoding="utf-8"))
    total = hit = 0
    for doc, defects in sorted(key.items()):
        if not _ALLOWED.match(doc):
            raise SystemExit(f"{doc}: не dev и не garage61 — не открываю")
        found, texts = _findings(key_root / doc / "variant")
        pairs = [set(f.node_ids) for f in found]
        for defect in defects:
            if defect["type"] != "contradiction":
                continue
            total += 1
            hit += any({defect["location"][0], defect["partner"][0]} <= p for p in pairs)
        original, texts = _findings(key_root / doc / "original")
        rows += _rows("original T-804", doc, original, texts)
    projects = 0
    held = 0
    for name, folder in _projects(projects_root):
        found, texts = _findings(folder)
        projects += 1
        held += len(found)
        rows += _rows("dev 24.12", name, found, texts)
    summary = {"key_found": hit, "key_total": total, "projects": projects, "findings": held}
    return summary, rows


def _rows(
    source: str, project: str, found: list[Finding], texts: dict[str, str]
) -> list[dict[str, str]]:
    return [
        {
            "source": source,
            "project": project,
            "nodes": " ".join(f.node_ids),
            "message": f.message,
            "first": texts[f.node_ids[0]],
            "second": texts[f.node_ids[1]],
        }
        for f in found
    ]


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m reqgraph_evals.iso006")
    parser.add_argument("--key", type=Path, required=True, help="папка документов T-804 с key.json")
    parser.add_argument("--projects", type=Path, required=True, help="папка прогона матрицы")
    parser.add_argument("--name", required=True)
    parser.add_argument("--without-roles", action="store_true", help="без фильтра ролей")
    args = parser.parse_args()
    if args.without_roles:
        with mock.patch.object(iso, "_actor_heads", lambda graph: set()):
            summary, rows = measure(args.key, args.projects)
    else:
        summary, rows = measure(args.key, args.projects)
    REPORTS.mkdir(exist_ok=True)
    out = REPORTS / f"iso006-{args.name}.csv"
    with out.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, ["source", "project", "nodes", "message", "first", "second"])
        writer.writeheader()
        writer.writerows(rows)
    per = summary["findings"] / max(summary["projects"], 1)
    tuned = sum(r["source"] == "original T-804" for r in rows)
    roles = "выключен" if args.without_roles else "включён"
    md = (
        f"# ISO-006 на ключе T-804 и dev-проектах — {args.name}\n\n"
        f"Фильтр ролей: {roles}. Находки — `{out.name}`.\n\n"
        "| Что | Значение |\n|---|---|\n"
        f"| противоречия ключа T-804 найдены | {summary['key_found']} "
        f"из {summary['key_total']} |\n"
        f"| находок на исходниках T-804 (настройка) | {tuned} |\n"
        f"| проектов прогона | {summary['projects']} |\n"
        f"| находок на них | {summary['findings']} ({per:.2f} на проект) |\n"
    )
    (REPORTS / f"iso006-{args.name}.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
