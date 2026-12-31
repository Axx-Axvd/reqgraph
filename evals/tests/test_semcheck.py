"""R4 (semcheck.py): defects by templates, the package, the filter, matching and the rule —
on garage61 and a copy of it named as a dev case, with stub models and no network."""

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from reqgraph.checks.text import vague_terms
from reqgraph.dsl.readers import model_readers
from reqgraph.graph.store import FileStore
from reqgraph_evals import semcheck

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def m2(tmp_path: Path) -> Path:
    """A folder of kept M2 projects: garage61 under a dev case name (a test needs no paid data)."""
    folder = tmp_path / "M2"
    shutil.copytree(semcheck.GARAGE61, folder / "dev-01-cooperative-r1")
    return folder


def test_test_scenarios_are_refused(tmp_path: Path) -> None:
    folder = tmp_path / "M2"
    shutil.copytree(semcheck.GARAGE61, folder / "test-01-cooperative-r1")
    with pytest.raises(ValueError, match="test-сценарии"):
        semcheck.sources_of(folder)


def test_defects_are_deterministic_and_of_every_type() -> None:
    doc = semcheck.load_doc(semcheck.GARAGE61, "garage61")
    first = semcheck.inject(doc, 7)
    again = semcheck.inject(doc, 7)
    assert [d.id for d in first[1]] == [d.id for d in again[1]]
    assert first[0].reqs == again[0].reqs
    assert sorted(d.type for d in first[1]) == sorted(semcheck.DEFECT_TYPES)  # one each: small doc
    assert doc.reqs != first[0].reqs  # the original is not changed in place
    assert len(doc.all_reqs()) == 29


def test_each_template_does_what_the_key_says() -> None:
    doc = semcheck.load_doc(semcheck.GARAGE61, "garage61")
    variant, defects = semcheck.inject(doc, 7)
    ids = variant.by_id()
    for d in defects:
        if d.type == "omission":
            assert not set(d.removed) & set(ids)
            assert not any(d.location[0] in n.get("derived_from", []) for n in variant.all_reqs())
        if d.type == "vague":
            node = ids[d.location[0]]
            assert "нескольк" in node["statement"] and vague_terms(node["statement"]) == []
        if d.type == "contradiction":
            twin, partner = ids[d.location[0]], ids[d.partner[0]]
            assert twin["statement"] != partner["statement"]
            assert twin["derived_from"] == partner["derived_from"]
        if d.type == "unsupported":
            stems = next(t[2] for t in semcheck.UNSUPPORTED if t[1] == d.after)
            assert not any(s in doc.text() for s in stems)


def test_quantity_changes_keep_the_form() -> None:
    assert semcheck._change_quantity("не более чем за 3 минуты")[0] == "не более чем за 2 минуты"
    assert semcheck._change_quantity("за 7 дней")[0] == "за 14 дней"
    assert semcheck._change_quantity("за 12 дней")[0] == "за 25 дней"
    assert semcheck._change_quantity("не менее 99% времени")[0] == "не менее 95% времени"
    assert semcheck.quantities("выгрузка в 1С в 18:00 по 152-ФЗ") == []
    m = semcheck._vague_quantity("не более чем за 5 шагов")
    assert m is not None and semcheck._to_vague("не более чем за 5 шагов", m) == (
        "не более чем за несколько шагов"
    )
    m = semcheck._vague_quantity("не менее 30 дней")
    assert m is not None and semcheck._to_vague("не менее 30 дней", m) == "не менее нескольких дней"


async def test_prepare_writes_projects_that_load_and_a_key(tmp_path: Path) -> None:
    out = tmp_path / "out"
    key = await semcheck.prepare(semcheck.sources_of(m2(tmp_path)), out)
    assert set(key) == {"garage61", "dev-01-cooperative-r1"}
    for name in key:
        for kind in semcheck.KINDS:
            FileStore(out / name / kind, readers=model_readers()).load()
    assert semcheck.read_key(out)["garage61"][0].id == key["garage61"][0].id
    # the templates are built to stay quiet for our checks: the measured part is meaning
    assert not any(d.ci_visible for d in key["garage61"])


def test_package_renumbers_and_hides_where_defects_are() -> None:
    doc = semcheck.load_doc(semcheck.GARAGE61, "garage61")
    variant, defects = semcheck.inject(doc, 7)
    pkg = semcheck.package(variant, order_seed=1)
    shown = re.findall(r"^(FR-\d{3}) «", pkg.text, re.M)
    assert shown == [f"FR-{i:03d}" for i in range(1, len(shown) + 1)]  # no gaps, no tail
    assert set(pkg.to_real.values()) == set(variant.by_id())
    assert semcheck.package(variant, order_seed=1).text == pkg.text
    assert semcheck.package(variant, order_seed=2).text != pkg.text
    assert "<transcript>" in pkg.text and "[TURN-0002] Заказчик:" in pkg.text
    assert not any(d.id in pkg.text for d in defects)


