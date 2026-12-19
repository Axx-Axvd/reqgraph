"""T-613: a blind package of processes for two raters and their agreement."""

import csv
import shutil
from pathlib import Path

from reqgraph.dsl.process import parse_process
from reqgraph.graph.store import FileStore
from reqgraph_evals import blind

GARAGE61 = Path(__file__).resolve().parents[2] / "examples" / "garage61"


def test_a_process_reads_as_steps_in_plain_words() -> None:
    graph = FileStore(GARAGE61).load().graph
    dsl = parse_process(graph.nodes["PRC-01"].dsl)  # type: ignore[union-attr,arg-type]
    text = "\n".join(blind.process_text(dsl))
    assert "Участники: Клиент, Система" in text
    assert "Подтвердить телефон кодом из SMS" in text
    assert "Выбранный слот ещё свободен?" in text
    assert "PRC-01" not in text and "T01" not in text  # no ids for the rater


def test_the_conversation_shows_questions_and_answers_in_order() -> None:
    lines = blind.conversation(FileStore(GARAGE61).load().graph)
    assert lines[0].startswith("**Вопрос 1.**")
    assert lines[1].startswith("**Ответ.**")


def _runs(tmp_path: Path) -> Path:
    runs = tmp_path / "runs"
    for method in ("M1", "B2"):
        shutil.copytree(GARAGE61, runs / method / "dev-01-cooperative-r1")
    return runs


def test_the_package_hides_the_method_and_keeps_the_key_apart(tmp_path: Path) -> None:
    out, key = tmp_path / "models", tmp_path / "key.csv"
    items = blind.build(_runs(tmp_path), out, key, methods=("M1", "B2"), per_method=2, per_run=2)
    assert len(items) == 4 and sorted(i.code for i in items) == ["P01", "P02", "P03", "P04"]
    package = (out / "package.md").read_text(encoding="utf-8")
    assert "## P01" in package and "## P04" in package
    assert "M1" not in package and "B2" not in package and "dev-01" not in package
    with key.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert {r["method"] for r in rows} == {"M1", "B2"} and len(rows) == 4
    with (out / "ratings-template.csv").open(encoding="utf-8") as fh:
        template = list(csv.DictReader(fh))
    assert [r["code"] for r in template] == ["P01", "P02", "P03", "P04"]
    again = blind.build(
        _runs(tmp_path / "x"),
        tmp_path / "m2",
        tmp_path / "k2.csv",
        methods=("M1", "B2"),
        per_method=2,
        per_run=2,
    )
    assert [(i.code, i.method, i.process) for i in again] == [
        (i.code, i.method, i.process) for i in items
    ]  # the seed makes the package the same


def _ratings(path: Path, rows: list[list[str]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["code", *blind.CRITERIA, "comment"])
        w.writerows([[*r, ""] for r in rows])
    return path


def test_agreement_of_two_raters_with_an_interval(tmp_path: Path) -> None:
    rows = [
        ["P01", "2", "2", "1", "н/п", "2", "1"],
        ["P02", "0", "1", "2", "2", "0", "2"],
        ["P03", "1", "2", "2", "0", "2", "2"],
    ]
    a = _ratings(tmp_path / "a.csv", rows)
    same = blind.agree(a, _ratings(tmp_path / "b.csv", rows))
    assert same["kappa"] == 1.0 and same["low"] == 1.0 and same["pairs"] == 17
    other = [r[:] for r in rows]
    other[1][1] = "2"  # one disagreement
    differ = blind.agree(a, _ratings(tmp_path / "c.csv", other))
    assert 0 < differ["kappa"] < 1 and differ["low"] <= differ["kappa"] <= differ["high"]
    assert set(differ["by_criterion"]) == set(blind.CRITERIA)
    assert differ["scores"]["P01"] == round(
        ((2 + 2 + 1 + 2 + 1) / 10 + (2 + 2 + 1 + 2 + 1) / 10) / 2, 4
    )
