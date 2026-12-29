"""T-605: what the S6 report puts next to its conclusions, from saved files only."""

import csv
import json
from pathlib import Path

import pytest
from reqgraph_evals.metrics import context, report

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "evals" / "reports"


def _dialog(root: Path, method: str, case: str, client: list[str]) -> None:
    folder = root / method / case / "interview"
    folder.mkdir(parents=True)
    turns = []
    for i, text in enumerate(client):
        turns.append({"id": f"TURN-{2 * i + 1:04d}", "role": "agent", "text": "Вопрос?"})
        turns.append({"id": f"TURN-{2 * i + 2:04d}", "role": "client", "text": text})
    (folder / "transcript.jsonl").write_text(
        "\n".join(json.dumps(t, ensure_ascii=False) for t in turns) + "\n", encoding="utf-8"
    )


def test_retracts_count_client_turns_and_a_retraction_wins_over_a_gap(tmp_path: Path) -> None:
    _dialog(
        tmp_path,
        "M2",
        "dev-01-cooperative-r1",
        [
            "Записываются по телефону.",
            "Не знаю, вы что-то перепутали — я такого не говорил.",  # both lists: retract wins
            "Пока не решил.",
        ],
    )
    _dialog(tmp_path, "B3", "dev-01-cooperative-r1", ["Да, так и есть."])
    rows = {r["method"]: r for r in context.retracts(tmp_path)}
    assert rows["M2"] == {
        "method": "M2",
        "case": "dev-01-cooperative-r1",
        "client_turns": 3,
        "retract_turns": 1,
        "gap_turns": 1,
        "retract_ids": "TURN-0004",
    }
    assert rows["B3"]["retract_turns"] == 0
    path = tmp_path / "retract.csv"
    context.write_retracts(list(rows.values()), path)
    summary = context.retract_summary(path)
    assert summary["M2"] == {"runs": 1, "with_retract": 1, "share": 1.0}
    assert summary["B3"]["with_retract"] == 0


def test_the_saved_dev_files_give_the_numbers_of_the_journal() -> None:
    """Journal 29.12 and plan 4a: 1 of 45 dialogs with a retraction (M2), B1 ~16% shared."""
    back = context.retract_summary(REPORTS / "sim-retract-2026-12-29.csv")
    assert sum(v["with_retract"] for v in back.values()) == 1 and back["M2"]["with_retract"] == 1
    shared = context.shared_summary(REPORTS / "budget-2026-12-24-polza-dev-shared.csv")
    assert shared["B1"] == {"matched": 113, "shared": 18, "share": pytest.approx(0.1593)}
    pilot = context.pilot(
        REPORTS / "results-2026-11-04-free-t306-human-dev01.csv",
        REPORTS / "results-2026-11-04-free-t306-sim-dev01.csv",
    )
    assert (pilot["human_recall"], pilot["sim_recall"]) == (0.0, 0.8)
    expert = context.expert_summary(ROOT / "evals/validity/expert/expert-reqexpert.csv")
    assert expert["verdict"] == "rework" and set(expert["scores"]) == {
        "trace",
        "impact",
        "complete",
        "clear",
    }


def test_a_report_without_the_files_says_which_flag_is_missing() -> None:
    text = "\n".join(report._context_lines({}))
    for flag in ("--pilot", "--budget", "--retracts", "--expert"):
        assert flag in text


def test_a_budget_file_without_shared_rows_is_said_so_not_as_missing(tmp_path: Path) -> None:
    """After T-602 `budget --exact` writes no shared rows for the sealed test references."""
    budget = tmp_path / "budget.csv"
    budget.write_text("section,name,k,n,mean,sd,min,max,wins,losses,ties,short,mean_no_fallback\n")
    assert context.shared_summary(budget) is None
    retract = tmp_path / "retract.csv"
    context.write_retracts([], retract)
    assert context.retract_summary(retract) is None
    text = "\n".join(
        report._context_lines({}, {"budget": budget.as_posix(), "retracts": retract.as_posix()})
    )
    assert "нет строк засчёта" in text and "нет прогонов" in text


def test_pilot_files_of_different_cases_are_refused(tmp_path: Path) -> None:
    head = "run,scenario,character,recall,recall_partial,turns,error\n"
    human, sim = tmp_path / "h.csv", tmp_path / "s.csv"
    human.write_text(head + "a,dev-01,cooperative,0,0.3,15,\n", encoding="utf-8")
    sim.write_text(head + "b,dev-02,cooperative,0.8,0.9,13,\n", encoding="utf-8")
    with pytest.raises(ValueError, match="разные случаи"):
        context.pilot(human, sim)


def test_shared_matches_counts_references_whose_found_node_serves_another() -> None:
    from reqgraph_evals.metrics.recall import shared_matches

    assert shared_matches({}) == 0
    assert shared_matches({"H-1": "FR-001", "H-2": "FR-002"}) == 0
    assert shared_matches({"H-1": "FR-001, FR-003", "H-2": "FR-003", "H-3": "FR-004"}) == 2


def test_the_column_written_at_scoring_gives_the_budget_numbers_on_dev() -> None:
    """The harness counts 4a from `Recall.matched` when it scores a run; rebuilt from the saved
    judge pairs of the dev run of 24.12 the same count gives budget-*.csv exactly."""
    from reqgraph_evals import scenario as scenario_files
    from reqgraph_evals.metrics.recall import shared_matches

    results = list(
        csv.DictReader((REPORTS / "results-2026-12-24-polza-dev-shared.csv").open(encoding="utf-8"))
    )
    pairs = list(
        csv.DictReader(
            (REPORTS / "labels/pairs-results-2026-12-24-polza-dev-shared.csv").open(
                encoding="utf-8"
            )
        )
    )
    in_brief = {
        s: {h.id for h in scenario_files.load_scenario(s).hidden.requirements if h.in_brief}
        for s in {r["scenario"] for r in results}
    }
    scenario_of = {r["run"]: r["scenario"] for r in results}
    matched: dict[str, dict[str, set[str]]] = {r["run"]: {} for r in results}
    for p in pairs:
        full = p["judge"] == "True" and p["level"] == "full"
        if full and p["hidden_id"] not in in_brief[scenario_of[p["run"]]]:
            matched[p["run"]].setdefault(p["hidden_id"], set()).add(p["found_id"])
    rows = [
        {
            **r,
            "matched_shared": str(
                shared_matches({h: ", ".join(f) for h, f in matched[r["run"]].items()})
            ),
        }
        for r in results
    ]
    budget = context.shared_summary(REPORTS / "budget-2026-12-24-polza-dev-shared.csv")
    assert context.shared_from_results(rows) == budget


def test_results_csv_carries_the_column() -> None:
    from reqgraph_evals.metrics import harness

    assert "matched_shared" in harness.RESULT_FIELDS
