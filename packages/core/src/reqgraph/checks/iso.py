"""ISO-001…006: quality of requirement wording (own checklist after ISO/IEC/IEEE 29148, no text
of the standard): no vague words, one requirement — one statement, verifiable, no TBD, EARS form,
no two similar requirements with different numbers."""

import re

from rapidfuzz import fuzz

from reqgraph.checks.base import BaseCheck, CheckContext, Finding
from reqgraph.checks.registry import register
from reqgraph.checks.text import (
    REQUIREMENT_KINDS,
    Quantity,
    quantities,
    requirement_texts,
    vague_terms,
    words,
)
from reqgraph.graph.graph import ArtifactGraph
from reqgraph.graph.nodes import FunctionalReq, Node, NonFunctionalReq

_MODAL = {"должный", "должен", "shall"}
_PLACEHOLDER = re.compile(
    r"\b(TBD|TBA|TODO|FIXME|XXX)\b|\?{2,}|уточнить позже|будет уточнено|определить позже",
    re.IGNORECASE,
)
_EARS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"^система должна\b",  # ubiquitous
        r"^когда\b.+,\s*система должна\b",  # event-driven
        r"^(пока|в то время как|во время)\b.+,\s*система должна\b",  # state-driven
        r"^если\b.+,\s*(то\s+)?система должна\b",  # unwanted behaviour
        r"^(где|при наличии|в случае)\b.+,\s*система должна\b",  # optional feature
        # time trigger: «За 24 ч до …», «В первый рабочий день месяца …», «Каждый час …»
        r"^(за|через|после|в течение|в|во|каждый|каждую|каждое|ежедневно|ежемесячно)\b"
        r".+?,?\s*система должна\b",
        r"^(when|while|if|where)\b.+,\s*(then\s+)?the system shall\b",
        r"^the system shall\b",
    )
]


def _requirements(graph: ArtifactGraph) -> list[Node]:
    return [n for kind in REQUIREMENT_KINDS for n in graph.nodes_of(kind)]


@register
class NoVagueWords(BaseCheck):
    id = "ISO-001"
    title = "нет размытых слов"
    group = "iso"
    owner = "analyst"

    def run(self, graph: ArtifactGraph, ctx: CheckContext) -> list[Finding]:
        found = []
        for node in _requirements(graph):
            terms: dict[str, str] = {}
            for field, text in requirement_texts(node):
                for term in vague_terms(text):
                    terms.setdefault(term, field)
            if terms:
                listed = ", ".join(f"«{t}» ({f})" for t, f in terms.items())
                found.append(
                    self.finding(
                        "error",
                        [node.id],
                        f"{node.id}: размытые формулировки: {listed}",
                        hint="замените на измеримое: число, единицу, порог, конкретный список",
                    )
                )
        return found


def two_actions(statement: str) -> str | None:
    """Two modal verbs, or two infinitives joined by «и» / a comma: two actions in one FR (ISO-002;
    the Analyst asks again on it, T-313). A list of objects is fine. Returns what was found."""
    modals = sum(w.lemma in _MODAL for w in words(statement))
    actions = _joined_infinitives(statement)
    if actions:
        return f"действия «{actions[0]}» и «{actions[1]}»"
    return "две «должна»" if modals > 1 else None


@register
class OneStatement(BaseCheck):
    id = "ISO-002"
    title = "одно требование — одно утверждение"
    group = "iso"
    owner = "analyst"

    def run(self, graph: ArtifactGraph, ctx: CheckContext) -> list[Finding]:
        """Two modal verbs, or two infinitives joined by «и» / a comma: two actions in one.
        A list of objects («с длительностью и ценой») is fine (REVIEW.md of garage61, No. 5)."""
        found = []
        for node in graph.nodes_of("FR"):
            assert isinstance(node, FunctionalReq)
            what = two_actions(node.statement)
            if what is not None:
                found.append(
                    self.finding(
                        "warning",
                        [node.id],
                        f"{node.id}: в одном требовании {what}",
                        hint="разделите на два требования, у каждого — свои критерии приёмки",
                    )
                )
        return found


def _joined_infinitives(text: str) -> tuple[str, str] | None:
    """Two infinitives joined by «и», «или» or a comma: «создать запись и отправить SMS»."""
    tokens = words(text)
    for index, word in enumerate(tokens):
        if word.pos != "INFN":
            continue
        for other in tokens[index + 1 :]:
            if other.pos == "INFN":
                between = text[text.find(word.text) + len(word.text) : text.find(other.text)]
                joiners = {w.lemma for w in words(between)}
                if joiners & {"и", "или"} or "," in between:
                    return word.text, other.text
                break
    return None


