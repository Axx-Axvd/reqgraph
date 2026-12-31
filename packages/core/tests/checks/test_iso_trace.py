"""Details of ISO-* and TRC-*: forms of words, no false alarms, EARS, TRC-005 (T-107),
numbers of similar requirements (ISO-006, T-805)."""

import pytest
from reqgraph.checks.base import CheckContext, CheckSkipped
from reqgraph.checks.iso import EarsForm, SameNumbers, _joined_infinitives
from reqgraph.checks.text import quantities, vague_terms
from reqgraph.checks.trace import EntitiesInErd
from reqgraph.dsl.readers import model_readers
from reqgraph.graph import GraphPatch
from reqgraph.graph.store import FileStore

from .conftest import GARAGE61


@pytest.mark.parametrize(
    ("text", "terms"),
    [
        ("Поиск должен работать быстро и удобно.", ["быстро", "удобно"]),
        ("Нужен быстрого и удобного поиска", ["быстрого", "удобного"]),  # any form
        ("Отчёты: продажи, остатки и т. д.", ["и т. д."]),
        (
            "Желательно, чтобы менеджер мог менять туры при необходимости.",
            ["при необходимости", "Желательно"],
        ),
        ("The UI shall be user-friendly and fast.", ["user-friendly", "fast"]),
    ],
)
def test_vague_terms_are_found(text: str, terms: list[str]) -> None:
    assert set(terms) <= set(vague_terms(text))


@pytest.mark.parametrize(
    "text",
    [
        "Все заказы корпоративных клиентов учитываются в системе.",
        "Время простоя сервиса не более 1 часа в месяц.",
        "Показ слотов занимает не более 2 секунд для 95% запросов.",
    ],
)
def test_no_false_alarms(text: str) -> None:
    assert vague_terms(text) == []


def test_two_actions_versus_a_list_of_objects() -> None:
    assert _joined_infinitives("Система должна создать запись и отправить SMS.") == (
        "создать",
        "отправить",
    )
    assert _joined_infinitives("Система должна показать слоты с длительностью и ценой.") is None
    assert _joined_infinitives("Система должна позволять клиенту отменить запись.") is None


@pytest.mark.parametrize(
    ("statement", "ears"),
    [
        ("Система должна показывать список услуг.", True),
        ("Когда клиент выбрал услугу, система должна показать слоты.", True),
        ("Если слот занят, система должна сообщить об этом.", True),
        ("За 24 часа до визита система должна отправить SMS.", True),
        ("В первый день месяца система должна сформировать счёт.", True),
        ("Нужно показывать список услуг.", False),
    ],
)
def test_ears_patterns(statement: str, ears: bool) -> None:
    project = FileStore(GARAGE61).load()
    patch = GraphPatch.model_validate(
        {"ops": [{"op": "update", "id": "FR-001", "fields": {"statement": statement}}]}
    )
    graph = project.graph.apply(patch, actor="user").graph
    found = EarsForm().run(graph, CheckContext(project.with_graph(graph)))
    assert ("FR-001" in {f.node_ids[0] for f in found}) is not ears


def test_trc005_is_skipped_without_russian_entity_names() -> None:
    project = FileStore(GARAGE61).load()
    ops = [
        {"op": "update", "id": n.id, "fields": {"name": f"table_{n.id[-2:]}"}}
        for n in project.graph.nodes_of("ENT")
    ]
    graph = project.graph.apply(GraphPatch.model_validate({"ops": ops}), actor="user").graph
    with pytest.raises(CheckSkipped, match="русских названий"):
        EntitiesInErd().run(graph, CheckContext(project.with_graph(graph)))


def test_trc005_on_the_reference_project() -> None:
    """garage61 names its entities in Russian (`Note: 'ENT-05 · Запись'`), every FR names them."""
    project = FileStore(GARAGE61, readers=model_readers()).load()
    assert project.graph.get("ENT-08").name == "Смена мастера"  # type: ignore[union-attr]
    assert EntitiesInErd().run(project.graph, CheckContext(project)) == []


