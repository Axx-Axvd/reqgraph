"""The interview loop on stub models (T-301): an answer -> the Analyst -> coverage -> a question."""

import json
from collections.abc import Callable
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from reqgraph.agents.graph import build_graph
from reqgraph.agents.nodes import DONE
from reqgraph.agents.runtime import RunContext, checkpoint_serde
from reqgraph.agents.state import AREAS, RunState, initial_state

from .conftest import BRIEF, DRAFT, QUESTION, events_of, stub_models, visited

pytestmark = pytest.mark.anyio

THREAD: Any = {"configurable": {"thread_id": "interview-1"}}
NO_NEED = dict.fromkeys(AREAS, 0)


def recording(answers: list[dict[str, Any]], prompts: list[str]) -> FunctionModel:
    """A model that records its prompts and answers the next item (the last one repeats)."""

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompts.append(str(messages[-1].parts[-1].content))  # type: ignore[union-attr]
        data = answers[min(len(prompts) - 1, len(answers) - 1)]
        return ModelResponse(parts=[TextPart(json.dumps(data, ensure_ascii=False))])

    return FunctionModel(fn)


class Interview:
    """One interview over an in-memory checkpointer, answered step by step."""

    def __init__(self, ctx: RunContext, state: RunState) -> None:
        self.ctx, self.state = ctx, state
        self.graph = build_graph(checkpointer=InMemorySaver(serde=checkpoint_serde()))

    async def start(self) -> dict[str, Any]:
        return dict(await self.graph.ainvoke(self.state, THREAD, context=self.ctx))

    async def answer(self, answer: object) -> dict[str, Any]:
        resume: Command[Any] = Command(resume=answer)
        return dict(await self.graph.ainvoke(resume, THREAD, context=self.ctx))


def interview(ctx: RunContext, **kwargs: Any) -> Interview:
    return Interview(ctx, initial_state(ctx.project.graph, "interview", **kwargs))


async def test_the_analyst_reads_the_brief_then_only_each_new_answer(
    brief_context: Callable[..., RunContext],
) -> None:
    prompts: list[str] = []
    models = stub_models() | {"analyst": recording([{"requirements": []}], prompts)}
    ctx = brief_context(models=models, max_turns=2, max_iter=0)  # no repair rounds after it
    run = interview(ctx, brief=BRIEF)
    out = await run.start()
    assert out["__interrupt__"][0].value == {"question": QUESTION, "turn": 1}
    assert "Стоматологическая клиника" in prompts[0] and "только новые реплики" not in prompts[0]
    out = await run.answer("Врачей четверо: два терапевта, хирург и ортодонт.")
    assert "Врачей четверо" in prompts[1] and "Стоматологическая клиника" not in prompts[1]
    assert "только новые реплики" in prompts[1] and QUESTION in prompts[1]
    out = await run.answer("Отменять запись можно за 2 часа.")
    assert "__interrupt__" not in out and len(prompts) == 3
    assert "Отменять запись" in prompts[2] and "Врачей четверо" not in prompts[2]
    assert out["extracted_upto"] == "TURN-0006"  # 2 brief turns + 2 questions and 2 answers
    assert out["interview_done"] and out["turns"] == 2


async def test_reached_coverage_ends_the_interview_once_its_areas_are_closed(
    brief_context: Callable[..., RunContext],
) -> None:
    actor = {"ref": "patient", "name": "Пациент", "sources": ["TURN-0002"]}  # the first answer
    ask = {"text": QUESTION, "area": "stakeholders"}  # the only area is asked: coverage may end it
    models = stub_models(analyst=DRAFT | {"actors": [actor]}, interviewer=ask)
    ctx = brief_context(models=models, max_iter=0)
    need = NO_NEED | {"stakeholders": 1}
    run = interview(ctx, need=need)
    out = await run.start()  # no brief: nothing known yet, the first question
    assert out["__interrupt__"][0].value["turn"] == 1
    out = await run.answer("Пациенты записываются по телефону.")
    # T-319: the need is reached, but the answer told something: the area is still open
    assert out["__interrupt__"][0].value["turn"] == 2 and out["coverage"].complete
    out = await run.answer("Больше никого.")
    assert out["__interrupt__"][0].value["turn"] == 3  # one empty answer leaves it open
    out = await run.answer("Нет, только пациенты.")
    assert "__interrupt__" not in out and out["turns"] == 3  # the second empty answer closes it
    assert out["coverage"].complete
    assert [e["reason"] for e in events_of(ctx, "interview_end")] == ["coverage"]
    steps = visited(ctx)
    after = steps[len(steps) - steps[::-1].index("coverage") :]
    assert after[:3] == ["modeler", "standards", "ci_check"] and after[-1] == "persist"


