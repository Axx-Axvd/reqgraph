"""Analyst (T-202): brief -> client turns -> AnalystDraft -> GraphPatch -> guard -> apply."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from reqgraph.agents.analyst import AnalystDraft, to_patch
from reqgraph.agents.common import guarded
from reqgraph.agents.graph import build_graph
from reqgraph.agents.runtime import RunContext
from reqgraph.checks.runner import run_checks
from reqgraph.checks.trace import HasSource
from reqgraph.graph import GraphPatch

from .conftest import BRIEF, DRAFT, events_of, stub_models, turns_graph, visited

pytestmark = pytest.mark.anyio


def scripted(*answers: dict[str, Any]) -> FunctionModel:
    """Answers in turn: the first call gets the first draft, a retry the next; then the last one."""
    calls: list[int] = []

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls.append(1)
        return ModelResponse(
            parts=[
                TextPart(json.dumps(answers[min(len(calls), len(answers)) - 1], ensure_ascii=False))
            ]
        )

    return FunctionModel(fn, model_name="scripted")


def test_draft_becomes_a_patch_with_ids_links_and_sources() -> None:
    graph = turns_graph()
    conversion = to_patch(AnalystDraft.model_validate(DRAFT), graph)
    assert conversion.dropped == []
    result = graph.apply(conversion.patch, actor="agent")
    new = result.graph
    assert {n.kind for n in new.nodes.values()} >= {"ACT", "BR", "UR", "FR", "NFR", "CON"}
    ur = new.nodes[result.id_map[conversion.refs["ur_book"]]]
    assert ur.actor == result.id_map[conversion.refs["patient"]]  # type: ignore[union-attr]
    fr = result.id_map[conversion.refs["fr_remind"]]
    assert {(e.rel.value, e.dst) for e in new.edges if e.src == fr} == {
        ("refines", result.id_map[conversion.refs["ur_book"]]),
        ("derived_from", "TURN-0002"),
    }


def test_invalid_items_are_dropped_with_a_reason_and_the_rest_stays() -> None:
    draft = json.loads(json.dumps(DRAFT))
    del draft["requirements"][3]["metric"]  # NFR without a metric is not an NFR
    draft["requirements"][2]["refines"] = ["ur_book", "nfr_sms"]  # link to the dropped one
    conversion = to_patch(AnalystDraft.model_validate(draft), turns_graph())
    assert conversion.dropped[0].startswith("nfr_sms: ")
    assert "metric" in conversion.dropped[0]
    assert any("nfr_sms" in d for d in conversion.dropped[1:])
    turns_graph().apply(conversion.patch, actor="agent")


def test_existing_requirement_is_updated_only_where_it_changed() -> None:
    graph = turns_graph()
    first = to_patch(AnalystDraft.model_validate(DRAFT), graph)
    result = graph.apply(first.patch, actor="agent")
    fr_id = result.id_map[first.refs["fr_remind"]]
    edit = {
        "requirements": [
            {
                **DRAFT["requirements"][2],
                "ref": fr_id,
                "title": "SMS-напоминание",
                "refines": [],
                "sources": [],
            },
            {**DRAFT["requirements"][0], "ref": fr_id.replace("FR", "BR"), "kind": "UR"},
        ]
    }
    conversion = to_patch(AnalystDraft.model_validate(edit), result.graph)
    (op,) = conversion.patch.ops
    assert op.op == "update" and op.fields == {"title": "SMS-напоминание"}
    assert conversion.dropped == [f"{fr_id.replace('FR', 'BR')}: вид узла BR нельзя сменить на UR"]


async def test_brief_run_writes_requirements_with_their_sources(
    brief_context: Callable[..., RunContext], empty_project: Path
) -> None:
    ctx = brief_context()
    out = await build_graph().ainvoke(ctx.initial_state("brief", brief=BRIEF), context=ctx)
    graph = out["graph"]
    turns = [n for n in graph.nodes.values() if n.kind == "TURN"]
    assert [t.role for t in turns] == ["client", "client"]
    assert "Бриф" not in turns[0].text  # the heading is not a turn
    assert HasSource().run(graph, None) == []  # type: ignore[arg-type]
    (call,) = [e for e in events_of(ctx, "llm_call") if e["role"] == "analyst"]
    assert call["prompt"] == "analyst/extract" and len(call["prompt_hash"]) == 12
    assert (empty_project / "requirements" / "functional.yaml").is_file()  # persisted


async def test_dropped_items_are_retried_once_with_the_reasons(
    brief_context: Callable[..., RunContext],
) -> None:
    broken = json.loads(json.dumps(DRAFT))
    del broken["requirements"][3]["metric"]  # an NFR without a metric
    model = scripted(broken, DRAFT, broken)
    ctx = brief_context(models=stub_models() | {"analyst": model})
    out = await build_graph().ainvoke(ctx.initial_state("brief", brief=BRIEF), context=ctx)
    assert [e["role"] for e in events_of(ctx, "llm_call")].count("analyst") == 2  # once, not twice
    (retry,) = events_of(ctx, "patch_retry")
    assert retry["agent"] == "analyst" and "metric" in retry["reasons"][0]
    assert any(n.kind == "NFR" for n in out["graph"].nodes.values())


async def test_a_user_requirement_without_frs_is_asked_again(
    brief_context: Callable[..., RunContext],
) -> None:
    """T-311: the actions of a UR went into its scenario and no FR refines it — the answer is
    asked once more with that reason (dev-02: 2 FRs instead of 8-11 in one of five repeats)."""
    lean = json.loads(json.dumps(DRAFT))
    lean["requirements"].append(
        {
            "ref": "ur_cancel",
            "kind": "UR",
            "title": "Отмена записи",
            "statement": "Пациент отменяет запись на сайте.",
            "actor": "patient",
            "scenario": ["открывает запись", "отменяет её"],
            "refines": ["br_online"],
            "sources": ["TURN-0002"],
        }
    )
    full = json.loads(json.dumps(lean))
    full["requirements"].append(
        {
            "ref": "fr_cancel",
            "kind": "FR",
            "title": "Отмена записи",
            "statement": "Система должна отменять запись по запросу пациента.",
            "acceptance": ["запись получает статус «отменена»"],
            "refines": ["ur_cancel"],
            "sources": ["TURN-0002"],
        }
    )
    ctx = brief_context(models=stub_models() | {"analyst": scripted(lean, full)}, max_iter=0)
    out = await build_graph().ainvoke(ctx.initial_state("brief", brief=BRIEF), context=ctx)
    (retry,) = events_of(ctx, "patch_retry")
    (reason,) = retry["reasons"]
    assert reason.startswith("ur_cancel «Отмена записи»: ни одно ФТ не уточняет это ПТ")
    assert "несколько родителей" in reason  # one FR for several roles, not a copy per role
    assert len([n for n in out["graph"].nodes.values() if n.kind == "FR"]) == 2


async def test_still_dropped_after_the_retry_is_logged_and_the_rest_applied(
    brief_context: Callable[..., RunContext],
) -> None:
    broken = json.loads(json.dumps(DRAFT))
    del broken["requirements"][3]["metric"]
    ctx = brief_context(models=stub_models() | {"analyst": scripted(broken, broken)}, max_iter=0)
    out = await build_graph().ainvoke(ctx.initial_state("brief", brief=BRIEF), context=ctx)
    (dropped,) = [e for e in events_of(ctx, "dropped") if e["agent"] == "analyst"]
    assert dropped["reasons"][0].startswith("nfr_sms: ")
    kinds = [n.kind for n in out["graph"].nodes.values()]
    assert "NFR" not in kinds and "FR" in kinds


async def test_prompt_carries_turns_as_data_and_the_rules(
    brief_context: Callable[..., RunContext],
) -> None:
    seen: list[str] = []

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append(str(messages[0]))
        return ModelResponse(parts=[TextPart(json.dumps({"requirements": []}))])

    ctx = brief_context(models=stub_models() | {"analyst": FunctionModel(fn)})
    await build_graph().ainvoke(ctx.initial_state("brief", brief=BRIEF), context=ctx)
    prompt = seen[0]
    assert '<turn id="TURN-0002" role="client">' in prompt
    assert "Нужна онлайн-запись" in prompt
    assert "быстро" in prompt  # vague words come from checks/vague_words.yaml
    assert "performance_efficiency" in prompt


async def test_repair_round_shows_only_the_analysts_tasks(
    context: Callable[..., RunContext],
) -> None:
    """On garage61 with a vague FR-001 the Analyst gets one task per round (5 rounds)."""
    seen: list[str] = []

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append(str(messages[0]))
        return ModelResponse(parts=[TextPart(json.dumps({"requirements": []}))])

    ctx = context(models=stub_models() | {"analyst": FunctionModel(fn)})
    fields = {"statement": "Система должна быстро показывать клиенту список услуг."}
    patch = GraphPatch.model_validate({"ops": [{"op": "update", "id": "FR-001", "fields": fields}]})
    state = ctx.initial_state("brief")
    state["graph"] = state["graph"].apply(patch, actor="user").graph
    await build_graph().ainvoke(state, context=ctx)
    # the stub never fixes FR-001: two rounds without progress, then needs_human (T-205)
    assert len(seen) == 1 + 2 and "ISO-001" not in seen[0] and "ISO-001" in seen[1]
    assert visited(ctx).count("analyst") == 3


async def test_reference_checks_still_pass_on_the_brief_result(
    brief_context: Callable[..., RunContext],
) -> None:
    ctx = brief_context()
    out = await build_graph().ainvoke(ctx.initial_state("brief", brief=BRIEF), context=ctx)
    report = await run_checks(ctx.project.with_graph(out["graph"]), offline=True)
    iso = [f for f in report.findings if f.check_id in ("ISO-001", "ISO-003", "TRC-006")]
    assert iso == []


def test_an_edit_keeps_the_fields_the_model_did_not_send() -> None:
    graph = turns_graph()
    first = to_patch(AnalystDraft.model_validate(DRAFT), graph)
    result = graph.apply(first.patch, actor="agent")
    fr_id = result.id_map[first.refs["fr_remind"]]
    edit = {"requirements": [{"ref": fr_id, "kind": "FR", "title": "SMS", "statement": "x"}]}
    (op,) = to_patch(AnalystDraft.model_validate(edit), result.graph).patch.ops
    assert op.fields == {"title": "SMS", "statement": "x"}  # type: ignore[union-attr]


async def test_an_fr_without_acceptance_criteria_is_asked_again(
    brief_context: Callable[..., RunContext],
) -> None:
    """T-311: the prompt asks for acceptance criteria; an answer without them is asked again."""
    bare = json.loads(json.dumps(DRAFT))
    bare["requirements"][2]["acceptance"] = []
    ctx = brief_context(models=stub_models() | {"analyst": scripted(bare, DRAFT)}, max_iter=0)
    out = await build_graph().ainvoke(ctx.initial_state("brief", brief=BRIEF), context=ctx)
    (retry,) = events_of(ctx, "patch_retry")
    assert retry["reasons"] == [
        "fr_remind «Напоминание»: нет критериев приёмки — добавь 1–3 проверяемых в acceptance"
    ]
    (fr,) = [n for n in out["graph"].nodes.values() if n.kind == "FR"]
    assert fr.acceptance


async def test_a_worse_retry_keeps_the_first_answer(
    brief_context: Callable[..., RunContext],
) -> None:
    """T-311: the retry of an answer without acceptance criteria came back without any FR (dev-02,
    H2); losing an FR costs more than missing criteria, so the first answer is applied."""
    bare = json.loads(json.dumps(DRAFT))
    bare["requirements"][2]["acceptance"] = []
    no_fr = json.loads(json.dumps(DRAFT))
    del no_fr["requirements"][2]
    ctx = brief_context(models=stub_models() | {"analyst": scripted(bare, no_fr)}, max_iter=0)
    out = await build_graph().ainvoke(ctx.initial_state("brief", brief=BRIEF), context=ctx)
    (kept,) = events_of(ctx, "kept_first")
    assert kept["first"] < kept["second"]
    assert [n.kind for n in out["graph"].nodes.values()].count("FR") == 1


async def test_an_fr_with_two_actions_is_asked_again(
    brief_context: Callable[..., RunContext],
) -> None:
    """T-313, H5: the ISO-002 heuristic is a reason for the Analyst's retry too."""
    double = json.loads(json.dumps(DRAFT))
    double["requirements"][2]["statement"] = (
        "Система должна отправить пациенту SMS-напоминание и отменить запись по ответу."
    )
    ctx = brief_context(models=stub_models() | {"analyst": scripted(double, DRAFT)}, max_iter=0)
    await build_graph().ainvoke(ctx.initial_state("brief", brief=BRIEF), context=ctx)
    (retry,) = events_of(ctx, "patch_retry")
    (reason,) = retry["reasons"]
    assert reason.startswith("fr_remind «Напоминание»: в одном FR действия «отправить»")


