"""T-605: the S6 report — confirmatory family by the plan, verdicts, dev mark, tables, charts."""

import csv
import dataclasses
import json
from pathlib import Path

import pytest
from reqgraph_evals.metrics import context, report, stats

FIELDS = [
    "run",
    "scenario",
    "character",
    "method",
    "repeat",
    "it_level",
    "recall",
    "recall_k6",
    "recall_k12",
    "recall_k20",
    "recall_k30",
    "recall_k40",
    "validity",
    "soundness",
    "trace_coverage",
    "orphan_rate",
    "turns",
    "cost_usd",
    "error",
    "attempt",
    "fallback_calls",
    "package_version",
    "judge_model",
    "models",
]


def _write(path: Path, prefix: str, scenarios: int = 12, gap: float = 0.2) -> Path:
    """M2 beats B3 and M1 by `gap` in every scenario; M1 and B2 are equal on the checks."""
    base = {"M2": 0.5 + gap, "M1": 0.5, "B2": 0.5, "B3": 0.5}
    rows = []
    for s in range(1, scenarios + 1):
        for m, v in base.items():
            value = round(v + s / 1000, 4)
            rows.append(
                {
                    "run": f"{prefix}-{s:02d}-cooperative-{m}-r1",
                    "scenario": f"{prefix}-{s:02d}",
                    "character": "cooperative",
                    "method": m,
                    "repeat": "1",
                    "it_level": "3",
                    "recall": value,
                    "recall_k6": value / 2,
                    "recall_k12": value,
                    "recall_k20": value,
                    "recall_k30": value,
                    "recall_k40": value,
                    "validity": "1.0",
                    "soundness": "1.0",
                    "trace_coverage": "1.0",
                    "orphan_rate": "0.1",
                    "turns": "12",
                    "cost_usd": "0.01",
                    "error": "",
                    "attempt": "1",
                    "fallback_calls": "0",
                    "package_version": "0.1.0",
                    "judge_model": "j",
                    "models": "m",
                }
            )
    path = path / f"results-{prefix}.csv"
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, FIELDS)
        w.writeheader()
        w.writerows(rows)
    return path


def test_the_family_follows_the_plan_and_holm_runs_over_all_its_rows(tmp_path: Path) -> None:
    out = report.build([_write(tmp_path, "test")])
    assert [c["hypothesis"] for c in out["confirmatory"]] == [h for h, *_ in report.PLAN]
    by = {c["hypothesis"]: c for c in out["confirmatory"]}
    # 12 scenarios all in one direction: exact two-sided p = 2 / 4096; Holm over 5 rows
    assert by["H1a"]["p"] == pytest.approx(2 / 4096, rel=1e-4)
    assert by["H1a"]["p_holm"] == pytest.approx(5 * 2 / 4096, rel=1e-4)
    assert by["H1a"]["mean_diff"] == pytest.approx(0.2)
    assert by["H2a"]["p"] == 1.0  # all differences zero


def test_verdicts_on_test_scenarios_confirm_reverse_or_do_not_detect(tmp_path: Path) -> None:
    out = report.build([_write(tmp_path, "test")])
    by = {c["hypothesis"]: c["verdict"] for c in out["confirmatory"]}
    assert not out["dev"]
    assert by["H1a"] == by["H1b"] == "подтверждена"
    assert by["H2a"] == by["H3"] == "не обнаружено"
    reverse = report.build([_write(tmp_path, "test", gap=-0.2)])
    assert reverse["confirmatory"][0]["verdict"] == "обратный эффект"


def test_the_direction_is_the_hodges_lehmann_sign_not_the_mean() -> None:
    # 11 scenarios a bit worse, one far better: the mean is positive, HL negative
    c = stats.compare(
        [
            {"method": m, "scenario": f"s{i}", "recall": str(v)}
            for i in range(12)
            for m, v in (("a", 0.9 if i == 0 else 0.48), ("b", 0.1 if i == 0 else 0.5))
        ],
        [("H", "recall", "a", "b")],
    )[0]
    assert c.mean_diff > 0 > c.hodges_lehmann
    forced = dataclasses.replace(c, p_holm=0.01)
    assert report.verdict(forced, dev=False) == "обратный эффект"


