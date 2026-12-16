"""T-612: recall after k questions — exact from a kept graph, estimated from saved runs."""

import csv
from pathlib import Path

from reqgraph.graph.graph import ArtifactGraph
from reqgraph.graph.patch import GraphPatch
from reqgraph_evals.metrics import budget
from reqgraph_evals.metrics.recall import found_after, question_of, recall_at


def _turn(tmp: str, role: str) -> dict[str, object]:
    return {"op": "add", "kind": "TURN", "tmp_id": tmp, "fields": {"role": role, "text": tmp}}


def _fr(tmp: str) -> dict[str, object]:
    fields = {"title": tmp, "statement": f"Система должна {tmp}."}
    return {"op": "add", "kind": "FR", "tmp_id": tmp, "fields": fields}


def _link(src: str, dst: str) -> dict[str, object]:
    return {"op": "link", "from": src, "rel": "derived_from", "to": dst}


def _interview() -> tuple[ArtifactGraph, dict[str, str]]:
    """A brief, two questions with their answers and three requirements."""
    ops = [
        _turn("b0", "client"),
        _turn("q1", "agent"),
        _turn("a1", "client"),
        _turn("q2", "agent"),
        _turn("a2", "client"),
        _fr("brief"),
        _fr("one"),
        _fr("both"),
        _link("brief", "b0"),
        _link("one", "a1"),
        _link("both", "a1"),
        _link("both", "a2"),
    ]
    result = ArtifactGraph.empty().apply(GraphPatch.model_validate({"ops": ops}), actor="agent")
    return result.graph, result.id_map


def test_an_answer_counts_by_the_question_before_it_and_the_brief_is_question_zero() -> None:
    graph, ids = _interview()
    asked = question_of(graph)
    assert asked == {ids["b0"]: 0, ids["a1"]: 1, ids["a2"]: 2}


def test_a_requirement_is_found_after_the_last_answer_it_comes_from() -> None:
    graph, ids = _interview()
    at = found_after(graph)
    assert at == {ids["brief"]: 0, ids["one"]: 1, ids["both"]: 2}


def test_recall_at_k_counts_a_split_requirement_once_all_its_parts_are_known() -> None:
    at = {"FR-001": 1, "FR-002": 2, "FR-003": 5}
    matched = {"H-001": "FR-001", "H-002": "FR-001, FR-002", "H-003": "FR-003"}
    assert recall_at(matched, at, hidden=4, k=1) == 0.25
    assert recall_at(matched, at, hidden=4, k=2) == 0.5
    assert recall_at(matched, at, hidden=4, k=20) == 0.75
    assert recall_at({}, at, hidden=0, k=6) == 0.0


DIALOG = """# Диалог dev-01 · cooperative · повтор 1

## Вопрос 1 (goals)

- H-001 (goals) — упомянул в общих словах: цель. [тема: цели]

## Вопрос 2 (data)

- H-002 (data) — рассказал: данные. [тема: данные]
- H-001 (goals) — уточнил: цель с числом. [тема: цели]

## Вопрос 3 (rules)

- H-003 (rules) ⚠ — рассказал: правило. [тема: правила]
"""


def test_a_dialog_gives_the_first_question_where_a_requirement_was_told() -> None:
    assert budget.told_at(DIALOG) == {"H-001": 2, "H-002": 2, "H-003": 3}


def test_the_estimate_counts_matched_requirements_told_within_k_questions(tmp_path: Path) -> None:
    name = "results-x"
    reports = tmp_path
    with (reports / f"{name}.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(
            fh,
            [
                "run",
                "scenario",
                "character",
                "method",
                "repeat",
                "turns",
                "recall",
                "hidden",
                "matched",
                "it_level",
                "error",
            ],
        )
        w.writeheader()
        for method in ("M2", "B1"):
            w.writerow(
                {
                    "run": f"dev-01-cooperative-{method}-r1",
                    "scenario": "dev-01",
                    "character": "cooperative",
                    "method": method,
                    "repeat": 1,
                    "turns": 3,
                    "recall": 0.5,
                    "hidden": 4,
                    "matched": 2,
                    "it_level": "3",
                    "error": "",
                }
            )
    labels = reports / "labels"
    labels.mkdir()
    with (labels / f"pairs-{name}.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(
            fh, ["run", "hidden_id", "hidden", "found_id", "found", "similarity", "judge", "level"]
        )
        w.writeheader()
        for method in ("M2", "B1"):
            run = f"dev-01-cooperative-{method}-r1"
            w.writerow(
                {
                    "run": run,
                    "hidden_id": "H-001",
                    "found_id": "FR-001",
                    "judge": "True",
                    "level": "full",
                }
            )
            w.writerow(
                {
                    "run": run,
                    "hidden_id": "H-003",
                    "found_id": "FR-003",
                    "judge": "True",
                    "level": "full",
                }
            )
            w.writerow(
                {
                    "run": run,
                    "hidden_id": "H-002",
                    "found_id": "FR-002",
                    "judge": "False",
                    "level": "partial",
                }
            )
    for method in ("M2", "M1"):  # the one-shot reads the M1 interview of its case
        folder = reports / "dialogs" / name / method
        folder.mkdir(parents=True)
        (folder / "dev-01-cooperative-r1.md").write_text(DIALOG, encoding="utf-8")

    rows = budget.estimate(name, reports=reports, ks=(1, 2, 3))
    m2 = next(r for r in rows if r["method"] == "M2")
    assert (m2["recall_k1"], m2["recall_k2"], m2["recall_k3"]) == (0.0, 0.25, 0.5)
    assert m2["recall"] == 0.5  # the run's own recall stays next to the estimate
    b1 = next(r for r in rows if r["method"] == "B1")
    assert b1["recall_k3"] == 0.5
    md = budget.markdown(rows, ks=(1, 2, 3))
    assert "| M2 | 1 | 0% | 25% | 50% | 50% |" in md
