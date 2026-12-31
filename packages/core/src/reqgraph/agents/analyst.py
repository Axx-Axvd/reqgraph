"""Analyst (03_agents, T-202): brief or interview -> BR, UR, FR, NFR, CON and actors.

The model fills a flat questionnaire (AnalystDraft), not a raw GraphPatch: free models keep it
better, and ids and links are still issued by code. to_patch() turns the draft into a GraphPatch,
checking every new node against its schema first: an invalid item is dropped with the reason,
the rest stays. The node then guards, applies and, if anything was dropped, asks once more.
"""

from dataclasses import dataclass, field
from functools import cache
from typing import Any, Literal, get_args

from langgraph.runtime import Runtime
from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai.exceptions import FallbackExceptionGroup, ModelHTTPError, UnexpectedModelBehavior

from reqgraph.agents.common import ALLOWED, Attempt, apply_with_retry, diff_summary, guarded, start
from reqgraph.agents.prompts import load_prompt
from reqgraph.agents.runtime import RunContext
from reqgraph.agents.state import BudgetState, RepairTask, RunState
from reqgraph.checks.iso import two_actions
from reqgraph.checks.text import vague_dictionary
from reqgraph.graph.edges import Rel
from reqgraph.graph.errors import GraphError
from reqgraph.graph.graph import ArtifactGraph
from reqgraph.graph.nodes import ISO25010, InterviewTurn, Node, NodeKind, Priority, node_from_dict
from reqgraph.graph.patch import AddOp, GraphPatch, LinkOp, Op, RemoveOp, UpdateOp
from reqgraph.graph.store.config import Area
from reqgraph.llm.router import BudgetExceeded

PROVIDER_ERRORS = (ModelHTTPError, FallbackExceptionGroup, UnexpectedModelBehavior, TimeoutError)

RequirementKind = Literal["BR", "UR", "FR", "NFR", "CON"]