@register
class Verifiable(BaseCheck):
    id = "ISO-003"
    title = "проверяемость: критерии приёмки у ФТ, измеримый порог у НФТ"
    group = "iso"
    owner = "analyst"

    def run(self, graph: ArtifactGraph, ctx: CheckContext) -> list[Finding]:
        found = []
        for node in graph.nodes_of("FR"):
            assert isinstance(node, FunctionalReq)
            if not node.acceptance:
                found.append(
                    self.finding(
                        "error",
                        [node.id],
                        f"{node.id}: нет критериев приёмки",
                        hint="добавьте acceptance: как проверить, что требование выполнено",
                    )
                )
        for node in graph.nodes_of("NFR"):
            assert isinstance(node, NonFunctionalReq)
            if not re.search(r"\d", node.metric.threshold):
                found.append(
                    self.finding(
                        "error",
                        [node.id],
                        f"{node.id}: порог метрики «{node.metric.threshold}» без числа",
                        hint="задайте порог числом с единицей, например «<= 2 с»",
                    )
                )
        return found


@register
class NoPlaceholders(BaseCheck):
    id = "ISO-004"
    title = "нет TBD / TODO / ???"
    group = "iso"
    owner = "analyst"

    def run(self, graph: ArtifactGraph, ctx: CheckContext) -> list[Finding]:
        found = []
        for node in _requirements(graph):
            for field, text in requirement_texts(node):
                match = _PLACEHOLDER.search(text)
                if match:
                    found.append(
                        self.finding(
                            "error",
                            [node.id],
                            f"{node.id}: заглушка «{match.group()}» в {field}",
                            hint="уточните у заказчика или пометьте требование как допущение",
                        )
                    )
                    break
        return found


@register
class EarsForm(BaseCheck):
    id = "ISO-005"
    title = "форма EARS"
    group = "iso"
    owner = "analyst"

    def run(self, graph: ArtifactGraph, ctx: CheckContext) -> list[Finding]:
        found = []
        for node in graph.nodes_of("FR"):
            assert isinstance(node, FunctionalReq)
            text = " ".join(node.statement.split())
            if not any(p.search(text) for p in _EARS):
                found.append(
                    self.finding(
                        "info",
                        [node.id],
                        f"{node.id}: формулировка не по шаблону EARS",
                        hint="«Система должна …», «Когда …, система должна …», "
                        "«Если …, система должна …»",
                    )
                )
        return found


_SIMILAR = 85  # rapidfuzz token_sort_ratio of the lemmas without numbers (T-805)


def _without_numbers(text: str, found: list[Quantity]) -> str:
    """Lemmas of the text with every number taken out: the twins «за 2 минуты» and «за 4 минуты»
    become the same «за минута»."""
    for quantity in reversed(found):
        text = text[: quantity.start] + text[quantity.end :]
    return " ".join(w.lemma for w in words(text))


def _actor_heads(graph: ArtifactGraph) -> set[str]:
    """Lemmas of the first word of every role: «студент», «преподаватель», «заведующий»."""
    heads = set()
    for node in graph.nodes_of("ACT"):
        first = next((w for w in words(str(getattr(node, "name", ""))) if len(w.text) > 2), None)
        if first is not None:
            heads.add(first.lemma)
    return heads


def _by_unit(found: list[Quantity]) -> dict[str, set[float]]:
    values: dict[str, set[float]] = {}
    for quantity in found:
        values.setdefault(quantity.unit, set()).add(quantity.value)
    return values


def _number(value: float) -> str:
    return f"{value:g}".replace(".", ",")


@register
class SameNumbers(BaseCheck):
    id = "ISO-006"
    title = "похожие требования не расходятся в числах"
    group = "iso"
    owner = "analyst"

    def run(self, graph: ArtifactGraph, ctx: CheckContext) -> list[Finding]:
        """Two requirements whose wording without numbers is the same, while a unit they share has
        a number in each that the other lacks: «не более 4 минут» and «не более 2 минут» (T-805).
        «с 5–7 минут до 1 минуты» and «до 1 минуты» do not conflict: one only adds a number.
        Rules for different roles are not twins: «не более 10 книг у студента» and «не более
        30 книг у преподавателя». A warning: reminders «за 24 часа» and «за 2 часа» can both be
        meant."""
        roles = _actor_heads(graph)
        items = []
        for node in _requirements(graph):
            statement = str(getattr(node, "statement", ""))
            found = quantities(statement)
            if found:
                items.append((node, _without_numbers(statement, found), _by_unit(found)))
        findings = []
        for index, (first, first_text, first_values) in enumerate(items):
            for second, second_text, second_values in items[index + 1 :]:
                units = [
                    unit
                    for unit in first_values.keys() & second_values.keys()
                    if first_values[unit] - second_values[unit]
                    and second_values[unit] - first_values[unit]
                ]
                if not units or fuzz.token_sort_ratio(first_text, second_text) < _SIMILAR:
                    continue
                if (set(first_text.split()) ^ set(second_text.split())) & roles:
                    continue  # the same rule for two different roles
                unit = sorted(units)[0]
                was = ", ".join(_number(v) for v in sorted(first_values[unit]))
                now = ", ".join(_number(v) for v in sorted(second_values[unit]))
                findings.append(
                    self.finding(
                        "warning",
                        [first.id, second.id],
                        f"{first.id} и {second.id} говорят почти одно и то же, но числа разные: "
                        f"{was} и {now} ({unit})",
                        hint="уточните у заказчика, какое число верное, и оставьте одно "
                        "требование; если оба нужны, назовите в тексте, чем они отличаются",
                    )
                )
        return findings
