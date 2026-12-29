"""What the first k questions gave (T-321), from saved dialogs and judged pairs."""

from pathlib import Path

from reqgraph_evals.questions import found_in_full, markdown, questions, summarize

DIALOG = """# Диалог dev-01 · cooperative

## Вопрос 1 (exceptions)

**Интервьюер:** Что делать в сбоях, например, если врач заболел?

**Заказчик:** Переносим записи.

- H-011 (exceptions) — рассказал: Если врач заболел, регистратор переносит его записи.
- H-012 (exceptions) — упомянул: Регистратор отмечает неявку.

## Вопрос 2 (exceptions)

**Интервьюер:** Что ещё может пойти не так?

**Заказчик:** Неявки.

- H-012 (exceptions) — рассказал: Регистратор отмечает неявку.

## Вопрос 3 (data)

**Интервьюер:** Какие данные хранит система?

**Заказчик:** ФИО и телефон.

- H-015 (data) — рассказал: О пациенте хранятся ФИО и телефон.
"""


def test_questions_keep_the_area_the_text_and_what_was_told() -> None:
    qs = questions(DIALOG, "M2")
    assert [(q.number, q.area, q.told) for q in qs] == [
        (1, "exceptions", 1),
        (2, "exceptions", 1),
        (3, "data", 1),
    ]
    assert qs[0].text.startswith("Что делать в сбоях")
    assert [q.area for q in questions(DIALOG, "B3")] == ["goals", "stakeholders", "scenarios"]


def test_told_found_and_flawed_after_k(tmp_path: Path) -> None:
    folder = tmp_path / "M2"
    folder.mkdir()
    (folder / "dev-01-cooperative-r1.md").write_text(DIALOG, encoding="utf-8")
    found = {"dev-01-cooperative-M2-r1": {"H-011", "H-015"}}
    hidden = {"dev-01": ["H-011", "H-012", "H-015", "H-020"]}
    (t,) = summarize(tmp_path, found, hidden, ["M2"], k=2).values()
    # within 2 answers: H-011 told in full, H-012 mentioned then told; H-015 only after the third
    assert (t.hidden, t.told, t.found, t.asked, t.flawed) == (4, 2, 1, 2, 1)
    assert dict(t.first) == {"exceptions": [1]}  # only the first question about an area
    text = markdown({"M2": t}, 2, "results-x")
    assert "| M2 | 50.0% | 25.0% | 50.0% | 1 из 2 |" in text


def test_a_verdicts_file_gives_the_level_of_one_variant(tmp_path: Path) -> None:
    path = tmp_path / "verdicts.csv"
    path.write_text(
        "run,hidden_id,level_k3,level_k10\nr1,H-001,full,partial\nr1,H-002,partial,full\n",
        encoding="utf-8",
    )
    assert found_in_full(path, "level_k10") == {"r1": {"H-002"}}
    assert found_in_full(path, "level_k3") == {"r1": {"H-001"}}
