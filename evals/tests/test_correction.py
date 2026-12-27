"""T-608 / T-614: recall corrected for the judge's errors (Rogan–Gladen) — on synthetic data."""

import csv
from pathlib import Path

import pytest
from reqgraph_evals.metrics import correction


def _items(spec: dict[str, tuple[int, int, int, int]]) -> list[correction.Label]:
    """method -> (tp, fn, tn, fp) of the judge against the human, as labels."""
    out = []
    for method, (tp, fn, tn, fp) in spec.items():
        for human, judge, n in (
            (True, True, tp),
            (True, False, fn),
            (False, False, tn),
            (False, True, fp),
        ):
            out += [correction.Label(method=method, human=human, judge=judge)] * n
    return out


def _rows(values: dict[tuple[str, str], float], metric: str = "recall_k12") -> list[dict[str, str]]:
    return [
        {
            "method": m,
            "scenario": s,
            "character": "c",
            "it_level": "3",
            "repeat": "1",
            metric: str(v),
        }
        for (m, s), v in values.items()
    ]


def test_rates_count_sensitivity_and_specificity_of_full_matches() -> None:
    r = correction.rates(_items({"M2": (9, 1, 8, 2)}))
    assert (r.tp, r.fn, r.tn, r.fp) == (9, 1, 8, 2)
    assert r.sensitivity == pytest.approx(0.9) and r.specificity == pytest.approx(0.8)


def test_rates_of_one_method_use_only_its_labels() -> None:
    items = _items({"M2": (9, 1, 8, 2), "B3": (5, 5, 10, 0)})
    assert correction.rates(items, "B3").sensitivity == pytest.approx(0.5)
    assert correction.rates(items).tp == 14


def test_rogan_gladen_undoes_the_judge_and_stays_within_zero_and_one() -> None:
    r = correction.Rates(tp=8, fn=2, tn=9, fp=1)  # sensitivity 0.8, specificity 0.9
    true = 0.5
    observed = true * 0.8 + (1 - true) * 0.1
    assert correction.corrected(observed, r) == pytest.approx(true)
    assert correction.corrected(0.02, r) == 0.0
    assert correction.corrected(0.99, r) == 1.0


def test_a_judge_no_better_than_chance_cannot_correct() -> None:
    with pytest.raises(ValueError, match="не лучше случайного"):
        correction.corrected(0.5, correction.Rates(tp=5, fn=5, tn=5, fp=5))


def test_compare_gives_raw_and_corrected_differences_on_paired_cases() -> None:
    rows = _rows({("M2", "s1"): 0.5, ("B3", "s1"): 0.3, ("M2", "s2"): 0.7, ("B3", "s2"): 0.5})
    items = _items({"M2": (8, 2, 9, 1), "B3": (8, 2, 9, 1)})  # same rates: 0.8 / 0.9
    out = correction.compare(rows, items, "recall_k12", "M2", "B3", n=200)
    assert out.cases == 2
    assert out.raw_diff == pytest.approx(0.2)
    assert out.diff == pytest.approx(0.2 / 0.7)  # linear inside (0, 1): divided by youden
    assert out.by_method_diff == pytest.approx(out.diff)
    assert out.ci_low <= out.diff <= out.ci_high


def test_by_method_uses_each_methods_own_rates() -> None:
    rows = _rows({("M2", "s1"): 0.5, ("B3", "s1"): 0.5})
    items = _items({"M2": (8, 2, 9, 1), "B3": (5, 5, 10, 0)})  # B3 misses half of its matches
    out = correction.compare(rows, items, "recall_k12", "M2", "B3", n=200)
    assert out.raw_diff == 0.0
    assert out.by_method_diff < 0  # B3's recall is pushed up more: its judge is harsher


