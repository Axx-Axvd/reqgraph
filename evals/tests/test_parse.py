"""R1-R3 (parse.py): the parse step alone on kept transcripts, with stub models and no network."""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.embeddings import TestEmbeddingModel
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from reqgraph_evals import parse
from reqgraph_evals.interview import run_interview

from .test_interview_eval import agents, simulator
from .test_methods import ONE_SHOT
from .test_metrics import judge_first

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def kept(tmp_path: Path) -> dict[str, Path]:
    """Two kept interviews of the same case, as the M1 and the M2 folders of a run."""
    runs = tmp_path / "runs"
    await run_interview(
        "dev-01",
        "cooperative",
        1,
        max_turns=2,
        max_iter=0,
        models=agents(),
        sim_model=simulator(["H-013"]),
        keep=runs / "M1",
    )
    shutil.copytree(runs / "M1", runs / "M2")
    return {"M1": runs / "M1", "M2": runs / "M2"}


def answering(prompts: list[str]) -> FunctionModel:
    """The one-shot answer, keeping every prompt it was asked."""

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompts.append(str(messages[-1].parts[-1].content))  # type: ignore[union-attr]
        return ModelResponse(parts=[TextPart(json.dumps(ONE_SHOT, ensure_ascii=False))])

    return FunctionModel(fn)


async def test_every_arm_parses_the_same_transcripts_and_is_scored(tmp_path: Path) -> None:
    folders = await kept(tmp_path)
    found = parse.sources(folders)
    assert [(s.method, s.key) for s in found] == [
        ("M1", "dev-01-cooperative-r1"),
        ("M2", "dev-01-cooperative-r1"),
    ]
    repair: list[str] = []
    out = tmp_path / "out"
    results, pairs = await parse.run(
        found,
        out,
        profile="free",
        max_usd=1.0,
        progress=tmp_path / "progress.jsonl",
        models={
            "A0": TestModel(custom_output_args=ONE_SHOT),
            "A1": answering(repair),
            "S0": TestModel(custom_output_args=ONE_SHOT),
        },
        judge_model=judge_first(),
        embedder=TestEmbeddingModel(),
    )
    assert [r.method for r in results] == [
        f"{a}-{m}" for a in parse.ARMS for m in parse.SOURCES
    ]  # A1 after A0: it reads A0's answer
    assert {r.error for r in results} == {""}
    by = {r.method: r for r in results}
    assert by["P-M1"].cost_usd == 0  # the conveyor is not asked again
    assert by["P-M1"].turns == by["A0-M1"].turns == 2
    assert "oneshot/strong=" in by["A0-M1"].prompt_hashes
    assert "oneshot/repair=" in by["A1-M1"].prompt_hashes
    # the stub conveyor wrote no requirement, so the judge saw P's cases empty
    assert all("judge/match=" in r.prompt_hashes for r in results if not r.method.startswith("P"))
    # A1 saw A0's answer with the ids the program issued and the findings of the checks
    assert len(repair) == 2 and "<problems>" in repair[0] and '"ref": "FR-' in repair[0]
    record = json.loads(
        (out / "A1-M1" / "dev-01-cooperative-r1" / "reports" / parse.PARSE_FILE).read_text(
            encoding="utf-8"
        )
    )
    assert record["raw"]["requirements"][0]["ref"] == "fr_cancel" and "problems" in record
    costs = parse.parse_costs(out)
    assert set(costs) == {
        f"dev-01-cooperative-{a}-{m}-r1" for a in parse.ARMS for m in ("M1", "M2")
    }
    rows = parse.with_recall_one([vars(r) for r in results], pairs, out)
    text = parse.summary_markdown(rows, costs, "test")
    assert "**R1**" in text and "**R2**" in text and "**R3**" in text


async def test_a1_without_the_answer_of_a0_is_a_row_with_the_error(tmp_path: Path) -> None:
    found = parse.sources(await kept(tmp_path))
    row = await parse.repaired(found[0], tmp_path / "out", profile="free")
    assert row.error.startswith("A1 нужен ответ A0") and row.method == "A1-M1"


