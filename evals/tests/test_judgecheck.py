"""T-608: a blind package for two people, their agreement and the judge against them."""

import csv
import json
from collections import Counter
from pathlib import Path

import pytest
from reqgraph_evals import judgecheck

FIELDS = ["run", "hidden_id", "hidden", "found_id", "found", "similarity", "judge", "level"]


def _pairs(path: Path, *, runs_per_method: int = 2, refs: int = 9) -> Path:
    rows = []
    for method in judgecheck.METHODS:
        for character in judgecheck.CHARACTERS:
            for r in range(1, runs_per_method + 1):
                run = f"dev-01-{character}-{method}-r{r}"
                for h in range(1, refs + 1):
                    level = judgecheck.LEVELS[h % 3]
                    for c in range(1, 4):
                        rows.append(
                            {
                                "run": run,
                                "hidden_id": f"H-{h:03d}",
                                "hidden": f"эталон {h}",
                                "found_id": f"FR-{h:02d}{c}",
                                "found": f"требование {h}.{c}",
                                "similarity": f"{0.9 - c / 10:.4f}",
                                "judge": str(c == 1 and level != "none"),
                                "level": level,
                            }
                        )
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_a_test_run_is_refused() -> None:
    assert judgecheck.parse_run("dev-02-vague-B3-r1")["method"] == "B3"
    with pytest.raises(ValueError, match="dev"):
        judgecheck.parse_run("test-04-vague-M2-r1")


def test_allocation_is_proportional_and_exact() -> None:
    share = judgecheck.allocate({"a": 70, "b": 20, "c": 10}, 13)
    assert sum(share.values()) == 13 and share == {"a": 9, "b": 3, "c": 1}
    assert judgecheck.allocate({"a": 2, "b": 1}, 10) == {"a": 2, "b": 1}


def test_the_sample_is_stratified_and_seeded(tmp_path: Path) -> None:
    refs = judgecheck.load(_pairs(tmp_path / "p.csv"))
    picked = judgecheck.sample(refs, per_method=9)
    assert Counter(r.method for r in picked) == {m: 9 for m in judgecheck.METHODS}
    per_cell = Counter((r.method, r.character, r.level) for r in picked)
    assert set(per_cell.values()) == {1}  # 9 equal cells per method: one reference each
    assert judgecheck.sample(refs, per_method=9) == picked


def test_the_package_hides_method_run_similarity_and_verdict(tmp_path: Path) -> None:
    out, key = tmp_path / "judge", tmp_path / "key.csv"
    keys = judgecheck.build(_pairs(tmp_path / "p.csv"), out, key, per_method=6)
    assert len(keys) == 30 and keys[0]["code"] == "J001"
    package = (out / "package.md").read_text(encoding="utf-8")
    for leak in ("M2", "B1", "dev-01", "cooperative", "0.8000", "full", "partial", "FR-"):
        assert leak not in package
    assert "## J030" in package
    items = json.loads((out / "package.json").read_text(encoding="utf-8"))
    assert set(items[0]) == {"code", "reference", "candidates"}
    rows = _read(key)
    assert {r["method"] for r in rows} == set(judgecheck.METHODS)
    refs = {(r.run, r.hidden_id): r for r in judgecheck.load(tmp_path / "p.csv")}
    for item, row in zip(items, rows, strict=True):  # the key names the shown order
        text = {c.id: c.text for c in refs[(row["run"], row["hidden_id"])].candidates}
        assert [text[i] for i in row["shown"].split(";")] == item["candidates"]
    assert [r["code"] for r in _read(out / "labels-template.csv")] == [r["code"] for r in rows]


def test_labelling_resumes_and_keeps_every_answer(tmp_path: Path) -> None:
    out = tmp_path / "judge"
    judgecheck.build(_pairs(tmp_path / "p.csv"), out, tmp_path / "key.csv", per_method=1)
    labels = out / "labels-a.csv"
    answers = iter(["x", "f", "p нет 3 часов", "q"])
    assert judgecheck.label(out, labels, lambda _: next(answers), echo=lambda _: None) == 2
    rows = _read(labels)
    assert [r["level"] for r in rows] == ["full", "partial"] and rows[1]["comment"] == "нет 3 часов"
    rest = iter(["n"] * 3)
    assert judgecheck.label(out, labels, lambda _: next(rest), echo=lambda _: None) == 5


