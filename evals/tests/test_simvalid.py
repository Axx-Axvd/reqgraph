"""T-609: people against the simulator — answer features, the comparison and the decision rule."""

import csv
import json
from pathlib import Path

import pytest
from reqgraph_evals import simvalid
from reqgraph_evals.scenario import SealedScenario, load_scenario
from reqgraph_evals.simvalid import Profile, Source, Turn

from .test_interview_eval import simulator

pytestmark = pytest.mark.anyio
REPORTS = Path(__file__).resolve().parents[1] / "reports"
PILOT_HUMAN = (
    REPORTS / "dialogs" / "interview-2026-11-03-human-dev-01-r1" / "dev-01-cooperative-r1.md"
)
PILOT_SIM = REPORTS / "dialogs" / "interview-2026-11-03-free-coverage-t306-sim-dev01"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_numbers_are_normalised() -> None:
    assert simvalid.numbers("до 1 000 записей, 2,5 часа и 20%") == {"1000", "2.5", "20"}


def test_an_answer_is_described_by_the_same_rules_for_a_person_and_the_simulator() -> None:
    f = simvalid.features("Если пациент не пришёл, слот освобождается через 15 минут.", {"15"})
    assert f.number and f.condition and not f.not_understood and f.outside == ()
    assert f.words == 9
    spelled = simvalid.features("Отменить можно не позже чем за три часа.")
    assert spelled.number and spelled.condition
    plain = simvalid.features("Хотим, чтобы всё было удобно и быстро.")
    assert not plain.number and not plain.condition
    lost = simvalid.features("Не знаю, что такое внешние системы.")
    assert lost.not_understood
    extra = simvalid.features("Бюджет 2 млн, срок 6 месяцев.", {"6"})
    assert extra.outside == ("2",)


def test_the_card_numbers_come_from_the_brief_the_persona_and_every_hidden_requirement() -> None:
    known = simvalid.card_numbers(load_scenario("dev-01"))
    assert known and all(n.replace(".", "").isdigit() for n in known)


def test_the_dialog_of_the_pilot_reads_as_turns() -> None:
    turns = simvalid.read_turns(PILOT_HUMAN)
    assert len(turns) == 15 and [t.number for t in turns] == list(range(1, 16))
    assert turns[0].answer.startswith("Я хочу чтобы система работала быстро")
    assert not any(t.answer.startswith("- ") for t in turns)
    assert all(t.question for t in turns)


def test_a_jsonl_log_reads_as_turns(tmp_path: Path) -> None:
    path = tmp_path / "human.jsonl"
    lines = [{"number": 1, "question": "Кто?", "answer": "Регистратор.", "told": []}]
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8")
    assert simvalid.read_turns(path) == [Turn(1, "Кто?", "Регистратор.")]


def _session(human: float, sims: dict[str, float]) -> list[Source]:
    a = Profile(answers=1, number=0.2, words=10)
    out = [Source("human", recall=human, recall_partial=human, answers=a)]
    for c, r in sims.items():
        out.append(Source(c, recall=r, recall_partial=r, answers=Profile(answers=1, number=0.5)))
    return out


def test_the_closest_character_and_the_rule_at_the_threshold() -> None:
    sessions = {
        "S01": _session(0.30, {"cooperative": 0.80, "vague": 0.50, "contradictory": 0.70}),
        "S02": _session(0.40, {"cooperative": 0.90, "vague": 0.55, "contradictory": 0.80}),
        "S03": _session(0.20, {"cooperative": 0.70, "vague": 0.45, "contradictory": 0.60}),
    }
    result = simvalid.compare(sessions, repeats=200)
    vague = result["characters"]["vague"]
    assert vague["delta_recall"] == [20.0, 15.0, 25.0]
    assert result["closest"] == "vague" and result["gap_pp"] == 20.0
    assert result["verdict"] == "основной в S6"  # ≤ 20 п. п. — the rule takes the boundary in
    assert vague["ci_abs_recall"] is not None
    assert result["characters"]["cooperative"]["median_answers"]["number"] == 0.3


