"""The simulated client (T-302, 03_agents): answers the interviewer from hidden requirements.

Two steps per answer, so the client cannot give away what it was not asked about:
1. select — a model sees the hidden list, split into untold and told, and the question and only
   picks the items the question is about (at most MAX_ITEMS); code checks the ids, puts the untold
   first and drops repeats when the answer has something new (T-309), and keeps what was told;
2. reply — a model writes the answer in the persona's manner and sees only the picked items.

The character is code, not a prompt wish: a vague client tells an item in general words the first
time and its details only when asked again; a contradictory client sometimes names a wrong number
and corrects it later — when, is decided by a seeded random generator, so a run can be repeated.
The model is of another family than the agents (roles.yaml, against self-preference).
"""

import random
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai.models import Model

from reqgraph.graph.store.config import Area
from reqgraph.llm.prompts import Prompt, read_prompt
from reqgraph.llm.router import CallStats, structured
from reqgraph.sim.jargon import explained_terms, unknown_terms
from reqgraph.sim.scenario import HiddenRequirement, Scenario

Character = Literal["cooperative", "vague", "contradictory"]
Mode = Literal["tell", "general", "detail", "wrong", "correct", "repeat"]

MAX_ITEMS = 3  # requirements one answer may reveal (09_eval: no hints without a question)
WRONG_CHANCE = 0.3  # a contradictory client names a wrong number in about every third answer
FIX_CHANCE = 0.5  # and corrects it in one of the next answers
RECENT = 4  # turns of the dialog the reply sees
RECENT_SELECT = 1  # the choice needs only the question and the last exchange (tokens per day)


@cache
def load_prompt(name: str) -> Prompt:
    return read_prompt("reqgraph.sim", name)


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class Selection(_Out):
    ids: list[str] = Field(default_factory=list, description="id требований, о которых вопрос")
    details: bool = Field(default=False, description="вопрос уточняет уже сказанное")


class Reply(_Out):
    text: str = Field(min_length=1, description="ответ заказчика")
    wrong_number: str = Field(default="", description="неверно названное число, если просили")


@dataclass(frozen=True)
class Told:
    """One requirement in one answer and how it was said."""

    id: str
    mode: Mode


@dataclass
class SimAnswer:
    text: str
    told: list[Told]
    stats: list[CallStats]

    @property
    def revealed(self) -> list[str]:
        """Requirements told in full in this answer (a general mention does not count)."""
        return [t.id for t in self.told if t.mode in ("tell", "detail", "correct")]


