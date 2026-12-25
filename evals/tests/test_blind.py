"""T-613: a blind package of processes for two raters and their agreement."""

import csv
import json
import shutil
from pathlib import Path

from reqgraph.dsl.process import parse_process
from reqgraph.graph.store import FileStore
from reqgraph_evals import blind
from reqgraph_evals.cli import app
from typer.testing import CliRunner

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
    assert "### P01" in package and "### P04" in package and "## Разговор R01" in package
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


def test_the_package_has_a_page_and_counts_empty_processes_apart(tmp_path: Path) -> None:
    out, key = tmp_path / "models", tmp_path / "models" / ".key.csv"
    items = blind.build(_runs(tmp_path), out, key, methods=("M1", "B2"), per_method=2, per_run=2)
    page = (out / "package.html").read_text(encoding="utf-8")
    assert all(f'data-code="{i.code}"' in page for i in items)
    assert "M1" not in page and "B2" not in page and "dev-01" not in page
    assert '"steps"' in page and "/*CRITERIA*/" not in page and "<!--ITEMS-->" not in page
    assert "http" not in page.split("<script>")[1]  # works offline: nothing fetched
    sample = json.loads((out / ".sample.json").read_text(encoding="utf-8"))
    assert sample["methods"]["M1"]["runs"] == 1 and sample["methods"]["M1"]["empty"] == 0
    assert sample["methods"]["M1"]["processes"] >= 2


def test_a_ratings_file_with_wrong_marks_or_codes_is_refused(tmp_path: Path) -> None:
    good = [["P01", "2", "1", "0", "н/п", "2", "2"], ["P02", "1", "1", "1", "1", "1", "1"]]
    path = _ratings(tmp_path / "a.csv", good)
    assert set(blind.read_ratings(path, ["P01", "P02"])) == {"P01", "P02"}
    bad = _ratings(tmp_path / "b.csv", [["P01", "3", "1", "0", "н/п", "да", "2"]])
    try:
        blind.read_ratings(bad, ["P01", "P02"])
    except blind.RatingsError as exc:
        message = str(exc)
    else:
        raise AssertionError("a wrong mark must be refused")
    assert "«3»" in message and "«да»" in message and "P02" in message
    twice = _ratings(tmp_path / "c.csv", [good[0], good[0]])
    try:
        blind.read_ratings(twice)
    except blind.RatingsError as exc:
        assert "второй раз" in str(exc)
    else:
        raise AssertionError("a code twice must be refused")


def test_excel_bom_and_empty_cells_are_read_and_named(tmp_path: Path) -> None:
    path = tmp_path / "excel.csv"
    path.write_text(
        "code,steps,actors,order,branches,invented,clear,comment\nP01,2,,1,н/п,2,2,\n",
        encoding="utf-8-sig",
    )
    assert blind.read_ratings(path, ["P01"])["P01"]["actors"] == ""
    assert blind.blanks(path) == ["P01 actors"]
    assert blind.unrated({"P02": {c: "" for c in blind.CRITERIA}}) == ["P02"]


def test_a_criterion_raters_read_differently_is_dropped_from_the_score(tmp_path: Path) -> None:
    rows_a, rows_b = [], []
    for i in range(1, 11):
        mark = str(i % 3)
        flip = str((i + 1) % 3)  # «clear» never agrees
        rows_a.append([f"P{i:02d}", mark, mark, mark, mark, mark, mark])
        rows_b.append([f"P{i:02d}", mark, mark, mark, mark, mark, flip])
    r = blind.agree(_ratings(tmp_path / "a.csv", rows_a), _ratings(tmp_path / "b.csv", rows_b))
    assert r["dropped"] == ["clear"] and r["by_criterion"]["steps"] == 1.0
    assert r["scores"]["P01"] == 0.5  # five criteria of 1 each, «clear» left out
    assert r["usable"] is (r["low"] >= 0.4)


def test_methods_are_compared_by_the_difference_of_means_with_an_interval() -> None:
    scores = {f"P{i:02d}": (0.9 if i <= 6 else 0.5) + (i % 2) * 0.05 for i in range(1, 13)}
    key = {
        code: ("M1" if int(code[1:]) <= 6 else "B2", f"run-{(int(code[1:]) + 1) // 2}")
        for code in scores
    }  # two processes per run
    c = blind.compare(scores, key)
    assert c["n"] == {"M1": 6, "B2": 6} and c["runs"] == {"M1": 3, "B2": 3}
    assert c["difference"] == round(c["mean"]["M1"] - c["mean"]["B2"], 4)
    assert 0 < c["low"] <= c["difference"] <= c["high"]
    try:
        blind.compare(scores, {code: ("M1", run) for code, (_, run) in key.items()})
    except ValueError as exc:
        assert "B2" in str(exc)
    else:
        raise AssertionError("both methods are needed")