def test_a_matrix_with_any_dev_scenario_gives_no_verdicts_and_says_so(tmp_path: Path) -> None:
    out = report.build([_write(tmp_path, "dev", scenarios=3)])
    assert out["dev"]
    assert {c["verdict"] for c in out["confirmatory"]} == {"dev"}
    text = report.markdown(out, name="x")
    assert "не вывод по H1–H3" in text


def test_a_failed_run_counts_zero_for_scores_and_is_dropped_in_the_sensitivity_check(
    tmp_path: Path,
) -> None:
    path = _write(tmp_path, "test")
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    rows[0]["error"] = "ValueError: broken"  # M2 of the first scenario: the method failed
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, FIELDS)
        w.writeheader()
        w.writerows(rows)
    out = report.build([path])
    assert out["selection"]["failed_as_zero"] == 1
    m2 = next(m for m in out["methods"] if m["method"] == "M2")
    assert m2["recall"] == pytest.approx((0.7 * 11 + sum(range(2, 13)) / 1000) / 12)
    assert m2["turns"] == 12.0  # turns are not a score: not zeroed
    assert m2["orphan_rate"] == pytest.approx(0.1)  # less is better: the failed run is left out
    drop = {c["hypothesis"]: c for c in out["sensitivity"]["failed_dropped"]}
    assert drop["H1a"]["scenarios"] == 11


def test_rows_without_both_methods_are_left_out_and_named(tmp_path: Path) -> None:
    path = _write(tmp_path, "test")
    rows = [r for r in csv.DictReader(path.open(encoding="utf-8")) if r["method"] != "B2"]
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, FIELDS)
        w.writeheader()
        w.writerows(rows)
    out = report.build([path])
    assert [c["hypothesis"] for c in out["confirmatory"]] == ["H1a", "H1b"]
    # Holm still over the 5 rows of the plan: the untested ones count as p = 1
    assert out["confirmatory"][0]["p_holm"] == pytest.approx(5 * 2 / 4096, rel=1e-4)
    assert "Не проверены — нет обоих методов в файлах: H2a, H2b, H3" in report.markdown(
        out, name="x"
    )


def test_judge_context_and_files_for_the_page(tmp_path: Path) -> None:
    judge = {
        "agree": {
            "judge": {"n": 200, "kappa": 0.76, "low": 0.66, "high": 0.85},
            "by_method": {"M2": {"kappa": 0.7}},
        }
    }
    out = report.build([_write(tmp_path, "dev", scenarios=3)], judge=judge)
    assert out["judge"] == {
        "kappa": 0.76,
        "low": 0.66,
        "high": 0.85,
        "n": 200,
        "by_method": {"M2": 0.7},
    }
    web = tmp_path / "web" / "eval.json"
    report.write(out, name="n", out=tmp_path, web=web)
    data = json.loads(web.read_text(encoding="utf-8"))
    assert data["version"] == report.VERSION and data["name"] == "n" and data["dev"]
    assert data["recall_by_k"]["M2"][1] == pytest.approx(out["recall_by_k"]["M2"][1])
    for f in ("s6-n.json", "s6-n.md", "s6-n-recall-k.svg", "s6-n-effects.svg"):
        assert (tmp_path / f).read_text(encoding="utf-8")
    assert "<svg" in report.effects_chart(out)


