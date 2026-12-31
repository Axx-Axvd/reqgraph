"""T-806 (vague.py): the loss of the vague client split from a kept dialog and judged pairs."""

import csv
from pathlib import Path

from reqgraph_evals import vague

DIALOG = """# Диалог dev-01 · vague

## Вопрос 1 (scenarios)

- H-013 (scenarios) — упомянул в общих словах: Запись. [тема]
- H-014 (scenarios) ⚠ — рассказал: Отмена. [тема]

## Вопрос 2 (scenarios)

- H-013 (scenarios) — уточнил: Запись. [тема]

## Не рассказано

- H-015 (scenarios) — рассказал: так в хвосте не пишут, но и не читается
"""


def test_the_loss_splits_into_untold_general_and_written(tmp_path: Path) -> None:
    folder = tmp_path / "dialogs" / "M2"
    folder.mkdir(parents=True)
    (folder / "dev-01-vague-r1.md").write_text(DIALOG, encoding="utf-8")
    (folder / "test-01-vague-r1.md").write_text(DIALOG, encoding="utf-8")  # never read
    pairs = tmp_path / "pairs.csv"
    with pairs.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            ["run", "hidden_id", "hidden", "found_id", "found", "similarity", "judge", "level"]
        )
        w.writerow(["dev-01-vague-M2-r1", "H-013", "", "FR-001", "", "0.9", "True", "partial"])
        w.writerow(["dev-01-vague-M2-r1", "H-013", "", "FR-002", "", "0.9", "True", "full"])
        w.writerow(["dev-01-vague-M2-r1", "H-014", "", "FR-003", "", "0.9", "False", "none"])
    items = vague.items(tmp_path / "dialogs", pairs)
    assert {i.method for i in items} == {"M2"} and all(i.character == "vague" for i in items)
    states = {(i.state, i.first_general, i.level) for i in items}
    assert ("full", True, 2) in states  # H-013: general first, then details, written in full
    assert ("full", False, 0) in states  # H-014: told at once, not written
    assert all(
        i.state == "untold"
        for i in items
        if not i.first_general and i.level == 0 and i.state != "full"
    )
    text = vague.table({"t": items}) + vague.by_path({"t": items}, ["M2"])
    assert "| t | M2 | vague |" in text and "сначала в общих словах" in text