def test_the_bootstrap_draws_runs_so_processes_of_one_run_move_together() -> None:
    # within a run both processes agree, runs differ: drawing runs keeps the pairs together,
    # so the interval is wider than when processes are drawn one by one
    values = [1.0, 1.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0]
    scores = {f"P{i:02d}": v for i, v in enumerate(values * 2, 1)}
    by_run = {
        code: ("M1" if i <= 8 else "B2", f"r{(i + 1) // 2}") for i, code in enumerate(scores, 1)
    }
    by_process = {code: (m, code) for code, (m, _) in by_run.items()}
    runs, processes = blind.compare(scores, by_run), blind.compare(scores, by_process)
    assert runs["difference"] == processes["difference"] == 0.0
    assert runs["runs"]["M1"] == 4 and processes["runs"]["M1"] == 8
    assert runs["high"] - runs["low"] > processes["high"] - processes["low"]


def test_a_rater_checks_the_file_and_the_key_opens_only_in_compare(tmp_path: Path) -> None:
    out, key = tmp_path / "models", tmp_path / "models" / ".key.csv"
    items = blind.build(_runs(tmp_path), out, key, methods=("M1", "B2"), per_method=2, per_run=2)
    rows = [[i.code, "2", "2", "1", "н/п", "2", "1"] for i in items]
    rows[0][2] = ""
    a = _ratings(tmp_path / "ratings-a.csv", rows)
    template = out / "ratings-template.csv"
    runner = CliRunner()
    ok = runner.invoke(app, ["blind", "check", str(a), "--template", str(template)])
    assert ok.exit_code == 0 and f"{items[0].code} actors" in ok.output
    short = _ratings(tmp_path / "ratings-b.csv", rows[:2])
    refused = runner.invoke(app, ["blind", "check", str(short), "--template", str(template)])
    assert refused.exit_code == 1
    compared = runner.invoke(
        app,
        [
            "blind",
            "compare",
            str(a),
            str(a),
            "--key",
            str(key),
            "--template",
            str(template),
            "--out",
            str(tmp_path),
        ],
    )
    assert compared.exit_code == 0, compared.output
    assert "Разница M1 − B2" in compared.output
    assert "по прогонам" in compared.output and "(H3)" in compared.output


def test_the_report_adds_a_weighted_kappa_and_applicability_disputes(tmp_path: Path) -> None:
    rows = [
        ["P01", "2", "2", "1", "н/п", "2", "1"],
        ["P02", "0", "1", "2", "2", "0", "2"],
        ["P03", "1", "2", "2", "0", "2", "2"],
    ]
    other = [r[:] for r in rows]
    other[0][4] = "2"  # «branches»: н/п against a mark
    other[1][1] = "1"  # «steps»: 0 against 1, one step apart
    r = blind.agree(_ratings(tmp_path / "a.csv", rows), _ratings(tmp_path / "b.csv", other))
    assert r["applicability"] == {c: int(c == "branches") for c in blind.CRITERIA}
    assert r["kappa"] < r["weighted_kappa"] < 1  # one step apart counts as half a disagreement
    same = blind.agree(tmp_path / "a.csv", tmp_path / "a.csv")
    assert same["weighted_kappa"] == 1.0 and set(same["applicability"].values()) == {0}


def test_weighted_kappa_counts_two_steps_as_a_whole_disagreement() -> None:
    from reqgraph_evals.metrics.agreement import weighted_kappa

    assert weighted_kappa([0, 1, 2], [0, 1, 2], 3) == 1.0
    near = weighted_kappa([0, 1, 2, 2], [0, 1, 2, 1], 3)
    far = weighted_kappa([0, 1, 2, 2], [0, 1, 2, 0], 3)
    assert far < near < 1


def test_a_conversation_is_shown_once_with_its_processes(tmp_path: Path) -> None:
    out, key = tmp_path / "models", tmp_path / "models" / ".key.csv"
    items = blind.build(_runs(tmp_path), out, key, methods=("M1", "B2"), per_method=2, per_run=2)
    package = (out / "package.md").read_text(encoding="utf-8")
    assert package.count("## Разговор R") == 2  # two runs, each conversation once
    by_run: dict[tuple[str, str], list[str]] = {}
    for i in items:
        by_run.setdefault((i.method, i.run), []).append(i.code)
    for codes in by_run.values():  # the codes of one conversation follow each other
        numbers = sorted(int(c[1:]) for c in codes)
        assert numbers == list(range(numbers[0], numbers[0] + len(numbers)))
    page = (out / "package.html").read_text(encoding="utf-8")
    assert page.count('class="conv"') == 2 and page.count('class="item"') == 4
