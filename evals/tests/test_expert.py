"""T-607: the specialist's page and form (evals/validity/expert-protocol.md)."""

import json
from pathlib import Path

import pytest
from reqgraph_evals import expert

SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>'


def _project(tmp_path: Path) -> tuple[Path, Path]:
    project, docs = tmp_path / "proj", tmp_path / "docs"
    (project / "interview").mkdir(parents=True)
    (project / "brief.md").write_text("# Бриф\n\nКлиника <b>«Улыбка»</b>.\n", encoding="utf-8")
    turns = [
        {"id": "TURN-0001", "role": "client", "text": "Хотим запись на сайте </script>"},
        {"id": "TURN-0002", "role": "agent", "text": "Кто будет работать с системой?"},
    ]
    (project / "interview" / "transcript.jsonl").write_text(
        "\n".join(json.dumps(t, ensure_ascii=False) for t in turns) + "\n", encoding="utf-8"
    )
    (docs / "img").mkdir(parents=True)
    (docs / "img" / "PRC-01.svg").write_text(SVG, encoding="utf-8")
    (docs / "srs.md").write_text(
        "# SRS\n\n## 1 Введение\n\n- **FR-001** Запись\n\n![Рисунок Б.1](img/PRC-01.svg)\n\n"
        "| ФТ | БЦ |\n|---|---|\n| FR-001 | BR-001 |\n",
        encoding="utf-8",
    )
    return project, docs


def test_the_page_is_one_file_with_the_documents_the_talk_and_the_form(tmp_path: Path) -> None:
    project, docs = _project(tmp_path)
    page = expert.render(expert.page_spec(docs, project, case="M2-dev-01"))
    assert "data:image/svg+xml;base64," in page and 'src="img/' not in page  # schemes inside
    assert "\\u003ctable" in page and "FR-001" in page  # a table of the SRS, in the data
    assert "TURN-0001" in page and "Аналитик (система)" in page
    for _, title, _ in expert.CRITERIA:
        assert title in page
    # outside text cannot close the script that carries the data
    assert '</script>"' not in page and "\\u003c/script>" in page
    assert "<script src" not in page and 'src="http' not in page  # nothing from the network
    # the method, the checks and the scenario's hidden requirements are not shown
    assert "M2" not in page.replace("t607:M2-dev-01", "") and "ci-report" not in page


def _form(path: Path, *rows: str) -> Path:
    head = ",".join(expert.COLUMNS)
    path.write_text(head + "\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return path


def test_a_form_reads_back_as_a_summary(tmp_path: Path) -> None:
    rows = expert.read_form(
        _form(
            tmp_path / "expert-a.csv",
            "meta,rater,,,,a,",
            "meta,experience,,,,7,",
            "score,trace,2,,,,",
            "score,impact,1,,,,",
            "score,complete,1,,,,",
            "score,clear,0,,,,",
            'remark,clear,,critical,FR-012,"«быстро», без числа",дать число',
            "remark,clear,,minor,3.4,опечатка,",
            "remark,other,,major,,оформление,",
            "summary,,rework,,,нужна доработка,",
        )
    )
    text = expert.summary(rows)
    assert "| Однозначность | 0 | 1 | 0 | 1 |" in text
    assert "| Другое |  | 0 | 1 | 0 |" in text
    assert "Замечаний всего: 3" in text and "Итог: после доработки" in text


@pytest.mark.parametrize(
    "row",
    ["score,trace,3,,,,", "remark,trace,,,FR-1,нет важности,", "summary,,maybe,,,,", "x,,,,,,"],
)
def test_a_form_with_wrong_values_is_refused(tmp_path: Path, row: str) -> None:
    with pytest.raises(expert.FormError):
        expert.read_form(_form(tmp_path / "bad.csv", row))
