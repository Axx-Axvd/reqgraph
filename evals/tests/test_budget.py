"""T-612: recall after k questions — exact from a kept graph, estimated from saved runs."""

import csv
from pathlib import Path

import pytest
from reqgraph.graph.graph import ArtifactGraph
from reqgraph.graph.patch import GraphPatch
from reqgraph_evals.metrics import budget
from reqgraph_evals.metrics.recall import found_after, question_of, recall_at
from typer.testing import CliRunner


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


# The exact measure (T-612): recall_k* already in results.csv, from the derived_from turns of the
# kept graph; the report adds the spread, paired differences and the chart.

COLUMNS = [
    "run",
    "scenario",
    "character",
    "method",
    "repeat",
    "turns",
    "recall",
    "hidden",
    "matched",
    "recall_k6",
    "recall_k12",
    "recall_k20",
    "recall_k30",
    "recall_k40",
    "fallback_calls",
    "models",
    "rescored",
    "error",
]


def _row(method: str, character: str, turns: int, k: list[float], **extra: object) -> dict:
    return {
        "run": f"dev-01-{character}-{method}-r1",
        "scenario": "dev-01",
        "character": character,
        "method": method,
        "repeat": 1,
        "turns": turns,
        "recall": k[-1],
        "hidden": 10,
        "matched": round(k[-1] * 10),
        **{f"recall_k{n}": v for n, v in zip((6, 12, 20, 30, 40), k, strict=True)},
        "fallback_calls": 0,
        "models": "analyst=a/x",
        "rescored": "False",
        "error": "",
        **extra,
    }