async def test_done_ends_the_interview_without_a_turn_or_an_analyst_call(
    brief_context: Callable[..., RunContext],
) -> None:
    ctx = brief_context(models=stub_models(analyst=DRAFT), max_iter=0)
    run = interview(ctx)
    await run.start()
    out = await run.answer(DONE)
    assert "__interrupt__" not in out and out["turns"] == 0
    assert [n for n in out["graph"].nodes.values() if n.kind == "TURN"] == []
    assert [e["role"] for e in events_of(ctx, "llm_call")] == [
        "interviewer",
        "modeler",
        "standards",
    ]
    assert events_of(ctx, "interview_end")[0]["reason"] == "client"
    assert {"agent": "analyst", "reason": "нет новых ответов"} in [
        {k: e[k] for k in ("agent", "reason")} for e in events_of(ctx, "skip")
    ]


async def test_without_the_tracker_the_interviewer_decides_when_to_stop(
    brief_context: Callable[..., RunContext],
) -> None:
    prompts: list[str] = []
    asks: list[dict[str, Any]] = [{"text": QUESTION}, {"text": "Спасибо, всё ясно.", "done": True}]
    models = stub_models() | {"interviewer": recording(asks, prompts)}
    ctx = brief_context(models=models, interviewer="free")
    run = interview(ctx, need=NO_NEED)  # coverage is complete from the start: free mode ignores it
    out = await run.start()
    assert out["__interrupt__"][0].value["question"] == QUESTION
    assert "Покрытие" not in prompts[0]  # M1: no coverage in the prompt
    out = await run.answer("Записываются по телефону.")
    assert "__interrupt__" not in out and out["turns"] == 1
    assert events_of(ctx, "interview_end")[0]["reason"] == "interviewer"


async def test_question_events_name_the_area_but_keep_no_texts(
    brief_context: Callable[..., RunContext],
) -> None:
    models = stub_models() | {
        "interviewer": TestModel(custom_output_args={"text": QUESTION, "area": "exceptions"})
    }
    ctx = brief_context(models=models, max_turns=1)
    run = interview(ctx)
    await run.start()
    await run.answer("Если врач заболел, регистратор обзванивает пациентов.")
    (question,) = events_of(ctx, "question")
    assert question == {"type": "question", "turn": 1, "area": "exceptions"}
    text = json.dumps(events_of(ctx, "coverage") + events_of(ctx, "answer"), ensure_ascii=False)
    assert "заболел" not in text and QUESTION not in text


async def test_a_failed_analyst_call_keeps_the_turns_for_the_next_answer(
    brief_context: Callable[..., RunContext],
) -> None:
    from pydantic_ai.exceptions import ModelHTTPError

    prompts: list[str] = []

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompts.append(str(messages[-1].parts[-1].content))  # type: ignore[union-attr]
        if len(prompts) == 1:
            raise ModelHTTPError(503, "analyst")  # the whole ladder is down on this answer
        return ModelResponse(parts=[TextPart(json.dumps({"requirements": []}))])

    models = stub_models() | {"analyst": FunctionModel(fn)}
    ctx = brief_context(models=models, max_turns=2, max_iter=0)
    run = interview(ctx)
    await run.start()
    out = await run.answer("Записываются по телефону.")
    assert out["__interrupt__"][0].value["turn"] == 2  # the interview goes on
    assert events_of(ctx, "llm_failed")[0]["agent"] == "analyst"
    out = await run.answer("Неявок около 10%.")
    assert "Записываются по телефону" in prompts[1] and "Неявок около 10%" in prompts[1]