def test_a_repeated_requirement_ref_keeps_both_and_asks_for_a_unique_one() -> None:
    draft = json.loads(json.dumps(DRAFT))
    twin = {**draft["requirements"][2], "statement": "Система должна напоминать о приёме по SMS."}
    draft["requirements"].append(twin)  # the same ref «fr_remind» twice
    conversion = to_patch(AnalystDraft.model_validate(draft), turns_graph())
    tmp_ids = [op.tmp_id for op in conversion.patch.ops if op.op == "add"]
    assert len(tmp_ids) == len(set(tmp_ids))
    assert any("fr_remind" in d and "повторяется" in d for d in conversion.dropped)
    result = turns_graph().apply(conversion.patch, actor="agent")
    frs = [n for n in result.graph.nodes.values() if n.kind == "FR"]
    assert len(frs) == 2
    first = result.id_map[conversion.refs["fr_remind"]]
    assert result.graph.nodes[first].statement == DRAFT["requirements"][2]["statement"]  # type: ignore[union-attr]


def test_a_repeated_actor_ref_is_added_once() -> None:
    draft = json.loads(json.dumps(DRAFT))
    draft["actors"].append({"ref": "patient", "name": "Пациент клиники", "sources": ["TURN-0001"]})
    conversion = to_patch(AnalystDraft.model_validate(draft), turns_graph())
    assert any("patient" in d and "повторяется" in d for d in conversion.dropped)
    result = turns_graph().apply(conversion.patch, actor="agent")
    assert len([n for n in result.graph.nodes.values() if n.kind == "ACT"]) == 1