def _results(tmp_path: Path, rows: list[dict]) -> str:
    name = "results-x"
    with (tmp_path / f"{name}.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, COLUMNS)
        w.writeheader()
        w.writerows(rows)
    return name


def _three(tmp_path: Path) -> str:
    return _results(
        tmp_path,
        [
            _row("M2", "cooperative", 30, [0.2, 0.4, 0.6, 0.8, 0.8]),
            _row("M2", "vague", 30, [0.0, 0.2, 0.2, 0.4, 0.4], rescored="True"),
            _row("B3", "cooperative", 12, [0.3, 0.5, 0.5, 0.5, 0.5]),
            _row("B3", "vague", 12, [0.1, 0.2, 0.2, 0.2, 0.2]),
            _row(
                "M1",
                "cooperative",
                9,
                [0.1, 0.3, 0.3, 0.3, 0.3],
                fallback_calls=1,
                models="analyst=a/x; modeler_views=b/y+a/x",
            ),
            _row("M1", "vague", 30, [0.0, 0.1, 0.2, 0.5, 0.5]),
            _row("B2", "vague", 30, [0.0, 0.0, 0.0, 0.1, 0.1], error="boom"),
        ],
    )


def test_exact_rows_come_from_results_without_failed_runs(tmp_path: Path) -> None:
    rows = budget.exact(_three(tmp_path), reports=tmp_path)
    assert [r["method"] for r in rows] == ["M2", "M2", "B3", "B3", "M1", "M1"]
    m2 = rows[0]
    assert (m2["recall_k12"], m2["recall_k30"], m2["turns"]) == (0.4, 0.8, 30)
    assert rows[1]["rescored"] is True and rows[4]["fallback_calls"] == 1


def test_failed_runs_are_counted_and_named_in_the_report(tmp_path: Path) -> None:
    name = _three(tmp_path)
    assert budget.failed(name, reports=tmp_path) == 1
    md = budget.exact_markdown(name, budget.exact(name, reports=tmp_path), shared={}, failed=1)
    assert "Прогонов с ошибкой исключено: 1" in md


def test_the_report_header_says_dev_only_for_dev_scenarios(tmp_path: Path) -> None:
    name = _three(tmp_path)
    rows = budget.exact(name, reports=tmp_path)
    assert "dev-сценариев: 1" in budget.exact_markdown(name, rows, shared={})
    other = [{**r, "scenario": "test-01"} for r in rows]
    header = budget.exact_markdown(name, other, shared={}).splitlines()[2]
    assert "dev-сценари" not in header and "не только dev" in header


def test_spread_gives_mean_sd_range_and_runs_shorter_than_k(tmp_path: Path) -> None:
    rows = budget.exact(_three(tmp_path), reports=tmp_path)
    s = budget.spread(rows)
    assert s["B3"]["recall_k12"] == {"n": 2, "mean": 0.35, "sd": 0.2121, "min": 0.2, "max": 0.5}
    assert s["B3"]["short_k20"] == 2 and s["B3"]["short_k12"] == 0
    assert s["M1"]["short_k12"] == 1 and s["M1"]["short_k30"] == 1  # 9 questions; 30 is the limit
    assert s["M2"]["recall"]["mean"] == 0.6


def test_paired_differences_are_per_case_with_wins_and_losses(tmp_path: Path) -> None:
    rows = budget.exact(_three(tmp_path), reports=tmp_path)
    d = budget.paired(rows, "M2", "B3", "recall_k12")
    assert d["cases"] == [("dev-01", "cooperative", -0.1), ("dev-01", "vague", 0.0)]
    assert (d["n"], d["wins"], d["losses"], d["ties"], d["mean"]) == (2, 0, 1, 1, -0.05)
    m1 = budget.paired(rows, "M2", "M1", "recall_k30")
    assert m1["mean"] == 0.2 and m1["fallback"] == 1
    assert m1["mean_no_fallback"] == -0.1  # without the case where a fallback model answered
    assert budget.paired(rows, "M1", "B2", "recall_k12")["n"] == 0  # B2 failed: no common case


def test_shared_matches_counts_hidden_requirements_sharing_a_found_node() -> None:
    pairs = [
        {"run": "r", "hidden_id": "H-1", "found_id": "FR-1", "judge": "True", "level": "full"},
        {"run": "r", "hidden_id": "H-2", "found_id": "FR-1", "judge": "True", "level": "full"},
        {"run": "r", "hidden_id": "H-2", "found_id": "FR-2", "judge": "True", "level": "full"},
        {"run": "r", "hidden_id": "H-3", "found_id": "FR-3", "judge": "True", "level": "full"},
        {"run": "r", "hidden_id": "H-4", "found_id": "FR-3", "judge": "True", "level": "partial"},
        {"run": "r", "hidden_id": "H-5", "found_id": "FR-3", "judge": "True", "level": "full"},
    ]
    # H-5 is in the brief: not in recall, so it shares nothing
    out = budget.shared_matches(pairs, in_brief={"r": {"H-5"}}, matched={"r": 3})
    assert out["r"] == {"shared": 2, "rebuilt": 3, "exact": True}
    assert (
        budget.shared_matches(pairs, in_brief={"r": set()}, matched={"r": 3})["r"]["exact"] is False
    )


def test_the_chart_is_an_svg_with_a_line_per_method() -> None:
    svg = budget.line_svg({"M2": [0.2, 0.5, 0.7], "B3": [0.3, 0.5, 0.5]}, ks=(6, 12, 20))
    assert svg.startswith("<svg") and svg.rstrip().endswith("</svg>")
    assert svg.count("<polyline") == 2 and ">M2<" in svg and ">B3<" in svg
    assert ">12<" in svg and ">100%<" in svg


def test_the_report_chart_draws_the_means_of_every_method(tmp_path: Path) -> None:
    svg = budget.exact_chart(budget.exact(_three(tmp_path), reports=tmp_path))
    assert svg.count("<polyline") == 3 and ">M1<" in svg and ">40<" in svg


def test_the_exact_report_names_its_sources_and_is_not_a_test_of_h1(tmp_path: Path) -> None:
    name = _three(tmp_path)
    md = budget.exact_markdown(name, budget.exact(name, reports=tmp_path), shared={})
    assert f"uv run reqgraph-evals budget {name} --exact" in md
    assert f"{name}.csv" in md and "не вывод по H1" in md
    assert "| B3 | 2 |" in md and "M2 − B3" in md
    assert "rescored" in md and "`dev-01-cooperative-M1-r1` (modeler_views=b/y+a/x)" in md
    assert "| M2 − B3 | 12 | 2 | -5.0 | 0 / 1 / 1 | 0 / 0 |" in md


def test_budget_exact_writes_the_report_its_numbers_and_the_chart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from reqgraph_evals import cli

    name = _three(tmp_path)
    labels = tmp_path / "labels"
    labels.mkdir()
    with (labels / f"pairs-{name}.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, ["run", "hidden_id", "found_id", "judge", "level"])
        w.writeheader()
        for hid in ("H-001", "H-002"):
            w.writerow(
                {
                    "run": "dev-01-cooperative-M2-r1",
                    "hidden_id": hid,
                    "found_id": "FR-1",
                    "judge": "True",
                    "level": "full",
                }
            )
    monkeypatch.setattr(cli, "REPORTS", tmp_path)
    result = CliRunner().invoke(cli.app, ["budget", name, "--exact"])
    assert result.exit_code == 0, result.output
    md = (tmp_path / "budget-x.md").read_text(encoding="utf-8")
    assert "![recall от числа вопросов](budget-x.svg)" in md
    assert (tmp_path / "budget-x.svg").read_text(encoding="utf-8").startswith("<svg")
    with (tmp_path / "budget-x.csv").open(encoding="utf-8") as fh:
        numbers = list(csv.DictReader(fh))
    diff = next(r for r in numbers if r["section"] == "diff" and r["name"] == "M2-B3")
    assert (diff["k"], diff["mean"], diff["wins"], diff["losses"]) == ("12", "-0.05", "0", "1")
    # H-001 and H-002 share FR-1; the pairs give 2 matches where results.csv has 8: an upper bound
    assert "| M2 | 2 / 12 | 17% (оценка сверху) |" in md
    m2 = next(r for r in numbers if r["section"] == "shared" and r["name"] == "M2")
    assert (m2["n"], m2["mean"], m2["short"]) == ("12", "0.1667", "2")