async def test_s0_pins_the_strong_model_and_a0_keeps_the_ladder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[dict[str, Any]] = []

    async def fake(*args: Any, **kwargs: Any) -> Any:
        asked.append(kwargs)
        raise RuntimeError("нет сети")

    monkeypatch.setattr(parse, "structured", fake)
    found = parse.sources(await kept(tmp_path))
    s0 = await parse.one_shot("S0", found[0], tmp_path / "out", profile="polza")
    a0 = await parse.one_shot("A0", found[0], tmp_path / "out", profile="polza")
    assert [a["model_id"] for a in asked] == [parse.STRONG, None]
    assert [a["timeout_s"] for a in asked] == [parse.STRONG_TIMEOUT_S, None]
    assert s0.error.startswith("RuntimeError") and a0.error.startswith("RuntimeError")


def test_test_scenarios_are_refused(tmp_path: Path) -> None:
    (tmp_path / "M1" / "test-01-cooperative-r1").mkdir(parents=True)
    with pytest.raises(ValueError, match="test-сценарии"):
        parse.sources({"M1": tmp_path / "M1"})


async def test_a_limit_over_the_protocol_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="другой протокол"):
        await parse.run([], tmp_path, profile="polza", max_usd=5, progress=tmp_path / "p")


def test_the_answer_for_repair_names_the_issued_ids() -> None:
    raw = {
        "requirements": [{"ref": "fr_a", "refines": ["ur_a"], "statement": "fr_a"}],
        "processes": [{"ref": "prc", "refines": ["ur_a"], "nodes": [{"realizes": ["fr_a"]}]}],
        "entities": [{"ref": "ent", "realizes": ["fr_a"]}],
    }
    ids = {"fr_a": "FR-001", "ur_a": "UR-001", "prc": "PRC-01", "ent": "ENT-01"}
    got = parse.with_issued_ids(raw, ids)
    assert got["requirements"][0] == {"ref": "FR-001", "refines": ["UR-001"], "statement": "fr_a"}
    assert got["processes"][0]["nodes"][0]["realizes"] == ["FR-001"]
    assert got["entities"][0] == {"ref": "ENT-01", "realizes": ["FR-001"]}


def test_a_found_node_counts_for_one_reference_in_recall_one() -> None:
    assert parse.recall_one({"H-1": "FR-001", "H-2": "FR-001"}) == 1
    assert parse.recall_one({"H-1": "FR-001, FR-002", "H-2": "FR-001"}) == 2
    assert parse.recall_one({}) == 0


def rows(values: dict[str, list[float]], metric: str = "recall") -> list[dict[str, Any]]:
    """Result rows: per arm, values over cases; the first half M1, the second M2."""
    out = []
    for arm, series in values.items():
        half = len(series) // 2
        for i, v in enumerate(series):
            method = "M1" if i < half else "M2"
            out.append(
                {
                    "run": f"dev-0{i % half + 1}-cooperative-{arm}-{method}-r1",
                    "method": f"{arm}-{method}",
                    "scenario": f"dev-0{i % half + 1}",
                    "character": "cooperative",
                    "repeat": 1,
                    metric: v,
                }
            )
    return out


def test_r1_needs_two_standard_errors_and_the_same_sign_on_both_halves() -> None:
    p = [0.5, 0.6, 0.4, 0.5, 0.6, 0.4]
    worse = parse.paired(rows({"P": p, "A0": [x - 0.2 for x in p]}), "recall", "A0")
    assert worse is not None and worse.verdict() == "хуже"
    better = parse.paired(rows({"P": p, "A0": [x + 0.2 for x in p]}), "recall", "A0")
    assert better is not None and better.verdict() == "лучше"
    mixed = [0.8, 0.9, 0.7, 0.45, 0.55, 0.35]  # better on M1, worse on M2
    d = parse.paired(rows({"P": p, "A0": mixed}), "recall", "A0")
    assert d is not None and d.verdict() == "неразличимы"
    noisy = [0.9, 0.2, 0.5, 0.9, 0.2, 0.5]
    d = parse.paired(rows({"P": p, "A0": noisy}), "recall", "A0")
    assert d is not None and d.verdict() == "неразличимы"


def test_r3_holds_recall_form_and_price_together() -> None:
    p = [0.5, 0.6, 0.4, 0.5, 0.6, 0.4]
    data = rows({"P": p, "A1": p})
    for metric, (pv, av) in {"ambiguity": (0.04, 0.05), "soundness": (1.0, 0.99)}.items():
        for r in data:
            r[metric] = av if r["method"].startswith("A1") else pv
    costs = {"x-P-M1": 0.05, "y-A1-M1": 0.01}
    ok, why = parse.r3(data, costs)
    assert ok, why  # within 2 p. p. on the shares, a fifth of the price
    ok, why = parse.r3(data, {"x-P-M1": 0.05, "y-A1-M1": 0.03})
    assert not ok and "больше половины" in why[-1]
    for r in data:
        if r["method"].startswith("A1"):
            r["ambiguity"] = 0.2
    ok, why = parse.r3(data, costs)
    assert not ok and "ambiguity" in why[1] and "хуже" in why[1]