def test_over_the_threshold_the_conclusion_is_on_the_simulator() -> None:
    sessions = {"S01": _session(0.0, {"cooperative": 0.8, "vague": 0.5, "contradictory": 0.6})}
    result = simvalid.compare(sessions, repeats=10)
    assert result["closest"] == "vague" and result["verdict"] == "вывод S6 — «на симуляторе»"


def test_a_missing_simulator_run_is_left_out_not_counted_as_zero() -> None:
    sessions = {"S01": _session(0.3, {"cooperative": 0.5})}
    sessions["S01"].append(Source("vague", error="нет прогона симулятора"))
    result = simvalid.compare(sessions, repeats=10)
    assert result["characters"]["vague"]["sessions"] == 0
    assert result["closest"] == "cooperative"


def _manifest(tmp_path: Path, scenario: str = "dev-01") -> Path:
    path = tmp_path / "sessions.csv"
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(simvalid.SESSION_FIELDS)
        writer.writerow(
            [
                "S00",
                "P00",
                "",
                scenario,
                "2026-11-03",
                "1",
                str(REPORTS / "results-2026-11-04-free-t306-human-dev01.csv"),
                "dev-01-cooperative-M2-human-r1",
                str(PILOT_HUMAN),
                str(REPORTS / "results-2026-11-04-free-t306-sim-dev01.csv"),
                str(PILOT_SIM),
                "пилот T-306",
            ]
        )
    return path


def test_the_report_on_the_pilot_session(tmp_path: Path) -> None:
    text, result = simvalid.run(_manifest(tmp_path))
    assert result["characters"]["cooperative"]["delta_recall"] == [80.0]  # journal 04.11
    assert result["characters"]["vague"]["sessions"] == 0  # the pilot ran only one character
    assert "нет прогона симулятора" in text and "| S00 | P00 |" in text


def test_test_scenarios_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="test-сценарии"):
        simvalid.read_sessions(_manifest(tmp_path, "test-01"))
    with pytest.raises(SealedScenario):
        simvalid.card_numbers(load_scenario("test-01"))


def test_the_blind_sheet_hides_who_answered_and_the_marks_open_with_the_key(
    tmp_path: Path,
) -> None:
    rows = simvalid.read_sessions(_manifest(tmp_path))
    out, key = tmp_path / "sheet.csv", tmp_path / ".key.csv"
    items = simvalid.sheet(rows, tmp_path, out, key)
    assert len(items) == 15 + 13  # the person and the cooperative simulator of the pilot
    with out.open(encoding="utf-8") as fh:
        sheet = list(csv.DictReader(fh))
    assert "who" not in sheet[0] and "session" not in sheet[0]
    whos = {i.code: i.who for i in items}
    for r in sheet:  # a person marks: here every answer of the person has an extra fact
        r["extra"] = "да" if whos[r["code"]] == "human" else "нет"
    with out.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(sheet[0]))
        writer.writeheader()
        writer.writerows(sheet)
    shares = simvalid.extra_facts(out, key)
    assert shares["human"] == {"marked": 15, "extra": 1.0}
    assert shares["cooperative"] == {"marked": 13, "extra": 0.0}


async def test_replay_asks_the_simulator_the_persons_questions(tmp_path: Path) -> None:
    turns = [Turn(1, "Как пациент отменяет запись?", "Звонит в регистратуру.")]
    paths = await simvalid.replay(
        turns, "dev-01", tmp_path, characters=("cooperative",), model=simulator(["H-013"])
    )
    replayed = simvalid.read_turns(paths["cooperative"])
    assert [t.question for t in replayed] == [turns[0].question]
    assert replayed[0].answer == "Не позже чем за 3 часа."
    diff = simvalid.paired(turns, {"cooperative": replayed}, set())
    assert diff["cooperative"]["number"] == 1.0 and diff["cooperative"]["questions"] == 1