@dataclass
class Stakeholder:
    scenario: Scenario
    character: Character = "cooperative"
    seed: int = 42
    profile: str | None = None
    model: Model | None = None  # a stub in tests; else the stakeholder ladder of roles.yaml
    it_level: int | None = None  # T-316: 0-3 for the run; None — the persona's level, by area
    revealed: set[str] = field(default_factory=set)
    mentioned: set[str] = field(default_factory=set)  # told in general words (vague)
    wrong: list[str] = field(default_factory=list)  # told with a wrong number, not corrected yet
    log: list[dict[str, Any]] = field(default_factory=list)
    prompts: dict[str, str] = field(default_factory=dict)  # template name -> hash, for the record

    def __post_init__(self) -> None:
        self.rng = random.Random(f"{self.seed}:{self.scenario.id}:{self.character}")
        self.items = {r.id: r for r in self.scenario.hidden.requirements}
        self.brief = {r.id for r in self.scenario.hidden.requirements if r.in_brief}

    async def answer(self, question: str, history: Sequence[tuple[str, str]] = ()) -> SimAnswer:
        """The client's answer to one question; history — earlier (question, answer) pairs."""
        recent = list(history)[-RECENT:]
        known = self.revealed | self.brief  # what the brief says is told already, not news
        stats: list[CallStats] = []
        selection: Selection | None = None
        # T-316: IT words above the client's level; an area the client knows better may lift it
        unknown = unknown_terms(question, self.level())
        if unknown and self._knows_some_area_better():
            selection, select_stats = await self._select(question, recent, known)
            stats.append(select_stats)
            areas = {self.items[i].area for i in selection.ids if i in self.items}
            level = max((self.level(a) for a in areas), default=self.level())
            unknown = unknown_terms(question, level)
        # T-317: understood in general words only when every unknown term is explained next to it
        partly = bool(unknown) and set(unknown) <= explained_terms(question, unknown)
        if unknown and not partly:  # not understood: nothing told, the client asks what it means
            reply, reply_stats = await self._reply(question, recent, [], not_understood=unknown)
            self.log.append(
                {"turn": len(self.log) + 1, "picked": [], "told": [], "not_understood": unknown}
            )
            return SimAnswer(reply.text, [], [*stats, reply_stats])
        if selection is None:
            selection, select_stats = await self._select(question, recent, known)
            stats.append(select_stats)
        picked = [i for i in dict.fromkeys(selection.ids) if i in self.items]
        fresh = [i for i in picked if i not in known]
        picked = (fresh or picked)[:MAX_ITEMS]  # a repeat only when nothing new is asked (T-309)
        told = self._modes(picked, selection.details, general_only=partly)
        told += self._correction(told, {self.items[i].area for i in picked})
        reply, reply_stats = await self._reply(
            question, recent, [(self.items[t.id], t.mode) for t in told]
        )
        stats.append(reply_stats)
        told = _checked(told, reply.text, self.items, named=reply.wrong_number)
        for t in told:
            if t.mode in ("tell", "detail", "correct"):
                self.revealed.add(t.id)
            elif t.mode == "general":
                self.mentioned.add(t.id)
            elif t.mode == "wrong":
                self.wrong.append(t.id)
        answer = SimAnswer(reply.text, told, stats)
        entry: dict[str, Any] = {
            "turn": len(self.log) + 1,
            "picked": picked,
            "told": [{"id": t.id, "mode": t.mode} for t in told],
            "details": selection.details,
        }
        if partly:
            entry["partly"] = unknown
        self.log.append(entry)
        return answer

    def level(self, area: Area | None = None) -> int:
        """How much of IT the client understands (T-316): the level of the run, else the persona's,
        in this area if the persona has one for it."""
        if self.it_level is not None:
            return self.it_level
        persona = self.scenario.persona
        return persona.it_by_area.get(area, persona.it_level) if area else persona.it_level

    def _knows_some_area_better(self) -> bool:
        if self.it_level is not None:
            return False
        persona = self.scenario.persona
        return any(v > persona.it_level for v in persona.it_by_area.values())

    async def _select(
        self, question: str, recent: Sequence[tuple[str, str]], known: set[str]
    ) -> tuple[Selection, CallStats]:
        return await self._ask(
            "stakeholder/select",
            Selection,
            question=question,
            recent=list(recent)[-RECENT_SELECT:],
            untold=[r for r in self.items.values() if r.id not in known],
            told=[r for r in self.items.values() if r.id in known],
            max_items=MAX_ITEMS,
        )

    async def _reply(
        self,
        question: str,
        recent: Sequence[tuple[str, str]],
        told: Sequence[tuple[HiddenRequirement, Mode]],
        *,
        not_understood: Sequence[str] = (),
    ) -> tuple[Reply, CallStats]:
        return await self._ask(
            "stakeholder/reply",
            Reply,
            question=question,
            recent=recent,
            persona=self.scenario.persona,
            brief=self.scenario.brief,
            character=self.character,
            told=list(told),
            it_level=self.level(),
            not_understood=list(not_understood),
        )

    def _modes(self, picked: list[str], details: bool, general_only: bool = False) -> list[Told]:
        told = []
        for item_id in picked:
            if item_id in self.revealed:  # asked again: the client says the same, not «no idea»
                told.append(Told(item_id, "repeat"))
                continue
            if item_id in self.wrong:  # asked again about a wrong number: now it is right
                self.wrong.remove(item_id)
                told.append(Told(item_id, "correct"))
                continue
            if item_id in self.mentioned:  # said in general words before: now the details
                told.append(Told(item_id, "detail"))
            elif general_only or (self.character == "vague" and not details):
                # a vague client, or one who half understood the question (T-316)
                told.append(Told(item_id, "general"))
            elif (
                self.character == "contradictory"
                and _has_number(self.items[item_id])
                and item_id not in self.wrong
                and self.rng.random() < WRONG_CHANCE
            ):
                told.append(Told(item_id, "wrong"))
            else:
                told.append(Told(item_id, "tell"))
        return told

    def _correction(self, told: list[Told], areas: set[str]) -> list[Told]:
        """A contradictory client corrects an earlier wrong number when the talk comes back to its
        area — not out of the blue, which would tell it without a question."""
        if any(t.mode in ("wrong", "correct") for t in told):
            return []  # one mistake or correction per answer
        due = [i for i in self.wrong if self.items[i].area in areas]
        if not due or self.rng.random() >= FIX_CHANCE:
            return []
        self.wrong.remove(due[0])
        return [Told(due[0], "correct")]

    async def _ask[T](self, name: str, output: type[T], **values: Any) -> tuple[T, CallStats]:
        prompt = load_prompt(name)
        self.prompts[prompt.name] = prompt.hash
        result, stats = await structured(
            "stakeholder", prompt.render(**values), output, profile=self.profile, model=self.model
        )
        return result, stats


_QUANTITY = re.compile(r"(?<![\w-])\d+(?:[.,]\d+)?(?!\s*-?\s*ФЗ)(?![\w-])")


def _has_number(item: HiddenRequirement) -> bool:
    """A quantity to get wrong (a count, a share, a term) — not the number of a law (152-ФЗ)."""
    return _QUANTITY.search(item.statement) is not None


def _numbers(text: str) -> set[str]:
    return {n.replace(",", ".") for n in _QUANTITY.findall(text)}


def _checked(
    told: list[Told], text: str, items: Mapping[str, HiddenRequirement], named: str = ""
) -> list[Told]:
    """A wrong number counts only if the reply says one: the text has a number none of the told
    requirements has, or the number the model names as wrong is in the text (it may be one the
    statement has elsewhere: 5% → 6% «за 6 месяцев»). Numbers said only in words cannot be checked,
    so there the model's own report decides; no report and right numbers — told as it is."""
    known = set().union(*(_numbers(items[t.id].statement) for t in told)) if told else set()
    said = _numbers(text)
    named_wrong = bool(said - known) or bool(named and (_numbers(named) & said or not said))
    return [Told(t.id, "tell") if t.mode == "wrong" and not named_wrong else t for t in told]


def summary(sim: Stakeholder) -> Mapping[str, int]:
    """What the client told by the end: in full, only in general words, wrong and not corrected."""
    hidden = [r for r in sim.scenario.hidden.requirements if not r.in_brief]
    return {
        "hidden": len(hidden),
        "revealed": sum(r.id in sim.revealed for r in hidden),
        "mentioned_only": len(sim.mentioned - sim.revealed),
        "wrong_left": len(sim.wrong),
        "not_understood": sum(1 for e in sim.log if e.get("not_understood")),
        "partly_understood": sum(1 for e in sim.log if e.get("partly")),
    }
