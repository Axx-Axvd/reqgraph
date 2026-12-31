"""T-806 (refine.py): kept interviews replayed with the Analyst of S6 and the refine one, with stub
models and no network; the decision rule on made-up rows."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.embeddings import TestEmbeddingModel
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from reqgraph_evals import refine
from reqgraph_evals.interview import run_interview

from .test_interview_eval import agents, simulator
from .test_metrics import judge_first

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def kept(tmp_path: Path) -> Path:
    """A kept M2 interview of two questions with the vague client and one with the cooperative."""
    runs = tmp_path / "runs"
    for character in ("vague", "cooperative"):
        await run_interview(
            "dev-01",
            character,  # type: ignore[arg-type]
            1,
            max_turns=2,
            max_iter=0,
            models=agents(),
            sim_model=simulator(["H-013"]),
            keep=runs / "M2",
        )
    return runs / "M2"


def recording(prompts: list[str]) -> FunctionModel:
    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompts.append(str(messages[-1].parts[-1].content))  # type: ignore[union-attr]
        return ModelResponse(parts=[TextPart(json.dumps({"requirements": []}))])

    return FunctionModel(fn)


async def test_both_arms_replay_the_same_questions_and_answers(tmp_path: Path) -> None:
    folder = await kept(tmp_path)
    found = refine.sources({"hy": folder}, {"hy": ["vague"]})
    assert [(s.label, s.key) for s in found] == [("hy", "dev-01-vague-r1")]
    script = refine.script_of(found[0].folder)
    assert len(script) == 2 and all(q and a for q, a in script)
    prompts: list[str] = []
    models = agents() | {"analyst": recording(prompts)}
    results, _ = await refine.run(
        found,
        tmp_path / "out",
        profile="free",
        max_usd=1.0,
        progress=tmp_path / "progress.jsonl",
        models=models,
        judge_model=judge_first(),
        embedder=TestEmbeddingModel(),
    )
    assert [r.method for r in results] == ["R0-hy", "R1-hy"]
    assert {r.error for r in results} == {""} and {r.turns for r in results} == {2}
    assert "interviewer" not in results[0].models  # nobody asks: the script does
    assert "analyst/refine=" in results[1].prompt_hashes
    assert "analyst/refine=" not in results[0].prompt_hashes
    rule = "Сказанное раньше в общих словах"
    half = len(prompts) // 2  # R0 runs first, then R1, with the same passes
    first, second = prompts[:half], prompts[half:]
    assert half >= 3 and len(second) == half  # the brief, then one pass per answer
    assert not any(rule in p for p in first) and all(rule in p for p in second)
    assert script[0][1] in first[1] and script[0][1] in second[1]  # the same answer to both
    turns = tmp_path / "out" / "R1-hy" / "dev-01-vague-r1" / "interview" / "transcript.jsonl"
    asked = [json.loads(x)["text"] for x in turns.read_text(encoding="utf-8").splitlines()]
    assert [q for q, _ in script] == [t for t in asked if t in {q for q, _ in script}]


def test_test_scenarios_are_refused(tmp_path: Path) -> None:
    (tmp_path / "test-01-vague-r1").mkdir()
    with pytest.raises(ValueError, match="test-сценарии"):
        refine.sources({"hy": tmp_path}, {"hy": ["vague"]})


async def test_a_limit_over_the_protocol_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="другой протокол"):
        await refine.run([], tmp_path, profile="free", max_usd=5.0, progress=tmp_path / "p")


def rows(
    vague: list[tuple[float, float]],
    guard: list[tuple[float, float]] | None = None,
    ambiguity: float = 0.0,
) -> list[dict[str, Any]]:
    """(R0, R1) recall of 9 vague and 6 other cases: 3 labels × 3 scenarios, then 3 × 2."""
    out: list[dict[str, Any]] = []
    guard = guard if guard is not None else [(0.8, 0.8)] * 6
    keys = [(lb, f"dev-0{s}", "vague") for lb in ("a", "b", "c") for s in (1, 2, 3)]
    keys += [("a", f"dev-0{s}", c) for c in ("cooperative", "contradictory") for s in (1, 2, 3)]
    for (label, scenario, character), pair in zip(keys, vague + guard, strict=True):
        for arm, recall in zip(refine.ARMS, pair, strict=True):
            out.append(
                {
                    "run": f"{scenario}-{character}-{arm}-{label}-r1",
                    "method": f"{arm}-{label}",
                    "scenario": scenario,
                    "character": character,
                    "repeat": "1",
                    "recall": recall,
                    "ambiguity": ambiguity if arm == "R1" else 0.0,
                    "error": "",
                    **dict.fromkeys(("recall_partial", "recall_k12", "soundness", "validity"), 1.0),
                    "assumptions": 2,
                }
            )
    return out


def test_better_needs_the_noise_every_scenario_and_the_guard() -> None:
    up = [(0.4, 0.5), (0.4, 0.52), (0.4, 0.48)] * 3
    assert refine.decide(rows(up))[0] == "лучше"
    assert refine.decide(rows(up, [(0.8, 0.7)] * 6))[0] == "не принимается"
    assert refine.decide(rows(up, ambiguity=0.1))[0] == "не принимается"
    one_down = [(0.4, 0.6), (0.4, 0.6), (0.4, 0.38)] * 3  # dev-03 below zero
    assert refine.decide(rows(one_down))[0] == "неразличимы"
    down = [(0.5, 0.4), (0.52, 0.4), (0.48, 0.4)] * 3
    assert refine.decide(rows(down))[0] == "хуже"


def test_missing_pairs_or_failures_give_no_conclusion() -> None:
    up = [(0.4, 0.5)] * 9
    data = rows(up)
    assert refine.decide(data[2:])[0] == "нет вывода"
    for row in data[1:6:2]:  # three R1 runs failed
        row["error"] = "UnexpectedModelBehavior: x"
    assert refine.decide(data)[0] == "нет вывода"
    limited = rows(up)
    limited[1]["error"] = refine.LIMIT_SPENT + ": потрачено"
    assert refine.decide(limited)[0] == "нет вывода"  # not started: not a pair


def test_a_finished_row_without_the_metric_is_broken_data() -> None:
    data = rows([(0.4, 0.5)] * 9)
    data[0]["recall"] = ""
    with pytest.raises(ValueError, match="нет значения"):
        refine.decide(data)


def test_the_summary_names_the_outcome() -> None:
    text = refine.summary_markdown("t", rows([(0.4, 0.5), (0.4, 0.52), (0.4, 0.48)] * 3))
    assert "**Итог: лучше**" in text and "расплывчатый" in text


def test_one_failed_replay_still_gives_a_conclusion() -> None:
    data = rows([(0.4, 0.5), (0.4, 0.52), (0.4, 0.48)] * 3)
    data[1]["error"] = "UnexpectedModelBehavior: x"  # one R1 replay: recall 0, still a pair
    assert refine.decide(data)[0] != "нет вывода"


def test_the_guard_edges() -> None:
    up = [(0.4, 0.5), (0.4, 0.52), (0.4, 0.48)] * 3
    assert refine.decide(rows(up, [(0.8, 0.76)] * 6))[0] == "лучше"  # −4 п. п.: within
    assert refine.decide(rows(up, ambiguity=0.04))[0] == "лучше"


def test_a_source_keeps_a_drive_letter_and_reads_characters() -> None:
    assert refine._source_arg("hy=C:\\runs\\M2") == (
        "hy",
        Path("C:\\runs\\M2"),
        ["cooperative", "vague", "contradictory"],
    )
    assert refine._source_arg("ta=/r/M2:vague")[2] == ["vague"]