async def test_the_interview_ends_when_every_open_area_told_nothing(
    brief_context: Callable[..., RunContext],
) -> None:
    asks = [{"text": "Чего вы хотите добиться?", "area": "goals"}]
    models = stub_models(analyst={"requirements": []}) | {"interviewer": recording(asks, [])}
    ctx = brief_context(models=models, max_turns=10, max_iter=0)
    run = interview(ctx, need=NO_NEED | {"goals": 1})
    await run.start()
    out = await run.answer("Пока не думали.")  # nothing new: one empty answer leaves it open
    assert out["__interrupt__"][0].value["turn"] == 2
    out = await run.answer("Не знаю.")  # the second empty answer closes the only open area
    assert "__interrupt__" not in out and out["turns"] == 2
    assert [e["reason"] for e in events_of(ctx, "interview_end")] == ["saturated"]


async def test_the_interviewer_sees_what_is_known_of_the_area_it_asks_about(
    brief_context: Callable[..., RunContext],
) -> None:
    prompts: list[str] = []
    asks = [{"text": "Чего вы хотите добиться?", "area": "goals"}]
    models = stub_models(analyst=DRAFT) | {"interviewer": recording(asks, prompts)}
    ctx = brief_context(models=models, max_turns=2, max_iter=0)
    run = interview(ctx, need=NO_NEED | {"goals": 2})
    await run.start()
    assert "goals ещё не спрашивали" in prompts[0]
    await run.answer("Хотим, чтобы половина записей шла через сайт за полгода.")
    assert "goals уже спрашивали" in prompts[1]
    assert "Доля онлайн-записей должна вырасти с 0% до 50% за 6 месяцев." in prompts[1]


async def test_saturation_waits_for_every_area_to_be_asked_once(
    brief_context: Callable[..., RunContext],
) -> None:
    con = {**DRAFT["requirements"][-1], "assumption": False, "sources": ["TURN-0001"]}
    analyst = recording([{"requirements": [con]}, {"requirements": []}], [])  # the brief tells it
    asks = [{"text": "Чего вы хотите добиться?", "area": "goals"}]
    models = stub_models() | {"analyst": analyst, "interviewer": recording(asks, [])}
    ctx = brief_context(models=models, max_turns=10, max_iter=0)
    run = interview(ctx, brief=BRIEF, need=NO_NEED | {"goals": 1, "constraints": 1})
    await run.start()
    out = await run.answer(
        "Пока не думали."
    )  # goals is closed; constraints are covered, never asked
    assert out["__interrupt__"][0].value["turn"] == 2


async def test_coverage_from_the_brief_ends_the_interview_only_after_every_area_is_asked(
    brief_context: Callable[..., RunContext],
) -> None:
    """T-318: a rich brief fills every area at once; the interview still asks about each one
    (the rule of T-305), and ends by coverage only when both are closed (T-319)."""
    actor = {"ref": "patient", "name": "Пациент", "sources": ["TURN-0001"]}
    con = {**DRAFT["requirements"][-1], "assumption": False, "sources": ["TURN-0001"]}
    analyst = recording([{"actors": [actor], "requirements": [con]}, {"requirements": []}], [])
    asks = [
        {"text": "Кто ещё работает с записью?", "area": "stakeholders"},
        {"text": "Есть ли сроки или бюджет?", "area": "constraints"},
        {"text": "Кто ещё бывает в клинике?", "area": "stakeholders"},
        {"text": "Есть ли требования закона?", "area": "constraints"},
    ]
    models = stub_models() | {"analyst": analyst, "interviewer": recording(asks, [])}
    ctx = brief_context(models=models, max_turns=10, max_iter=0)
    run = interview(ctx, brief=BRIEF, need=NO_NEED | {"stakeholders": 1, "constraints": 1})
    out = await run.start()  # the brief covers both areas, neither has been asked
    assert out["__interrupt__"][0].value["turn"] == 1
    out = await run.answer("Только администратор.")
    assert out["__interrupt__"][0].value["turn"] == 2  # constraints: covered, never asked
    out = await run.answer("Запуститься к весне.")
    assert out["__interrupt__"][0].value["turn"] == 3  # both asked once, both still open
    out = await run.answer("Больше никого.")
    out = await run.answer("Не знаю.")
    assert "__interrupt__" not in out and out["turns"] == 4
    assert [e["reason"] for e in events_of(ctx, "interview_end")] == ["coverage"]


