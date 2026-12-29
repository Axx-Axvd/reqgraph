"""What the S6 report puts next to its conclusions (T-605, analysis plan sections 2 and 4a), from
saved data only, no LLM:

- the matches that share one found node with another reference, by method (4a): read from the
  `shared` rows of `budget-<name>.csv` (`reqgraph-evals budget … --exact`);
- the runs where the simulated client takes back its own words, by method: the client turns of the
  saved dialogs matched by the same list as SRS appendix C (`standards/open_questions.yaml`);
- the gap between the simulator and a person from the T-306 pilot: recall of the two results files;
- the specialist's verdict of T-607: the form file of `reqgraph-evals expert`."""

from __future__ import annotations

import csv
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from reqgraph.standards.content import open_patterns

RETRACT_FIELDS = ["method", "case", "client_turns", "retract_turns", "gap_turns", "retract_ids"]


def retracts(root: Path) -> list[dict[str, Any]]:
    """Per saved run `<root>/<method>/<case>/interview/transcript.jsonl`: client turns, turns
    taking back what was said, turns not decided yet (retract wins when both match)."""
    patterns = open_patterns()
    rows = []
    for transcript in sorted(root.glob("*/*/interview/transcript.jsonl")):
        case = transcript.parent.parent
        client = [
            t
            for line in transcript.read_text(encoding="utf-8").splitlines()
            if line.strip() and (t := json.loads(line)).get("role") == "client"
        ]
        back = [t["id"] for t in client if patterns["retract"].search(t.get("text", ""))]
        gaps = [
            t for t in client if t["id"] not in back and patterns["gap"].search(t.get("text", ""))
        ]
        rows.append(
            {
                "method": case.parent.name,
                "case": case.name,
                "client_turns": len(client),
                "retract_turns": len(back),
                "gap_turns": len(gaps),
                "retract_ids": " ".join(back),
            }
        )
    return rows


def write_retracts(rows: Sequence[Mapping[str, Any]], path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, RETRACT_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def retract_summary(path: Path) -> dict[str, dict[str, Any]] | None:
    """Per method: saved runs and how many of them have a client turn that takes words back;
    None for a file with no runs."""
    out: dict[str, dict[str, Any]] = {}
    for r in _read(path):
        m = out.setdefault(r["method"], {"runs": 0, "with_retract": 0})
        m["runs"] += 1
        m["with_retract"] += int(r["retract_turns"]) > 0
    for m in out.values():
        m["share"] = round(m["with_retract"] / m["runs"], 6) if m["runs"] else None
    return out or None


def shared_summary(path: Path) -> dict[str, dict[str, Any]] | None:
    """Per method from budget-<name>.csv: full matches, how many share a found node, the share.
    None when the file has no `shared` rows: `budget --exact` leaves sealed test references out."""
    out = {
        r["name"]: {
            "matched": int(r["n"]),
            "shared": int(r["short"] or 0),
            "share": float(r["mean"]),
        }
        for r in _read(path)
        if r["section"] == "shared"
    }
    return out or None


def shared_from_results(rows: Sequence[Mapping[str, str]]) -> dict[str, dict[str, Any]] | None:
    """The same per method from the `matched_shared` column that the harness writes when it
    scores a run (results of the final matrix); runs without the column or failed are skipped."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r.get("matched_shared") in ("", None) or r.get("error"):
            continue
        m = out.setdefault(r["method"], {"matched": 0, "shared": 0})
        m["matched"] += int(r["matched"])
        m["shared"] += int(r["matched_shared"])
    for m in out.values():
        m["share"] = round(m["shared"] / m["matched"], 4) if m["matched"] else 0.0
    return out or None


def pilot(human: Path, simulated: Path) -> dict[str, Any]:
    """T-306: the same case answered by a person and by the simulator; recall of each."""

    def runs(path: Path) -> list[dict[str, str]]:
        return [r for r in _read(path) if not r.get("error")]

    people, sims = runs(human), runs(simulated)
    if not people or not sims:
        raise ValueError("в файлах пилота T-306 нет прогонов без ошибки")

    def mean(rows: Sequence[Mapping[str, str]], key: str) -> float:
        return round(sum(float(r[key]) for r in rows) / len(rows), 6)

    if {r["scenario"] + r["character"] for r in people} != {
        r["scenario"] + r["character"] for r in sims
    }:
        raise ValueError("в файлах пилота T-306 разные случаи: нужен один сценарий и характер")
    return {
        "case": people[0]["run"],
        "human_recall": mean(people, "recall"),
        "sim_recall": mean(sims, "recall"),
        "human_partial": mean(people, "recall_partial"),
        "sim_partial": mean(sims, "recall_partial"),
        "human_turns": mean(people, "turns"),
        "sim_turns": mean(sims, "turns"),
        "sources": [human.name, simulated.name],
    }


def expert_summary(path: Path) -> dict[str, Any]:
    """T-607: scores of the four points, remarks by importance, the verdict of the specialist."""
    from reqgraph_evals.expert import read_form

    rows = read_form(path)
    severity = Counter(r["severity"] for r in rows if r["kind"] == "remark")
    verdict = next((r["score"] for r in rows if r["kind"] == "summary"), "")
    return {
        "scores": {r["criterion"]: int(r["score"]) for r in rows if r["kind"] == "score"},
        "remarks": {k: severity.get(k, 0) for k in ("critical", "major", "minor")},
        "verdict": verdict,
        "source": path.name,
    }
