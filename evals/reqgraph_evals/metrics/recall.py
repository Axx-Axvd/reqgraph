"""Recall of hidden requirements (09_eval): |found ∩ hidden| / |hidden|.

Matching in three steps: embeddings pick up to TOP_K candidates per hidden requirement among the
requirements of the final graph; an LLM judge of another family than the agents decides which
candidates, if any, state the same requirement — one, or several when the system split it in
parts — and whether fully or only partly (the topic without its numbers or a key condition);
20% of the judged references are labelled by a person (label.py) to check the judge (Cohen's
kappa, agreement.py). Every pair is kept for that check.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from reqgraph.graph.edges import Rel
from reqgraph.graph.graph import ArtifactGraph
from reqgraph.graph.nodes import InterviewTurn
from reqgraph.llm.embed import cosine
from reqgraph.llm.prompts import Prompt, read_prompt
from reqgraph.sim.scenario import HiddenRequirement

# 10 candidates, not 3, since 27.12.2026 (evals/validity/candidates-protocol.md): with 3, 15-20% of
# the matches on the full-list labels of T-608 lay outside the candidates; recall before is not
# comparable one to one (evals/reports/candidates-2026-12-27.md).
TOP_K = 10
FLOOR = 0.5  # a candidate less similar than this is not shown to the judge
KINDS = ("BR", "UR", "FR", "NFR", "CON")

Embed = Callable[[Sequence[str]], Awaitable[list[list[float]]]]


@cache
def judge_prompt() -> Prompt:
    return read_prompt("reqgraph_evals", "judge/match")


Level = Literal["full", "partial", "none"]


class Verdict(BaseModel):
    """How the candidates express the reference — fully, partly (the topic without its numbers or
    a key condition) or not at all — and which of them: one, or parts split over several."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    level: Level | None = Field(
        default=None, description="full — полностью, partial — частично, none — ни один"
    )
    matches: list[int] = Field(
        default_factory=list,
        description="номера кандидатов, которые сами или вместе выражают эталон; пусто — ни один",
    )
    reason: str = ""

    @model_validator(mode="after")
    def _level(self) -> "Verdict":
        level: Level = "none" if not self.matches else (self.level or "full")
        if self.matches and level == "none":
            level = "full"  # candidates named but the level said none: the names decide
        object.__setattr__(self, "level", level)
        if level == "none":
            object.__setattr__(self, "matches", [])
        return self

    @field_validator("matches", mode="before")
    @classmethod
    def _numbers(cls, value: Any) -> Any:
        if isinstance(value, int):  # a model may answer with one number, 0 — none
            value = [value]
        if isinstance(value, list):
            return sorted({v for v in value if isinstance(v, int) and v > 0})
        return value


Judge = Callable[[str, list[str]], Awaitable[Verdict]]


@dataclass(frozen=True)
class Found:
    id: str
    text: str
    assumption: bool  # the Analyst's guess, not told by the client


@dataclass
class Pair:
    hidden_id: str
    hidden: str
    found_id: str
    found: str
    similarity: float
    judge: bool  # this candidate is (part of) what the judge matched
    level: Level = "none"  # the judge's level for the whole reference


@dataclass
class Recall:
    hidden: int  # hidden requirements not in the brief
    matched: dict[str, str] = field(default_factory=dict)  # hidden id -> found ids (told only)
    matched_all: dict[str, str] = field(default_factory=dict)  # incl. assumptions and the brief
    partial: dict[str, str] = field(default_factory=dict)  # told only, matched partly
    pairs: list[Pair] = field(default_factory=list)
    in_brief: int = 0

    @property
    def recall(self) -> float:
        """The interview's own recall: hidden requirements outside the brief, told by the client."""
        return len(self.matched) / self.hidden if self.hidden else 0.0

    @property
    def recall_partial(self) -> float:
        """The same, with partial matches counted as found."""
        return (len(self.matched) + len(self.partial)) / self.hidden if self.hidden else 0.0

    @property
    def recall_all(self) -> float:
        """Against the whole reference, the brief and the Analyst's assumptions included."""
        total = self.hidden + self.in_brief
        return len(self.matched_all) / total if total else 0.0


def shared_matches(matched: Mapping[str, str]) -> int:
    """Analysis plan, 4a: of the hidden requirements matched in full, how many share a found
    node with another one (`matched` — hidden id -> "found id, found id"). Counted when the run
    is scored, so the final matrix needs no second look at the sealed references."""
    ids = {h: {x.strip() for x in found.split(",") if x.strip()} for h, found in matched.items()}
    uses: dict[str, int] = {}
    for found in ids.values():
        for x in found:
            uses[x] = uses.get(x, 0) + 1
    return sum(any(uses[x] > 1 for x in found) for found in ids.values())


