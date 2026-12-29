"""Labelling pages (T-608, T-609, T-308): what a page carries and that its files are read back."""

import csv
import json
import re
import shutil
from pathlib import Path

from reqgraph_evals import judgecheck, labelpage
from reqgraph_evals.scenario import SCENARIOS, load_scenario

VALIDITY = Path(__file__).resolve().parents[1] / "validity"


def spec_of(page: str) -> dict:
    match = re.search(r"const SPEC = (\{.*?\});\n", page, re.S)
    assert match, "the page has no spec"
    return json.loads(match.group(1))


def test_judge_page_carries_the_package_and_nothing_of_the_key() -> None:
    for name, columns in (
        ("judge", ["code", "level", "comment"]),
        ("judge-full", ["code", "level", "matches", "comment"]),
    ):
        package = VALIDITY / name
        page = labelpage.judge_page(package)
        spec = spec_of(page)
        items = json.loads((package / "package.json").read_text(encoding="utf-8"))
        assert spec["columns"] == columns
        template = (package / "labels-template.csv").read_text(encoding="utf-8").splitlines()[0]
        assert template.split(",") == columns  # the file is the template filled in
        assert [i["code"] for i in spec["items"]] == [i["code"] for i in items]
        assert spec["matches"] is (name == "judge-full")
        # blind: only the codes, the reference and the requirements the package already shows
        assert set().union(*(i.keys() for i in spec["items"])) == {
            "code",
            "blocks",
            "list",
            "listTitle",
        }
        for word in ("judge_matches", "method", "hidden_id", '"run"'):
            assert word not in page
        assert "f — полностью" in spec["intro"]  # the rules of package.md word for word
        assert "<script" not in json.dumps(spec)  # «<» of the data is escaped in the page


def test_a_file_the_page_gives_is_read_by_judge_check(tmp_path: Path) -> None:
    # the same columns and values the page's csv() writes
    path = tmp_path / "labels-a.csv"
    path.write_text(
        'code,level,matches,comment\nF001,full,2;7,\nF002,none,,"нет ""числа"""\nF003,,,\n',
        encoding="utf-8",
    )
    assert judgecheck.read_labels(path) == {"F001": "full", "F002": "none"}


def test_extra_page_shows_answers_and_the_card_not_who_answered(tmp_path: Path) -> None:
    sheet = tmp_path / "extra-sheet.csv"
    with sheet.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["code", "scenario", "question", "answer", "extra", "comment"])
        w.writerow(["A0001", "dev-01", "Сколько врачей?", "Пятеро.", "", ""])
    spec = spec_of(labelpage.extra_page(sheet))
    assert spec["columns"] == ["code", "extra", "comment"]
    assert spec["items"][0]["blocks"][1] == ["Ответ", "Пятеро."]
    assert "dev-01" in spec["cards"] and spec["cards"]["dev-01"][1][0] == "Бриф"
    assert "who" not in json.dumps(spec["items"])


def test_groups_page_lists_unlabelled_and_its_file_is_written_back(tmp_path: Path) -> None:
    root = tmp_path / "scenarios"
    shutil.copytree(SCENARIOS / "dev-01", root / "dev-01")
    path = root / "dev-01" / "hidden.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text(re.sub(r"(H-00[12],.*), group: \w+\}", r"\1}", text), encoding="utf-8")
    spec = spec_of(labelpage.groups_page(["dev-01"], root=root))
    assert [i["code"] for i in spec["items"]] == ["dev-01/H-001", "dev-01/H-002"]
    assert "typical" not in json.dumps(spec["items"])  # labels of the others are not shown
    answers = tmp_path / "groups-a.csv"
    answers.write_text(
        "scenario,id,group,comment\ndev-01,H-001,unique,\ndev-01,H-002,t,\n", encoding="utf-8"
    )
    assert labelpage.apply_groups(answers, root=root) == {"typical": 1, "unique": 1}
    groups = {r.id: r.group for r in load_scenario("dev-01", root).hidden.requirements}
    assert groups["H-001"] == "unique" and groups["H-002"] == "typical"


def test_committed_pages_are_built_from_the_packages() -> None:
    for name in ("judge", "judge-full"):
        page = VALIDITY / name / "page.html"
        assert page.read_text(encoding="utf-8") == labelpage.judge_page(VALIDITY / name), (
            f"пересоберите: uv run reqgraph-evals page judge evals/validity/{name}"
        )
