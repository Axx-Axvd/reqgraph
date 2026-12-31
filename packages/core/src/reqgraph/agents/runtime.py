"""Run context: what nodes use but the checkpointer does not store (LangGraph context_schema).

The project files (for the checks), the store to persist into, stub or pinned models, the event
log and the limits of the run. Events never carry prompts, answers or keys: only who, what model,
how many tokens and how much money (CLAUDE.md, security).
"""

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from pydantic_ai.models import Model

from reqgraph.agents.prompts import Prompt
from reqgraph.agents.state import (
    BudgetState,
    Coverage,
    Mode,
    RepairTask,
    RunState,
    initial_state,
)
from reqgraph.checks.report import CIReport
from reqgraph.graph.edges import Rel
from reqgraph.graph.graph import ArtifactGraph
from reqgraph.graph.store.base import ProjectStore
from reqgraph.graph.store.project import Project
from reqgraph.llm.router import CallStats, structured


class EventSink(Protocol):
    def emit(self, type: str, **payload: Any) -> None: ...


@dataclass
class MemoryEvents:
    """Events in a list: tests and the CLI summary."""

    events: list[dict[str, Any]] = field(default_factory=list)

    def emit(self, type: str, **payload: Any) -> None:
        self.events.append({"type": type, **payload})


@dataclass
class JsonlEvents:
    """One JSON object per line, appended: the offline form of run_events (02_arch)."""

    path: Path

    def emit(self, type: str, **payload: Any) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        event = {"type": type, "ts": datetime.now(UTC).isoformat(), **payload}
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")


@dataclass
class RunContext:
    project: Project  # files of the models for the checks; the graph itself lives in the state
    store: ProjectStore | None = None  # persist saves here; None — nothing is written
    events: EventSink = field(default_factory=MemoryEvents)
    models: Mapping[str, Model] = field(default_factory=dict)  # role (or "*") -> stub model
    profile: str | None = None  # roles.yaml profile; None — the default one
    offline: bool = False  # checks without Kroki
    max_iter: int = 5  # repair rounds (05_ci)
    max_turns: int = 40  # interview questions (03_agents)
    reviewer: Literal["llm", "template"] = "llm"  # template: the «without Reviewer» ablation
    # free: no coverage tracker (M1, H1); questionnaire: fixed questions, no model (B3, T-405);
    # hybrid: the questionnaire first, then the coverage tracker (after S6, T-802);
    # script: the questions of a kept interview in order, no model (replays, T-806)
    interviewer: Literal["coverage", "free", "questionnaire", "hybrid", "script"] = "coverage"
    script: tuple[str, ...] = ()  # the questions of interviewer="script"
    # T-806: the Analyst sees its assumptions and updates what a client told in general words
    # once the details come; off — the Analyst of S6
    refine: bool = False
    # False: agents do not check their own answers (B2, T-405) — only the schema parse stays
    self_checks: bool = True

    @classmethod
    def for_project(cls, project: Project, **options: Any) -> "RunContext":
        """Limits and the model profile from reqgraph.yaml; options override them."""
        config = project.config
        settings: dict[str, Any] = {
            "profile": config.models.profile,
            "max_iter": config.checks.max_iterations,
            "max_turns": config.interview.max_turns,
        }
        return cls(project=project, **(settings | options))

    def initial_state(
        self, mode: Mode, *, budget: BudgetState | None = None, brief: str | None = None
    ) -> RunState:
        """The project graph and the coverage thresholds of reqgraph.yaml."""
        need = {str(area): n for area, n in self.project.config.interview.coverage_need.items()}
        return initial_state(
            self.project.graph, mode, budget=budget, need=need or None, brief=brief
        )

    async def ask[T](
        self,
        role: str,
        prompt: str,
        output_type: type[T],
        budget: BudgetState,
        *,
        template: Prompt | None = None,
    ) -> tuple[T, BudgetState]:
        """One LLM call through llm/ (ADR-013): budget checked and counted, an llm_call event
        with the template name and hash (experiment records, CLAUDE.md)."""
        run_budget = budget.to_run_budget()
        prompt_info = (
            {} if template is None else {"prompt": template.name, "prompt_hash": template.hash}
        )

        def failed(stats: CallStats) -> None:  # a call that gave up is billed and recorded too
            if stats.outcome == "failed":
                self.events.emit("llm_call", **asdict(stats), **prompt_info)

        output, stats = await structured(
            role,
            prompt,
            output_type,
            profile=self.profile,
            budget=run_budget,
            model=self.models.get(role) or self.models.get("*"),
            on_call=failed,
        )
        self.events.emit("llm_call", **asdict(stats), **prompt_info)
        return output, BudgetState.of(run_budget)


# Pydantic models of the state and the enums inside them (an edge keeps its relation as Rel)
STATE_TYPES: tuple[type, ...] = (ArtifactGraph, CIReport, Coverage, RepairTask, BudgetState, Rel)


def checkpoint_serde() -> JsonPlusSerializer:
    """The checkpointer may restore only our state types (LangGraph blocks unknown ones)."""
    return JsonPlusSerializer(
        allowed_msgpack_modules=[(t.__module__, t.__name__) for t in STATE_TYPES]
    )