def by_group(hidden: Sequence[HiddenRequirement], matched: Mapping[str, str]) -> dict[str, float]:
    """T-308: recall of typical and unique hidden requirements outside the brief, apart.
    Empty when the reference is not labelled (a test one before the author's labels)."""
    told = [h for h in hidden if not h.in_brief]
    if not told or any(h.group is None for h in told):
        return {}
    out: dict[str, float] = {}
    for group in ("typical", "unique"):
        ids = {h.id for h in told if h.group == group}
        found = len(ids & matched.keys())
        out[f"hidden_{group}"] = len(ids)
        out[f"matched_{group}"] = found
        out[f"recall_{group}"] = round(found / len(ids), 4) if ids else 0.0
    return out


def found_requirements(graph: ArtifactGraph) -> list[Found]:
    clients = {
        n.id for n in graph.nodes_of("TURN") if isinstance(n, InterviewTurn) and n.role == "client"
    }
    told = {e.src for e in graph.edges if e.rel is Rel.DERIVED_FROM and e.dst in clients}
    found = []
    for kind in KINDS:
        for node in graph.nodes_of(kind):
            title = getattr(node, "title", "")
            text = f"{title}: {getattr(node, 'statement', '')}".strip(": ")
            found.append(Found(node.id, text, node.assumption or node.id not in told))
    return found


KS = (6, 12, 20, 30, 40)  # T-612: recall after k questions; 12 is the questionnaire's length


def question_of(graph: ArtifactGraph) -> dict[str, int]:
    """The question a client turn answers: 0 for the brief, n for the answer to the n-th question
    (turn ids grow in the order the turns were said)."""
    asked, out = 0, {}
    turns = (n for n in graph.nodes_of("TURN") if isinstance(n, InterviewTurn))
    for turn in sorted(turns, key=lambda t: t.id):
        if turn.role == "agent":
            asked += 1
        else:
            out[turn.id] = asked
    return out


def found_after(graph: ArtifactGraph) -> dict[str, int]:
    """After which question each requirement could be written: the last client turn it is derived
    from (T-612). Requirements derived from no client turn are not in the map."""
    asked = question_of(graph)
    at: dict[str, int] = {}
    for e in graph.edges:
        if e.rel is Rel.DERIVED_FROM and e.dst in asked:
            at[e.src] = max(at.get(e.src, 0), asked[e.dst])
    return at


def recall_at(matched: Mapping[str, str], at: Mapping[str, int], hidden: int, k: int) -> float:
    """recall if the interview had stopped after k questions: a hidden requirement counts once
    every part that matched it comes from the first k answers."""
    if not hidden:
        return 0.0
    count = sum(
        all(at.get(i.strip(), k + 1) <= k for i in ids.split(",")) for ids in matched.values()
    )
    return count / hidden


async def recall(
    hidden: Sequence[HiddenRequirement],
    found: Sequence[Found],
    *,
    embed: Embed,
    judge: Judge,
    top_k: int = TOP_K,
    floor: float = FLOOR,
) -> Recall:
    result = Recall(
        hidden=sum(not h.in_brief for h in hidden), in_brief=sum(h.in_brief for h in hidden)
    )
    if not hidden or not found:
        return result
    vectors = await embed([h.statement for h in hidden] + [f.text for f in found])
    hidden_vectors, found_vectors = vectors[: len(hidden)], vectors[len(hidden) :]
    for item, vector in zip(hidden, hidden_vectors, strict=True):
        scored = sorted(
            ((cosine(vector, v), f) for v, f in zip(found_vectors, found, strict=True)),
            key=lambda s: -s[0],
        )
        candidates = [(score, f) for score, f in scored[:top_k] if score >= floor]
        if not candidates:
            continue
        verdict = await judge(item.statement, [f.text for _, f in candidates])
        parts = [f for number, (_, f) in enumerate(candidates, 1) if number in verdict.matches]
        level: Level = verdict.level or "none"
        for number, (score, f) in enumerate(candidates, 1):
            same = number in verdict.matches
            result.pairs.append(
                Pair(item.id, item.statement, f.id, f.text, round(score, 4), same, level)
            )
        if parts:
            ids = ", ".join(sorted(f.id for f in parts))
            told = not item.in_brief and not any(f.assumption for f in parts)  # every part told
            if level == "full":
                result.matched_all[item.id] = ids
                if told:
                    result.matched[item.id] = ids
            elif told:
                result.partial[item.id] = ids
    return result