async def test_the_questionnaire_asks_its_fixed_questions_without_an_llm(
    brief_context: Callable[..., RunContext],
) -> None:
    """T-405, B3: the questions come one by one from interviewer/questionnaire.md, no model asks;
    the interview ends when they run out."""
    from reqgraph.agents.nodes import questionnaire

    questions = questionnaire()
    assert 10 <= len(questions) <= 15
    ctx = brief_context(interviewer="questionnaire")
    run = interview(ctx, need=NO_NEED)
    out = await run.start()
    asked = [out["__interrupt__"][0].value["question"]]
    for _ in range(len(questions)):
        out = await run.answer("Не знаю.")
        if "__interrupt__" in out:
            asked.append(out["__interrupt__"][0].value["question"])
    assert asked == questions
    assert "interviewer" not in [e["role"] for e in events_of(ctx, "llm_call")]
    assert events_of(ctx, "interview_end")[0]["reason"] == "questionnaire"


NARROW = {"text": "Что делать в сбоях, например, если врач заболел?", "area": "exceptions"}
OPEN = {"text": "Что может пойти не так и как тогда поступать?", "area": "exceptions"}


async def test_a_narrow_question_is_asked_again_once_with_the_reasons(
    brief_context: Callable[..., RunContext],
) -> None:
    prompts: list[str] = []
    models = stub_models() | {"interviewer": recording([NARROW, OPEN], prompts)}
    ctx = brief_context(models=models, max_turns=1, max_iter=0)
    out = await interview(ctx).start()
    assert out["__interrupt__"][0].value["question"] == OPEN["text"]  # T-321
    assert len(prompts) == 2 and "<question>" not in prompts[0]
    assert NARROW["text"] in prompts[1] and "примеры" in prompts[1]
    (retry,) = events_of(ctx, "question_retry")
    assert retry == {"type": "question_retry", "turn": 1, "reasons": 1}  # no texts in events
    assert [e["area"] for e in events_of(ctx, "question")] == ["exceptions"]
    assert [e["role"] for e in events_of(ctx, "llm_call")] == ["interviewer", "interviewer"]


async def test_the_second_question_is_kept_even_if_narrow(
    brief_context: Callable[..., RunContext],
) -> None:
    prompts: list[str] = []
    models = stub_models() | {"interviewer": recording([NARROW], prompts)}
    ctx = brief_context(models=models, max_turns=1, max_iter=0)
    out = await interview(ctx).start()
    assert out["__interrupt__"][0].value["question"] == NARROW["text"]
    assert len(prompts) == 2 and len(events_of(ctx, "question_retry")) == 1


async def test_without_the_tracker_the_question_is_not_checked(
    brief_context: Callable[..., RunContext],
) -> None:
    prompts: list[str] = []
    models = stub_models() | {"interviewer": recording([NARROW], prompts)}
    ctx = brief_context(models=models, interviewer="free", max_turns=1, max_iter=0)
    out = await interview(ctx, need=NO_NEED).start()
    assert out["__interrupt__"][0].value["question"] == NARROW["text"]  # M1 stays as it was
    assert len(prompts) == 1 and events_of(ctx, "question_retry") == []


async def test_a_budget_stop_on_the_second_question_stops_the_run(
    brief_context: Callable[..., RunContext], monkeypatch: pytest.MonkeyPatch
) -> None:
    from reqgraph.llm.router import BudgetExceeded

    original = RunContext.ask
    calls: list[str] = []

    async def ask(self: RunContext, role: str, *args: Any, **kwargs: Any) -> Any:
        calls.append(role)
        if role == "interviewer" and calls.count("interviewer") == 2:
            raise BudgetExceeded("the run budget is spent")
        return await original(self, role, *args, **kwargs)

    monkeypatch.setattr(RunContext, "ask", ask)
    models = stub_models() | {"interviewer": recording([NARROW], [])}
    ctx = brief_context(models=models, max_turns=1, max_iter=0)
    out = await interview(ctx).start()
    assert "__interrupt__" not in out and out["stop"] == "budget"
    assert {"type": "stop", "reason": "budget", "node": "interviewer"} in events_of(ctx, "stop")