def test_a_requirement_ref_equal_to_an_actor_ref_does_not_break_the_patch() -> None:
    draft = json.loads(json.dumps(DRAFT))
    draft["requirements"][0]["ref"] = "patient"  # BR named like the actor
    conversion = to_patch(AnalystDraft.model_validate(draft), turns_graph())
    assert any("patient" in d and "повторяется" in d for d in conversion.dropped)
    result = turns_graph().apply(conversion.patch, actor="agent")
    ur = result.graph.nodes[result.id_map[conversion.refs["ur_book"]]]
    assert ur.actor == result.id_map[conversion.refs["patient"]]  # type: ignore[union-attr]


def test_a_link_to_a_shared_ref_goes_to_the_first_item_and_the_guard_drops_a_bad_one() -> None:
    draft = json.loads(json.dumps(DRAFT))
    draft["requirements"][0]["ref"] = "patient"  # BR named like the actor
    draft["requirements"][1]["refines"] = ["patient"]  # so the UR now refines the actor
    graph = turns_graph()
    conversion = to_patch(AnalystDraft.model_validate(draft), graph)
    kept = guarded(conversion.patch, graph, "analyst", [], conversion.dropped)
    assert any("patient" in d and "повторяется" in d for d in kept.dropped)
    graph.apply(kept.patch, actor="agent")
