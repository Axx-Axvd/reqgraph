"""The check of a narrow question (T-321): examples, «кроме», several questions, length."""

import pytest
from reqgraph.agents.question_check import MAX_CHARS, flaws


@pytest.mark.parametrize(
    "text",
    [
        "Что может пойти не так и как тогда поступать?",
        "Какие правила, расчёты и ограничения у вас действуют?",
        "Что каждый, кто работает с системой, в ней делает?",
        "Как пациент выбирает врача, если тот работает не каждый день?",  # «как тогда», no examples
        "Какие примеры отчётов вам нужны?",  # the word «примеры» is not «например»
    ],
)
def test_a_short_open_question_has_no_flaws(text: str) -> None:
    assert flaws(text) == []


@pytest.mark.parametrize(
    ("text", "part"),
    [
        ("Что делать в нештатных случаях, например, если врач заболел?", "примеры"),
        ("Какие данные храните — к примеру, анализы?", "примеры"),
        ("Какие роли нужны, такие как администратор?", "примеры"),
        ("Какие роли нужны, такие, как администратор?", "примеры"),
        ("Какие сервисы нужны, в том числе для оплаты?", "примеры"),
        ("Кто ещё, кроме врачей, работает в системе?", "кроме"),
        ("Кто работает с системой? Что каждому можно?", "несколько вопросов"),
        ("Как " + "очень " * 40 + "долго?", f"длиннее {MAX_CHARS}"),
    ],
)
def test_a_narrow_question_says_why(text: str, part: str) -> None:
    found = flaws(text)
    assert len(found) == 1 and part in found[0]


def test_several_flaws_are_all_named() -> None:
    text = "Кто, кроме врачей, работает в системе? Например, бухгалтер?"
    assert len(flaws(text)) == 3