def _labels(path: Path, levels: dict[str, str]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["code", "level", "comment"])
        writer.writerows([[c, lv, ""] for c, lv in levels.items()])
    return path


def test_agreement_consensus_and_the_rule(tmp_path: Path) -> None:
    out, key = tmp_path / "judge", tmp_path / "judge" / ".key.csv"
    keys = judgecheck.build(_pairs(tmp_path / "p.csv"), out, key, per_method=9)
    judge = {r["code"]: r["judge"] for r in keys}
    a = _labels(out / "labels-a.csv", judge)
    flipped = {
        c: ("none" if i % 9 == 0 and lv == "full" else lv)
        for i, (c, lv) in enumerate(judge.items())
    }
    b = _labels(out / "labels-b.csv", flipped)
    people = judgecheck.agree(a, b, key, repeats=200)
    assert people["labelled"]["both"] == 45 and "judge" not in people
    assert (
        0 < people["humans"]["kappa"] < 1 and people["humans"]["low"] <= people["humans"]["kappa"]
    )
    open_ = judgecheck.consensus_template(
        judgecheck.read_labels(a), judgecheck.read_labels(b), out / "consensus.csv"
    )
    assert open_ == people["disagreements"] > 0
    with pytest.raises(ValueError, match="общем решении"):
        judgecheck.agree(a, b, key, out / "consensus.csv", repeats=200)
    agreed = _labels(out / "agreed.csv", judge)  # the discussion sided with the judge
    r = judgecheck.agree(a, b, key, agreed, repeats=200)
    assert r["judge"]["kappa"] == 1.0 and r["rule"]["fits"]
    assert set(r["by_method"]) == set(judgecheck.METHODS) and r["confusion"] == {}
    wrong = _labels(out / "wrong.csv", {c: "none" for c in judge})
    bad = judgecheck.agree(a, b, key, wrong, repeats=200)
    assert not bad["rule"]["fits"]
    text = judgecheck.report(r)
    assert "судья годится для матрицы S6: да" in text and "| B3 |" in text


def test_the_full_list_finds_matches_outside_the_candidates(tmp_path: Path) -> None:
    pairs = _pairs(tmp_path / "p.csv", runs_per_method=1, refs=3)
    runs = tmp_path / "runs"
    for m in judgecheck.METHODS:
        (runs / m / "dev-01-cooperative-r1").mkdir(parents=True)
    out, key = tmp_path / "full", tmp_path / "full" / ".key.csv"

    def hidden(_: str) -> list[tuple[str, str]]:
        return [(f"H-{h:03d}", f"эталон {h}") for h in range(1, 5)]  # H-004 has no candidates

    def found(_: Path) -> list[tuple[str, str]]:
        return [(f"FR-{h:02d}{c}", f"т {h}.{c}") for h in range(1, 5) for c in range(1, 4)]

    keys = judgecheck.build_full(pairs, runs, out, key, hidden=hidden, found=found, per_method=2)
    assert len(keys) == 10 and all(k["method"] for k in keys)
    labels = out / "labels-a.csv"
    answers = []
    for k in keys:
        shown = k["shown"].split(";")
        candidates = set(filter(None, k["candidates"].split(";")))
        outside = next(i for i, s in enumerate(shown, 1) if s not in candidates)
        answers.append(f"f {outside}" if k["judge"] != "full" else "n")
    it = iter(["f", *answers])  # «f» without numbers is refused in the full list
    judgecheck.label(out, labels, lambda _: next(it), echo=lambda _: None)
    o = judgecheck.outside(labels, key)
    expected = sum(k["judge"] != "full" for k in keys)
    assert o["n"] == 10 and o["outside"] == o["lost"] == expected
    assert o["low"] <= o["share"] <= o["high"] and o["passes"] == (expected / 10 <= 0.05)