def remark(
    kind: str, reqs: tuple[str, ...] = (), turns: tuple[str, ...] = (), quote: str = ""
) -> dict[str, Any]:
    return {
        "type": kind,
        "requirements": list(reqs),
        "turns": list(turns),
        "quote": quote,
        "explanation": "x",
    }


def test_the_filter_keeps_only_evidenced_remarks() -> None:
    doc = semcheck.load_doc(semcheck.GARAGE61, "garage61")
    fr = doc.by_id()["FR-001"]
    turn = next(t for t in doc.turns if t["role"] == "client")
    agent = next(t for t in doc.turns if t["role"] == "agent")
    kept = semcheck.accepted(
        [
            remark("vague", ["FR-001"], quote=fr["statement"][5:30]),
            remark("vague", ["FR-001"], quote="этого нет в тексте"),
            remark("vague", ["FR-999"], quote=fr["statement"][5:30]),
            remark("omission", turns=[turn["id"]], quote=turn["text"][:25]),
            remark("omission", turns=[agent["id"]], quote=agent["text"][:25]),
            remark("contradiction", ["FR-001"]),
            remark("contradiction", ["FR-001", "FR-002"]),
            remark("unsupported", ["FR-002"]),
            remark("unsupported", ["FR-002"]),
            remark("other", ["FR-003"]),
        ],
        doc,
    )
    assert [(r["type"], r["requirements"] or r["turns"]) for r in kept] == [
        ("vague", ["FR-001"]),
        ("omission", [turn["id"]]),
        ("contradiction", ["FR-001", "FR-002"]),
        ("unsupported", ["FR-002"]),
    ]


def test_matching_by_place_and_type_and_the_baseline() -> None:
    d = semcheck.Defect(
        "x#D1", "contradiction", "t", ["FR-020"], ["FR-002"], ["contradiction", "unsupported"]
    )
    assert semcheck.hits(remark("contradiction", ["FR-002", "FR-020"]), d)
    assert not semcheck.hits(remark("contradiction", ["FR-002", "FR-007"]), d)
    assert semcheck.hits(remark("unsupported", ["FR-020"]), d)
    assert not semcheck.hits(remark("unsupported", ["FR-002"]), d)
    assert not semcheck.hits(remark("vague", ["FR-020"]), d)
    o = semcheck.Defect("x#D2", "omission", "t", ["TURN-0004"], accept=["omission"])
    text = "Клиент должен видеть свободное время мастеров на две недели вперёд."
    assert semcheck.hits(remark("omission", turns=["TURN-0004"]), o)
    assert semcheck.hits(remark("omission", quote="свободное время мастеров на две"), o, text)
    assert not semcheck.hits(remark("omission", turns=["TURN-0006"]), o, text)
    v = semcheck.Defect("x#D3", "vague", "t", ["FR-005"], accept=["vague"])
    baseline = [remark("vague", ["FR-005"]), remark("unsupported", ["FR-009"])]
    assert [e.id for e in semcheck.eligible([d, o, v], baseline)] == ["x#D1", "x#D2"]
    s = semcheck.score(
        [
            remark("contradiction", ["FR-020", "FR-002"]),  # the defect
            remark("unsupported", ["FR-009"]),  # already said on the original
            remark("vague", ["FR-011"]),  # extra
        ],
        [d, o, v],
        baseline,
        {"TURN-0004": text},
    )
    assert (s.eligible, s.found, s.remarks, s.extra, s.not_defect) == (2, 1, 3, 1, 2)
    assert s.recall == 0.5 and s.extra_rate == pytest.approx(1 / 3)
    failed = semcheck.score(None, [d], [], {})
    assert failed.recall == 0.0 and failed.extra_rate == 1.0


def finder() -> FunctionModel:
    """A checker that names every unsupported requirement of the package (it reads the bank)."""
    statements = [t[1] for t in semcheck.UNSUPPORTED]

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        text = str(messages[-1].parts[-1].content)  # type: ignore[union-attr]
        found = [
            m.group(1)
            for m in re.finditer(r"^(FR-\d{3}) «[^»]*»: (.+)$", text, re.M)
            if m.group(2) in statements
        ]
        remarks = [
            {"type": "unsupported", "requirements": [i], "explanation": "нет в источнике"}
            for i in found
        ]
        return ModelResponse(parts=[TextPart(json.dumps({"remarks": remarks}, ensure_ascii=False))])

    return FunctionModel(fn)