class _Draft(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")  # tolerate extra keys from a model


class DraftGoal(_Draft):
    name: str
    unit: str
    target: str
    baseline: float | None = None
    horizon: str | None = None


class DraftMetric(_Draft):
    name: str
    unit: str
    threshold: str
    method: str


class DraftRequirement(_Draft):
    ref: str = Field(description="new: a short latin key (fr_cancel); existing: its id (FR-003)")
    kind: RequirementKind
    title: str
    statement: str
    priority: Priority | None = None
    area: Area | None = None
    acceptance: list[str] = Field(default_factory=list, description="FR only")
    scenario: list[str] = Field(default_factory=list, description="UR only: steps")
    actor: str | None = Field(default=None, description="UR only: ref or id of an actor")
    goal_metric: DraftGoal | None = Field(default=None, description="BR only")
    iso25010: ISO25010 | None = Field(default=None, description="NFR only")
    metric: DraftMetric | None = Field(default=None, description="NFR only")
    constraint_type: Literal["legal", "budget", "time", "tech"] | None = Field(
        default=None, description="CON only"
    )
    refines: list[str] = Field(default_factory=list, description="refs or ids: UR->BR, FR/NFR->UR")
    sources: list[str] = Field(default_factory=list, description="TURN ids of client turns")
    assumption: bool = False


class DraftActor(_Draft):
    ref: str
    name: str
    description: str | None = None
    sources: list[str] = Field(default_factory=list)


class Removal(_Draft):
    id: str
    reason: str


class AnalystDraft(_Draft):
    actors: list[DraftActor] = Field(default_factory=list)
    requirements: list[DraftRequirement] = Field(default_factory=list)
    remove: list[Removal] = Field(default_factory=list, description="repair tasks only")


# fields of each kind that the draft may set (the rest of the node is kept as it is)
_FIELDS: dict[str, tuple[str, ...]] = {
    "BR": ("title", "statement", "priority", "area", "assumption", "goal_metric"),
    "UR": ("title", "statement", "priority", "area", "assumption", "actor", "scenario"),
    "FR": ("title", "statement", "priority", "area", "assumption", "acceptance"),
    "NFR": ("title", "statement", "priority", "area", "assumption", "iso25010", "metric"),
    "CON": ("title", "statement", "area", "assumption", "type"),
    "ACT": ("name", "description"),
}
_DUMMY = {"BR": "BR-000", "UR": "UR-000", "FR": "FR-000", "NFR": "NFR-000", "CON": "CON-000"}


@dataclass
class Conversion:
    patch: GraphPatch
    refs: dict[str, str] = field(default_factory=dict)  # draft ref -> tmp_id or existing id
    dropped: list[str] = field(default_factory=list)


def _requirement_fields(item: DraftRequirement, *, edit: bool = False) -> dict[str, Any]:
    """Fields of a node. An edit of an existing node takes only the fields the model sent: an
    omitted acceptance list must not wipe the criteria (T-205)."""
    data = item.model_dump(
        exclude_none=True, exclude_unset=edit, exclude={"ref", "kind", "refines", "sources"}
    )
    if "constraint_type" in data:
        data["type"] = data.pop("constraint_type")
    return {k: v for k, v in data.items() if k in _FIELDS[item.kind]}


def to_patch(draft: AnalystDraft, graph: ArtifactGraph) -> Conversion:
    """Draft -> GraphPatch. New items get tmp_ids; existing ids are updated where they differ.

    A ref the draft repeats keeps pointing at its first item: a second actor is skipped, a second
    requirement is still added under its own tmp_id. Either way the model is told to rename it.
    """
    conversion = Conversion(GraphPatch(ops=[]))
    ops: list[Op] = []
    refs = conversion.refs
    issued = 0

    def new_tmp() -> str:
        nonlocal issued
        issued += 1
        return f"n{issued}"

    def repeated(ref: str, what: str) -> None:
        conversion.dropped.append(
            f"{ref}: ref «{ref}» повторяется в ответе, {what}; дайте каждому элементу свой ref"
        )

    actors: list[tuple[DraftActor, str]] = []  # new actors and their tmp_ids
    for actor in draft.actors:
        if graph.get(actor.ref) is not None:
            refs[actor.ref] = actor.ref
            continue
        if actor.ref in refs:
            repeated(actor.ref, "вторая роль с ним пропущена")
            continue
        fields = actor.model_dump(exclude_none=True, include={"name", "description"})
        try:
            node_from_dict({"kind": "ACT", "id": "ACT-00", **fields}, actor.ref)
        except GraphError as exc:
            conversion.dropped.append(str(exc))
            continue
        refs[actor.ref] = tmp = new_tmp()
        ops.append(AddOp(op="add", kind=NodeKind.ACT, tmp_id=tmp, fields=fields))
        actors.append((actor, tmp))

    kept: list[tuple[DraftRequirement, str]] = []
    for item in draft.requirements:
        fields = _requirement_fields(item, edit=graph.get(item.ref) is not None)
        if fields.get("actor") is not None:
            actor_ref = refs.get(fields["actor"], fields["actor"])
            known = {tmp for _, tmp in actors} | {n.id for n in graph.nodes_of("ACT")}
            if actor_ref not in known:
                conversion.dropped.append(f"{item.ref}: роли «{fields['actor']}» нет")
                del fields["actor"]
            else:
                fields["actor"] = actor_ref
        existing = graph.get(item.ref)
        if existing is not None:
            if existing.kind != item.kind:
                conversion.dropped.append(
                    f"{item.ref}: вид узла {existing.kind} нельзя сменить на {item.kind}"
                )
                continue
            try:
                changed = _changed(existing, fields)
            except GraphError as exc:
                conversion.dropped.append(str(exc))
                continue
            if changed:
                ops.append(UpdateOp(op="update", id=item.ref, fields=changed))
            refs[item.ref] = item.ref
            kept.append((item, item.ref))
            continue
        try:
            check = {**fields, "actor": None} if "actor" in fields else fields
            node_from_dict({"kind": item.kind, "id": _DUMMY[item.kind], **check}, item.ref)
        except GraphError as exc:
            conversion.dropped.append(str(exc))
            continue
        tmp = new_tmp()
        if item.ref in refs:
            repeated(item.ref, "ссылки по нему ведут к первому элементу")
        else:
            refs[item.ref] = tmp
        ops.append(AddOp(op="add", kind=NodeKind(item.kind), tmp_id=tmp, fields=fields))
        kept.append((item, tmp))

    edges = {(e.src, e.rel, e.dst) for e in graph.edges}

    def link(src: str, rel: Rel, dst: str, label: str) -> None:
        target = refs.get(dst, dst)
        if target == dst and graph.get(dst) is None and not dst.startswith("TURN-"):
            conversion.dropped.append(f"{label}: {rel.value} {dst} — такого требования нет")
            return
        if (src, rel, target) not in edges:
            ops.append(LinkOp.model_validate({"op": "link", "from": src, "rel": rel, "to": target}))

    for item, ref in kept:
        for parent in item.refines:
            link(ref, Rel.REFINES, parent, item.ref)
        for turn in item.sources:
            link(ref, Rel.DERIVED_FROM, turn, item.ref)
    for actor, ref in actors:
        for turn in actor.sources:
            link(ref, Rel.DERIVED_FROM, turn, actor.ref)
    ops += [RemoveOp(op="remove", id=r.id, reason=r.reason) for r in draft.remove]
    conversion.patch = GraphPatch(ops=ops)
    return conversion


def _changed(node: Node, fields: dict[str, Any]) -> dict[str, Any]:
    current = node.model_dump(mode="json")
    probe = node_from_dict({**current, **fields}, node.id).model_dump(mode="json")
    return {k: fields[k] for k in fields if probe.get(k) != current.get(k)}


# --- the prompt ------------------------------------------------------------------------------


@cache
def _vague_terms() -> list[str]:
    vocabulary = vague_dictionary()
    return sorted(vocabulary["ru_lemmas"] | vocabulary["phrases"])


ASSUMED = "допущение"  # T-806: the mark of an assumption in the view of the refine Analyst


def _view(graph: ArtifactGraph, *, assumptions: bool = False) -> list[str]:
    """Requirements and actors as short lines: what the Analyst may see and change. With
    assumptions (T-806) an assumption is marked, so the Analyst knows what to confirm."""
    lines = []
    for node in graph.view(ALLOWED["analyst"]).nodes.values():
        links = [f"{e.rel.value} {e.dst}" for e in graph.edges if e.src == node.id]
        text = getattr(node, "statement", None) or getattr(node, "name", "")
        title = getattr(node, "title", "")
        status = (
            f"{node.status}, {ASSUMED}"
            if assumptions and getattr(node, "assumption", False)
            else node.status
        )
        head = f"{node.id} [{status}] {title}".rstrip()
        lines.append(f"{head}: {text}" + (f" ({'; '.join(links)})" if links else ""))
    return lines


def _turns(graph: ArtifactGraph) -> list[InterviewTurn]:
    return [n for n in graph.nodes_of("TURN") if isinstance(n, InterviewTurn)]


def interviewing(state: RunState) -> bool:
    """The Analyst reads the interview answer by answer: only the turns it has not read yet.
    Repair rounds read every turn again."""
    return state["mode"] == "interview" and state["iteration"] == 0


def new_turns(state: RunState) -> list[InterviewTurn]:
    turns = _turns(state["graph"])
    if not interviewing(state) or state["extracted_upto"] is None:
        return turns
    upto = state["extracted_upto"]
    return [t for t in turns if t.id > upto]  # TURN ids are issued in order, zero-padded


def render(state: RunState, tasks: list[RepairTask], *, refine: bool = False) -> str:
    """The prompt of the Analyst; refine (T-806) marks assumptions in the graph and adds the rule
    of analyst/refine.md, the text of analyst/extract.md stays as in S6."""
    incremental = interviewing(state) and state["extracted_upto"] is not None
    prompt = load_prompt("analyst/extract").render(
        vague_terms=_vague_terms(),
        iso25010=get_args(ISO25010),
        areas=get_args(Area),
        graph=_view(state["graph"], assumptions=refine),
        turns=new_turns(state),
        incremental=incremental,
        tasks=tasks,
    )
    if not refine:
        return prompt
    return prompt + "\n\n" + load_prompt("analyst/refine").render(assumed=ASSUMED)


LOST_FR = "ни одно ФТ не уточняет это ПТ"


def without_frs(draft: AnalystDraft, graph: ArtifactGraph) -> list[str]:
    """UR of the answer that no FR refines (T-311): a free model sometimes writes the system's
    actions only into the UR's scenario, and nothing downstream asks for them — the Modeler has no
    FR to model, the documents no function. The Analyst asks once more with these reasons."""
    refined = {r for item in draft.requirements if item.kind == "FR" for r in item.refines}
    refined |= {
        e.dst
        for e in graph.edges
        if e.rel is Rel.REFINES and getattr(graph.get(e.src), "kind", None) == "FR"
    }
    return [
        f"{item.ref} «{item.title}»: {LOST_FR} — добавь его в refines тех FR, "
        "которые уже описывают нужные действия системы (у FR может быть несколько родителей), "
        "а недостающие действия из его сценария запиши новыми FR; одно и то же действие для "
        "разных ролей — одно FR"
        for item in draft.requirements
        if item.kind == "UR" and item.ref not in refined
    ]


def not_singular(draft: AnalystDraft) -> list[str]:
    """FR of the answer with two actions in one (T-313, H5): the ISO-002 heuristic, so the check
    and the Analyst agree."""
    found = []
    for item in draft.requirements:
        what = two_actions(item.statement) if item.kind == "FR" else None
        if what is not None:
            found.append(
                f"{item.ref} «{item.title}»: в одном FR {what} — раздели на отдельные FR, "
                "у каждого свои критерии приёмки"
            )
    return found


def without_acceptance(draft: AnalystDraft) -> list[str]:
    """FR of the answer without acceptance criteria (T-311): the prompt asks for 1-3, yet a free
    model now and then leaves them out for every FR of an answer (ISO-003 on all of them)."""
    return [
        f"{item.ref} «{item.title}»: нет критериев приёмки — добавь 1–3 проверяемых в acceptance"
        for item in draft.requirements
        if item.kind == "FR" and not item.acceptance
    ]


def cost(attempt: Attempt) -> int:
    """How bad an answer is (T-311): a UR without FRs is lost content nobody restores later, so it
    weighs three times an item dropped or an FR without acceptance criteria (ISO-003 catches those
    and the repair loop fixes them)."""
    return sum(3 if LOST_FR in reason else 1 for reason in attempt.dropped)


async def analyst(state: RunState, runtime: Runtime[RunContext]) -> dict[str, Any]:
    ctx = start(runtime, "analyst")
    if state["stop"] is not None:
        return {}
    mine = [t for t in state["tasks"] if t.owner == "analyst"]
    rest = [t for t in state["tasks"] if t.owner != "analyst"]
    if state["iteration"] > 0 and not mine:
        ctx.events.emit("skip", agent="analyst", reason="нет задач ремонта")
        return {}
    graph = state["graph"]
    turns = new_turns(state)
    read: dict[str, Any] = {}
    if interviewing(state):
        if not [t for t in turns if t.role == "client"]:
            ctx.events.emit("skip", agent="analyst", reason="нет новых ответов")
            return {}
        read = {"extracted_upto": turns[-1].id}
    prompt = render(state, mine, refine=ctx.refine)
    budget: list[BudgetState] = [state["budget"]]

    async def ask(text: str) -> Attempt:
        draft, budget[0] = await ctx.ask(
            "analyst", text, AnalystDraft, budget[0], template=load_prompt("analyst/extract")
        )
        conversion = to_patch(draft, graph)
        problems = list(conversion.dropped)
        if ctx.self_checks:  # B2 (T-405): no checks of its own, only the parse
            problems += [
                *without_frs(draft, graph),
                *without_acceptance(draft),
                *not_singular(draft),
            ]
        return guarded(conversion.patch, graph, "analyst", mine, problems)

    async def retry(reasons: str) -> Attempt:
        return await ask(prompt + "\n\n" + load_prompt("analyst/retry").render(error=reasons))

    try:
        result = await apply_with_retry(ctx, "analyst", graph, await ask(prompt), retry, cost)
    except BudgetExceeded:
        ctx.events.emit("stop", reason="budget", node="analyst")
        return {"stop": "budget", "tasks": rest, "budget": budget[0]}
    except PROVIDER_ERRORS as exc:
        if not interviewing(state):
            raise
        # every model of the ladder failed on this answer: the interview goes on, the turns stay
        # unread and the next pass reads them again (free tiers run out of requests per day)
        ctx.events.emit("llm_failed", agent="analyst", error=type(exc).__name__)
        return {"budget": budget[0]}
    update: dict[str, Any] = {"budget": budget[0], "tasks": rest}
    if result is None:  # the turns stay unread: the next pass gets them again
        return update
    ctx.events.emit("agent_end", agent="analyst", diff=diff_summary(result.diff))
    return update | {"graph": result.graph, **read}
