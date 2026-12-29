"""reqgraph-evals interview (T-302) on stub models: the row, the dialog file, the CSV."""

import csv
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from reqgraph_evals.interview import (
    CSV_FIELDS,
    models_of,
    run_interview,
    summary_markdown,
    upstreams_of,
    write_csv,
)

pytestmark = pytest.mark.anyio

QUESTION = "Как пациент отменяет запись?"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def simulator(ids: list[str]) -> FunctionModel:
    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompt = str(messages[-1].parts[-1].content)  # type: ignore[union-attr]
        data: dict[str, Any] = (
            {"ids": ids} if "только выбрать" in prompt else {"text": "Не позже чем за 3 часа."}
        )
        return ModelResponse(parts=[TextPart(json.dumps(data, ensure_ascii=False))])

    return FunctionModel(fn)


def agents() -> dict[str, Any]:
    srs = {
        "purpose": "П.",
        "scope": "О.",
        "perspective": "Н.",
        "glossary": [{"term": "a", "definition": "b"}],
    }
    return {
        "*": TestModel(custom_output_args={"ops": []}),
        "analyst": TestModel(custom_output_args={"requirements": []}),
        "interviewer": TestModel(custom_output_args={"text": QUESTION, "area": "exceptions"}),
        "standards": TestModel(custom_output_args=srs),
    }


async def test_a_dialog_with_the_simulator_is_recorded(tmp_path: Path) -> None:
    row = await run_interview(
        "dev-01",
        "cooperative",
        1,
        max_turns=2,
        max_iter=0,
        models=agents(),
        sim_model=simulator(["H-013", "H-404"]),
        dialogs=tmp_path / "dialogs",
        keep=tmp_path / "runs",
    )
    assert row.error == "" and row.turns == 2 and row.end == "limit"
    assert (row.revealed, row.hidden) == (1, 25)  # H-013 once; 5 of 30 are in the brief
    assert row.off_topic == 0  # H-013 is about exceptions, as the question
    assert row.empty == 1  # the second answer only repeats H-013
    assert (row.revealed_typical, row.revealed_unique) == (0, 1)  # H-013 is unique (T-308)
    assert "stakeholder=function/" in row.models and "interviewer=test/test" in row.models
    assert row.sim_temperature == 0.7 and row.seed == 43  # roles.yaml seed + the repeat
    assert "interviewer/ask=" in row.prompt_hashes
    assert "stakeholder/" in row.prompt_hashes  # the simulator's templates too (audit P1-4)
    assert row.llm_seed == 42  # the models' seed is recorded apart from the simulator's
    assert (row.fallback_calls, row.failed_calls, row.llm_failed, row.stops) == (0, 0, 0, "")
    dialog = (tmp_path / "dialogs" / "dev-01-cooperative-r1.md").read_text(encoding="utf-8")
    assert f"**Интервьюер:** {QUESTION}" in dialog and "H-013 (exceptions) — рассказал" in dialog
    assert "## Не рассказано" in dialog and "H-001 (goals)" in dialog
    assert (tmp_path / "runs" / "dev-01-cooperative-r1" / "reqgraph.yaml").is_file()
    assert not (tmp_path / "runs" / "dev-01-cooperative-r1" / ".reqgraph").exists()

    write_csv([row], tmp_path / "interview.csv")
    with (tmp_path / "interview.csv").open(encoding="utf-8") as fh:
        assert next(iter(csv.DictReader(fh))).keys() == set(CSV_FIELDS)
    line = "| dev-01 | cooperative | 1 | 2 | limit | 1/25 (4%) | 0 / 1 | 1 |"
    assert line in summary_markdown([row])


async def test_test_scenarios_stay_sealed() -> None:
    from reqgraph_evals.scenario import SealedScenario

    with pytest.raises(SealedScenario):
        await run_interview("test-01", "vague", 1, models=agents(), sim_model=simulator([]))


def test_every_model_of_a_role_is_recorded_with_the_reserve_and_the_reported_name() -> None:
    """Audit 1: the record kept only the model of a role's last call; a reserve answer (ADR-017)
    or a model the provider swapped in (deepseek-v4-flash → v4.1) was lost."""
    calls = [
        {"role": "modeler", "provider": "openrouter", "model": "deepseek/deepseek-v4-flash"},
        {"role": "modeler", "provider": "gemini", "model": "gemini-3.5-flash-lite"},
        {"role": "modeler", "provider": "openrouter", "model": "deepseek/deepseek-v4-flash"},
        {
            "role": "analyst",
            "provider": "openrouter",
            "model": "deepseek/deepseek-v4-flash",
            "served_model": "deepseek/deepseek-v4.1-flash",
        },
    ]
    assert models_of(calls) == (
        "analyst=openrouter/deepseek/deepseek-v4-flash[deepseek/deepseek-v4.1-flash]; "
        "modeler=openrouter/deepseek/deepseek-v4-flash+gemini/gemini-3.5-flash-lite"
    )


def test_the_upstreams_of_each_role_are_counted() -> None:
    """Polza routes Qwen to an upstream of its choice at 4-8x the list price (24.12): the record
    shows who served the simulator and the judge, and how often."""
    calls = [
        {"role": "stakeholder", "upstream": "novita"},
        {"role": "stakeholder", "upstream": "alibaba"},
        {"role": "stakeholder", "upstream": "novita"},
        {"role": "analyst", "upstream": ""},
        {"role": "modeler"},
    ]
    assert upstreams_of(calls) == "stakeholder=novita×2,alibaba×1"
    assert upstreams_of([]) == ""


def test_analyst_failures_and_early_stops_reach_the_row() -> None:
    """Audit P2-2: skipped Analyst passes and a budget stop were only in the events file."""
    from reqgraph.sim.stakeholder import Stakeholder
    from reqgraph_evals import interview
    from reqgraph_evals.scenario import load_scenario

    sim = Stakeholder(load_scenario("dev-01"))
    call = {
        "role": "analyst",
        "provider": "openrouter",
        "model": "deepseek/deepseek-v4-flash",
        "input_tokens": 10,
        "output_tokens": 5,
        "cost_usd": 0.01,
        "latency_ms": 1,
    }
    events = [
        {"type": "llm_call", **call, "outcome": "failed", "fallback": True},
        {"type": "llm_failed", "agent": "analyst", "error": "FallbackExceptionGroup"},
        {"type": "llm_call", **call, "outcome": "ok"},
        {"type": "stop", "reason": "budget", "node": "analyst"},
    ]
    row = interview.Row("dev-01", "cooperative", 1)
    interview._fill(row, events, [], [], sim)
    assert (row.llm_calls, row.failed_calls, row.fallback_calls) == (2, 1, 1)
    assert row.llm_failed == 1 and row.stops == "budget@analyst"
    assert row.cost_usd == pytest.approx(0.02)  # the failed call is billed too