def test_by_method_needs_labels_of_both_methods() -> None:
    rows = _rows({("A1", "s1"): 0.5, ("M2", "s1"): 0.4})
    out = correction.compare(rows, _items({"M2": (8, 2, 9, 1)}), "recall_k12", "A1", "M2", n=50)
    assert out.by_method_diff is None and out.diff is not None


def test_a_failed_run_counts_as_zero_before_the_correction() -> None:
    rows = _rows({("M2", "s1"): 0.5, ("B3", "s1"): 0.3})
    rows[0]["_failed"] = "1"
    out = correction.compare(
        rows, _items({"M2": (8, 2, 9, 1), "B3": (8, 2, 9, 1)}), "recall_k12", "M2", "B3", n=50
    )
    assert out.raw_a == 0.0 and out.corrected_a == 0.0


def test_labels_join_the_author_labels_with_the_key(tmp_path: Path) -> None:
    labels, key = tmp_path / "labels.csv", tmp_path / "key.csv"
    labels.write_text("code,level,comment\nJ1,full,\nJ2,partial,\nJ3,none,\n", encoding="utf-8")
    with key.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["code", "method", "judge"])
        w.writerows([["J1", "M2", "partial"], ["J2", "B3", "full"], ["J3", "B3", "none"]])
    items = correction.read_labels(labels, key)
    assert items == [
        correction.Label("M2", human=True, judge=False),
        correction.Label("B3", human=False, judge=True),
        correction.Label("B3", human=False, judge=False),
    ]


def test_the_report_shows_the_rates_raw_and_both_corrections() -> None:
    rows = _rows({("M2", "s1"): 0.5, ("B3", "s1"): 0.3})
    items = _items({"M2": (8, 2, 9, 1), "B3": (8, 2, 9, 1)})
    out = correction.compare(rows, items, "recall_k12", "M2", "B3", n=50)
    md = correction.markdown([("H1a", out)], items, source="x.csv", labels="l.csv")
    assert "Роган" in md and "0.800" in md and "0.900" in md
    assert "| H1a | recall_k12 | M2 − B3 |" in md


def test_stats_correct_writes_the_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from reqgraph_evals import cli
    from typer.testing import CliRunner

    results = tmp_path / "results-x.csv"
    rows = _rows({("M2", "s1"): 0.5, ("B3", "s1"): 0.3, ("M2", "s2"): 0.6, ("B3", "s2"): 0.6})
    with results.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=[*rows[0], "error"])
        w.writeheader()
        w.writerows({**r, "error": ""} for r in rows)
    labels, key = tmp_path / "labels.csv", tmp_path / "key.csv"
    codes = [
        (f"J{i}", m, h, j)
        for i, (m, h, j) in enumerate(
            [("M2", "full", "full")] * 8
            + [("M2", "full", "none")] * 2
            + [("M2", "none", "none")] * 9
            + [("M2", "none", "full")]
            + [("B3", "full", "full")] * 8
            + [("B3", "none", "none")] * 9
            + [("B3", "full", "partial")] * 2
            + [("B3", "partial", "full")]
        )
    ]
    labels.write_text(
        "code,level\n" + "".join(f"{c},{h}\n" for c, _, h, _ in codes), encoding="utf-8"
    )
    key.write_text(
        "code,method,judge\n" + "".join(f"{c},{m},{j}\n" for c, m, _, j in codes), encoding="utf-8"
    )
    monkeypatch.setattr(cli, "REPORTS", tmp_path)
    out = CliRunner().invoke(
        cli.app,
        [
            "stats",
            "correct",
            str(results),
            "--test",
            "H1a:recall_k12:M2:B3",
            "--key",
            str(key),
            "--labels",
            str(labels),
            "--name",
            "x",
        ],
    )
    assert out.exit_code == 0, out.output
    md = (tmp_path / "correction-x.md").read_text(encoding="utf-8")
    assert "| H1a | recall_k12 | M2 − B3 | 2 | +10.0 |" in md
    assert (tmp_path / "correction-x.csv").is_file()