async def test_the_hybrid_asks_the_questionnaire_first_then_the_tracker_goes_on(
    brief_context: Callable[..., RunContext],
) -> None:
    """T-802: the fixed questions of B3 with their areas, no model asks and coverage does not end
    the interview while they last; then the tracker of M2 asks about what is still missing."""
    from reqgraph.agents.nodes import QUESTIONNAIRE_AREAS, questionnaire

    questions = questionnaire()
    assert len(questions) == len(QUESTIONNAIRE_AREAS)
    prompts: list[str] = []
    ask = {"text": "Чего вы хотите добиться за первый год?", "area": "goals"}
    models = stub_models() | {"interviewer": recording([ask], prompts)}
    ctx = brief_context(models=models, interviewer="hybrid", max_turns=len(questions) + 1)
    run = interview(ctx, need=NO_NEED | {"goals": 1})  # complete only after a told goal
    out = await run.start()
    asked = [out["__interrupt__"][0].value["question"]]
    for _ in range(len(questions)):
        out = await run.answer("Не знаю.")
        if "__interrupt__" in out:
            asked.append(out["__interrupt__"][0].value["question"])
    assert asked == [*questions, ask["text"]]
    assert len(prompts) == 1 and "goals уже спрашивали" in prompts[0]  # the tracker saw them
    areas = [e["area"] for e in events_of(ctx, "question")]
    assert areas == [*QUESTIONNAIRE_AREAS, "goals"]
    assert [e["role"] for e in events_of(ctx, "llm_call")].count("interviewer") == 1


async def test_the_hybrid_is_not_ended_by_coverage_during_its_questionnaire(
    brief_context: Callable[..., RunContext],
) -> None:
    """With no need every area is covered at once: M2 would stop after each area is asked and
    closed; the hybrid still asks every fixed question, then the tracker ends it."""
    from reqgraph.agents.nodes import questionnaire

    ctx = brief_context(interviewer="hybrid", max_turns=40, max_iter=0)
    run = interview(ctx, need=NO_NEED)
    out = await run.start()
    for _ in range(len(questionnaire())):
        assert "__interrupt__" in out
        out = await run.answer("Не знаю.")
    assert "__interrupt__" not in out and out["turns"] == len(questionnaire())
    assert [e["reason"] for e in events_of(ctx, "interview_end")] == ["coverage"]
    assert "interviewer" not in [e["role"] for e in events_of(ctx, "llm_call")]


async def test_a_script_replays_the_questions_of_a_kept_interview_without_an_llm(
    brief_context: Callable[..., RunContext],
) -> None:
    """T-806: interviewer="script" asks the kept questions in order and ends when they run out."""
    script = ("Кто работает с системой?", "Что бывает, если клиент не пришёл?")
    ctx = brief_context(interviewer="script", script=script, max_turns=5, max_iter=0)
    run = interview(ctx, need=NO_NEED)
    out = await run.start()
    asked = [out["__interrupt__"][0].value["question"]]
    out = await run.answer("Администратор.")
    asked.append(out["__interrupt__"][0].value["question"])
    out = await run.answer("Ждём 15 минут.")
    assert "__interrupt__" not in out and asked == list(script)
    assert "interviewer" not in [e["role"] for e in events_of(ctx, "llm_call")]
    assert events_of(ctx, "interview_end")[0]["reason"] == "script"


ASSUMED_FR = {
    "ref": "fr_status",
    "kind": "FR",
    "title": "Статусы заказа",
    "statement": "Система должна хранить статусы заказа: принят, готовится, доставлен.",
    "area": "data",
    "acceptance": ["У заказа хранится текущий статус"],
    "assumption": True,
}


@pytest.mark.parametrize("refine", [False, True])
async def test_the_refine_analyst_sees_its_assumptions_and_the_rule(
    brief_context: Callable[..., RunContext], refine: bool
) -> None:
    """T-806: with refine the graph marks assumptions and the prompt ends with analyst/refine.md;
    without it the prompt is the one of S6."""
    prompts: list[str] = []
    answers: list[dict[str, Any]] = [{"requirements": [ASSUMED_FR]}, {"requirements": []}]
    models = stub_models() | {"analyst": recording(answers, prompts)}
    ctx = brief_context(models=models, max_turns=1, max_iter=0, refine=refine)
    run = interview(ctx, brief=BRIEF)
    await run.start()
    await run.answer("Статусы: новый, собирается, в пути, доставлен.")
    rule = "Сказанное раньше в общих словах"
    marked = "допущение] Статусы заказа"
    assert (rule in prompts[1]) is refine and (marked in prompts[1]) is refine