@pytest.mark.parametrize(
    ("entity", "name", "found"),
    [
        ("ENT-05", "Запись", []),  # FR-003: «создать запись»
        ("ENT-02", "Автомобиль", [["FR-001", "ENT-02"]]),  # FR-001 speaks about services
        ("ENT-08", "Смена мастера", []),  # FR-002: «смен мастеров» — every word, any form
        ("ENT-08", "Смена бригадира", [["FR-002", "ENT-08"]]),  # one word of two is not enough
    ],
)
def test_trc005_with_russian_entity_names(entity: str, name: str, found: list[list[str]]) -> None:
    project = FileStore(GARAGE61).load()
    ops = [{"op": "update", "id": entity, "fields": {"name": name}}]
    graph = project.graph.apply(GraphPatch.model_validate({"ops": ops}), actor="user").graph
    result = EntitiesInErd().run(graph, CheckContext(project.with_graph(graph)))
    assert [f.node_ids for f in result] == found


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("не более чем за 3 минуты в 90% попыток", [(3, "минута"), (90, "%")]),
        ("за 4 минут и 2 мин", [(4, "минута"), (2, "минута")]),
        ("не более 2 с при 20 одновременных пользователях", [(2, "секунда"), (20, "пользователь")]),
        ("за 15 рабочих дней", [(15, "день")]),
        ("доступна 99,5% времени с 7:00 до 22:00", [(99.5, "%")]),
        ("по 152-ФЗ с 2026 г. для FR-001", []),
        ("в 2030 году; длительность 30, 60 или 90 минут", [(90, "минута")]),
        ("по 152 ФЗ, отчёт за 99 г.", []),
        ("10 000 рублей, а не 20 000 руб.", [(10000, "рубль"), (20000, "рубль")]),
        ("за 3–5 минут или 3-5 минут", [(3, "минута"), (5, "минута")] * 2),
    ],
)
def test_quantities(text: str, found: list[tuple[float, str]]) -> None:
    assert [(q.value, q.unit) for q in quantities(text)] == found


_ROLES = (
    "{} клиент должен завершать онлайн-запись на сайте с телефона не более чем за {} минут "
    "в 90% попыток."
)
_TWIN = "Новый клиент должен завершать онлайн-запись не более чем за {} минуты в 90% попыток."


@pytest.mark.parametrize(
    ("first", "second", "found"),
    [
        (_TWIN.format(3), _TWIN.format(5), [["NFR-004", "NFR-005"]]),  # the twin of T-804
        (  # the same rule said in other words, still with another number
            _TWIN.format(3),
            "Онлайн-запись новым клиентом должна завершаться не более чем за 2 минуты "
            "в 90% попыток.",
            [["NFR-004", "NFR-005"]],
        ),
        (_TWIN.format(3), _TWIN.format(3), []),  # a duplicate, not a contradiction
        (  # one adds a number, none differs: «с 5–7 минут до 1 минуты» and «до 1 минуты»
            "Время записи должно сократиться с 7 минут до 1 минуты.",
            "Время записи должно сократиться до 1 минуты.",
            [],
        ),
        (  # the same rule for two roles: only the role filter tells them apart (similarity ≥ 85)
            _ROLES.format("Частный", 3),
            _ROLES.format("Корпоративный", 10),
            [],
        ),
        (  # other words around the numbers: another requirement
            _TWIN.format(3),
            "Одноразовый код подтверждения телефона должен действовать не более 5 минут.",
            [],
        ),
    ],
)
def test_iso006_similar_requirements_with_other_numbers(
    first: str, second: str, found: list[list[str]]
) -> None:
    project = FileStore(GARAGE61).load()
    ops = [
        {"op": "update", "id": "NFR-004", "fields": {"statement": first}},
        {"op": "update", "id": "NFR-005", "fields": {"statement": second}},
    ]
    graph = project.graph.apply(GraphPatch.model_validate({"ops": ops}), actor="user").graph
    result = SameNumbers().run(graph, CheckContext(project.with_graph(graph)))
    assert [f.node_ids for f in result] == found
    if found:
        assert "числа разные" in result[0].message
        assert result[0].severity == "warning"


def test_iso006_role_pair_is_similar_enough_to_need_the_role_filter() -> None:
    """Without the filter the pair above would be a finding: similarity alone does not stop it."""
    from rapidfuzz import fuzz
    from reqgraph.checks.iso import _without_numbers

    a, b = _ROLES.format("Частный", 3), _ROLES.format("Корпоративный", 10)
    ratio = fuzz.token_sort_ratio(
        _without_numbers(a, quantities(a)), _without_numbers(b, quantities(b))
    )
    assert ratio >= 85