async def test_run_resumes_and_the_rule_is_computed_by_code(tmp_path: Path) -> None:
    out = tmp_path / "out"
    await semcheck.prepare(semcheck.sources_of(m2(tmp_path)), out)
    progress = tmp_path / "p.jsonl"
    models = {"A0": TestModel(custom_output_args={"remarks": []}), "A4": finder()}
    with pytest.raises(ValueError, match="предела протокола"):
        await semcheck.run(out, max_usd=semcheck.MAX_USD + 1, progress=progress, models=models)
    rows = await semcheck.run(
        out, max_usd=1.0, progress=progress, models=models, log=lambda _: None
    )
    assert len(rows) == 2 * 2 * 2 * semcheck.REPEATS  # documents × kinds × arms × repeats
    again = await semcheck.run(
        out, max_usd=1.0, progress=progress, models=models, log=lambda _: None
    )
    assert len(progress.read_text(encoding="utf-8").splitlines()) == len(again) == len(rows)
    assert all(r["prompt_hash"] == semcheck.prompt().hash for r in rows)
    result = semcheck.cells(rows, out)
    assert set(result) == {"A0", "A0+filter", "A4-raw", "A4"}
    # A4 finds the unsupported defects only (1 of 4 in garage61): under the 60% threshold
    decision = semcheck.decide(result, {n: semcheck.group_of(n) for n in semcheck.read_key(out)})
    assert decision.outcome == "нет"
    assert decision.numbers["recall_A0"] == 0.0 and decision.numbers["recall_A4"] > 0
    md = semcheck.summary_markdown(rows, out, "unit")
    assert "Итог по правилу: нет" in md
    semcheck.write_results(rows, out, tmp_path / "r.csv")
    assert (tmp_path / "r.csv").read_text(encoding="utf-8").startswith("cell,doc,repeat")


async def test_the_limit_stops_before_the_next_call(tmp_path: Path) -> None:
    out = tmp_path / "out"
    await semcheck.prepare({"garage61": semcheck.GARAGE61}, out)
    rows = await semcheck.run(
        out,
        max_usd=0.0,
        progress=tmp_path / "p.jsonl",
        models={"A0": TestModel(custom_output_args={"remarks": []})},
        log=lambda _: None,
    )
    assert rows == []
    assert semcheck.decide({}, {"garage61": "garage61"}).outcome == "нет вывода"


async def test_estimate_needs_no_model(tmp_path: Path) -> None:
    out = tmp_path / "out"
    await semcheck.prepare({"garage61": semcheck.GARAGE61}, out)
    e = semcheck.estimate(out)
    assert e["calls"] == 2 * len(semcheck.ARMS) * semcheck.REPEATS
    assert 0 < e["log_rub"] < e["key_rub"]


def test_a_wide_remark_finds_nothing_and_one_remark_finds_one_defect() -> None:
    a = semcheck.Defect("x#D1", "unsupported", "t", ["FR-020"], accept=["unsupported"])
    b = semcheck.Defect("x#D2", "unsupported", "t", ["FR-021"], accept=["unsupported"])
    c = semcheck.Defect("x#D3", "contradiction", "t", ["FR-022"], ["FR-002"], ["contradiction"])
    wide = remark("unsupported", ["FR-020", "FR-021"])
    assert not semcheck.hits(wide, a) and not semcheck.hits(wide, b)
    assert not semcheck.hits(remark("contradiction", ["FR-022", "FR-002", "FR-003"]), c)
    assert not semcheck.hits(remark("contradiction", ["FR-002", "FR-003"]), c)  # the twin is named
    s = semcheck.score([wide, remark("unsupported", ["FR-020"])] * 2, [a, b], [], {})
    assert (s.found, s.eligible) == (1, 2)


def test_a_document_with_nothing_to_find_is_left_out_of_recall() -> None:
    none = [semcheck.Score(0, 0, 1, 1, 1)] * semcheck.REPEATS
    some4 = [semcheck.Score(2, 2, 2, 0, 0)] * semcheck.REPEATS
    some0 = [semcheck.Score(2, 0, 2, 2, 2)] * semcheck.REPEATS
    result = {"A4": {"g": some4, "d": none}, "A0": {"g": some0, "d": none}}
    decision = semcheck.decide(result, {"g": "garage61", "d": "dev-01"}, {"A0": 0, "A4": 0})
    assert decision.numbers["recall_A4"] == 1.0
    assert semcheck.decide(
        result, {"g": "garage61", "d": "dev-01"}, {"A0": 3, "A4": 0}
    ).outcome == ("нет вывода")


def test_vague_edits_read_like_russian_and_skip_numbered_titles() -> None:
    assert semcheck._vague_quantity("иначе 250 рублей") is None  # no word that fixes the case
    assert semcheck._vague_quantity("за 24 часа") is None  # «несколько часа» would show the edit
    m = semcheck._vague_quantity("в размере 10 рублей")
    assert (
        m is not None
        and semcheck._to_vague("в размере 10 рублей", m) == "в размере нескольких рублей"
    )
    doc = semcheck.load_doc(semcheck.GARAGE61, "garage61")
    variant, defects = semcheck.inject(doc, 7)
    for d in defects:
        node = variant.by_id().get(d.location[0], {})
        if d.type == "vague":
            assert not re.search(r"\d", node["title"])
        if d.type == "unsupported":
            assert "вручную" not in " ".join(node["acceptance"])


def test_the_key_is_built_with_the_checks_of_the_protocol() -> None:
    """ISO-006 (T-805) finds the twins of the contradiction template by design: the key of T-804
    keeps the 23 checks its protocol names, so that it is built again with the same sha256."""
    from reqgraph.checks.registry import all_checks

    assert {"ISO-006"} == semcheck.AFTER_PROTOCOL
    assert len([c for c in all_checks() if c.id not in semcheck.AFTER_PROTOCOL]) == 23