def test_the_page_data_matches_the_committed_report() -> None:
    """apps/web/src/data/eval.json is a committed S6 report (dev 24.12, then the final matrix of
    30.12), rebuilt by the same code; grounded and budget files only for runs scored before them."""
    root = Path(__file__).resolve().parents[2]
    committed = json.loads((root / "apps/web/src/data/eval.json").read_text(encoding="utf-8"))
    inputs = committed["inputs"]

    def rows(key: str) -> list[dict[str, str]] | None:
        if key not in inputs:
            return None
        return list(csv.DictReader((root / inputs[key]).open(encoding="utf-8")))

    rebuilt = report.build(
        [root / "evals/reports" / s for s in committed["sources"]],
        judge=json.loads((root / inputs["judge"]).read_text(encoding="utf-8")),
        correction=rows("correction"),
        inputs=inputs,
        grounded=rows("grounded"),
        context={
            "shared": (
                context.shared_summary(root / inputs["budget"]) if "budget" in inputs else None
            ),
            "retracts": context.retract_summary(root / inputs["retracts"]),
            "pilot": context.pilot(*(root / p for p in inputs["pilot"])),
            "expert": context.expert_summary(root / inputs["expert"]),
        },
    )
    assert {**rebuilt, "name": committed["name"]} == committed
    md = root / f"evals/reports/s6-{committed['name']}.md"
    assert md.read_text(encoding="utf-8") == report.markdown(rebuilt, name=committed["name"])


def test_stats_select_is_the_one_rule(tmp_path: Path) -> None:
    path = _write(tmp_path, "test")
    assert report.build([path])["runs"] == len(stats.select([path]).rows)


def test_grounded_and_its_ratios_join_old_runs_and_pool_over_a_method() -> None:
    """T-611, option B: runs scored before T-611 take grounded-*.csv by name; the ratios pool the
    method's runs (sums of parts), a failed run is left out of them."""
    rows = [
        {"run": "a", "method": "M2", "requirements": "10", "matched": "5", "error": ""},
        {"run": "b", "method": "M2", "requirements": "30", "matched": "5", "error": ""},
        {"run": "c", "method": "M2", "requirements": "0", "matched": "0", "error": "boom"},
    ]
    grounded = [
        {"run": "a", "grounded": "1.0", "assumptions": "2", "from_brief": "4"},
        {"run": "b", "grounded": "1.0", "assumptions": "0", "from_brief": "6"},
        {"run": "c", "grounded": "", "assumptions": "", "from_brief": ""},
    ]
    joined = report.with_grounded(rows, grounded)
    assert joined[0]["from_brief"] == "4" and "assumptions" not in joined[2]
    joined[2][stats.FAILED] = "1"
    (m2,) = report.descriptive(joined)
    assert m2["assumption_share"] == pytest.approx(2 / 40)
    assert m2["brief_share"] == pytest.approx(10 / 38)
    assert m2["per_matched"] == pytest.approx(4.0)
    assert m2["grounded"] == 1.0  # a failed run has no graph: left out, not 0
    kept = report.with_grounded([{"run": "a", "grounded": "0.5"}], grounded)
    assert kept[0]["grounded"] == "0.5"  # results.csv wins over the side file


def test_a_report_without_ablations_says_they_were_not_run(tmp_path: Path) -> None:
    out = report.build([_write(tmp_path, "test", scenarios=3)])
    assert out["ablations"] == []
    text = report.markdown(out, name="x")
    assert "## Абляции\n\n" + report.NO_ABLATIONS in text


def test_runs_stopped_by_the_run_budget_are_counted_by_method_and_kept(tmp_path: Path) -> None:
    """Edge case of 30.12 (author's decision): a run whose agents stopped on the run budget ends
    with a report and enters the analysis as it is; the report names how many there are."""
    path = _write(tmp_path, "test")
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    for row in rows:
        row["stops"] = ""
    rows[0]["stops"] = "budget@modeler"  # M2 of the first scenario
    rows[1]["stops"] = "budget@analyst"  # M1 of the first scenario
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, [*FIELDS, "stops"])
        w.writeheader()
        w.writerows(rows)
    out = report.build([path])
    assert out["selection"]["budget_stopped"] == {"M2": 1, "M1": 1}
    assert out["selection"]["failed_as_zero"] == 0  # not a failure: the run stays as it is
    text = report.markdown(out, name="n")
    assert "Остановлены бюджетом прогона (входят как есть): M2 1, M1 1." in text
    plain = report.build([_write(tmp_path, "b")])
    assert "Остановлены бюджетом" not in report.markdown(plain, name="b")