def test_a_case_not_run_for_the_limit_leaves_r2_without_a_verdict() -> None:
    p = [0.5, 0.6, 0.4, 0.5, 0.6, 0.4]
    data = rows({"P": p, "A0": p, "S0": [x - 0.3 for x in p]})
    data[-1]["error"] = f"{parse.harness.LIMIT_SPENT}: потрачено $2 из $2"
    text = parse.summary_markdown(data, {}, "t")
    assert "**R2** (S0 − P, recall): без вывода — пар 5 из 6" in text
    assert "**R1** (A0 − P, recall): +0.000" in text


def test_a_failed_case_counts_with_the_worst_value_and_a_reserve_as_failed() -> None:
    p = [0.04] * 6
    data = rows({"P": p, "A1": [0.04] * 6}, "ambiguity")
    data[-1]["error"] = "ModelHTTPError: 500"
    d = parse.paired(data, "ambiguity", "A1")
    assert d is not None and d.mean > 0  # a failed A1 is not «less ambiguous»
    reserve = {"method": "A0-M1", "error": "", "fallback_calls": 1}
    assert parse.failed(reserve) and not parse.failed({**reserve, "method": "P-M1"})
    assert not parse.failed({"method": "A0-M1", "error": "модели: цикл"})


def test_a_zero_half_or_scenario_is_not_a_direction() -> None:
    p = [0.5, 0.6, 0.4, 0.5, 0.6, 0.4]
    a0 = [0.5, 0.6, 0.4, 0.0, 0.1, -0.1]  # M1 equal, M2 worse
    d = parse.paired(rows({"P": p, "A0": a0}), "recall", "A0")
    assert d is not None and d.halves["M1"] == 0 and d.verdict() == "неразличимы"


async def test_a_failed_request_keeps_the_provider_error_for_the_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake(*args: Any, **kwargs: Any) -> Any:
        raise TimeoutError("нет ответа")

    monkeypatch.setattr(parse, "structured", fake)
    found = parse.sources(await kept(tmp_path))
    out = tmp_path / "out"
    results, _ = await parse.run(
        found[:1],
        out,
        profile="free",
        arms=("A0", "A1"),
        max_usd=1.0,
        progress=tmp_path / "p.jsonl",
        judge_model=judge_first(),
        embedder=TestEmbeddingModel(),
    )
    assert [r.error.split(":")[0] for r in results] == ["TimeoutError", "TimeoutError"]
    assert all(parse.harness.provider_failure(r.error) for r in results)  # one restart each
    assert (out / "A0-M1" / "dev-01-cooperative-r1" / "reqgraph.yaml").is_file()


def test_the_parse_costs_go_to_reports(tmp_path: Path) -> None:
    path = tmp_path / "costs.csv"
    parse.write_costs({"a-P-M1-r1": 0.05, "a-A1-M1-r1": 0.01}, path)
    assert parse.read_costs(path) == {"a-P-M1-r1": 0.05, "a-A1-M1-r1": 0.01}


async def test_an_answer_that_does_not_build_is_a_failed_row_with_its_cost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = parse.sources(await kept(tmp_path))
    convert = parse.to_patch

    def broken(*args: Any, **kwargs: Any) -> Any:  # a patch apply() refuses: one tmp_id twice
        conversion = convert(*args, **kwargs)
        conversion.patch.ops.append(conversion.patch.ops[0])
        return conversion

    monkeypatch.setattr(parse, "to_patch", broken)
    row = await parse.one_shot(
        "A0",
        found[0],
        tmp_path / "out",
        profile="free",
        model=TestModel(custom_output_args=ONE_SHOT),
    )
    assert row.error.startswith("сборка: BadPatch") and row.llm_calls == 1
    assert parse.failed({"method": "A0-M1", "error": row.error})
    assert (tmp_path / "out" / "A0-M1" / "dev-01-cooperative-r1" / "reqgraph.yaml").is_file()
