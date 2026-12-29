"""Is a question of the coverage interviewer (M2) narrow (T-321, T-322)? Checked by code.

Flaws: examples («например, врач заболел…»), «кроме…» that cuts the area, several questions in one,
more than MAX_CHARS. The interviewer asks a flawed question again once with the reasons; the second
answer is kept as it is (agents/nodes.py). T-321 rejected it after 12 questions; T-322 checks it
after 30 (docs/journal.md, 29.12). evals/reqgraph_evals/questions.py uses it on saved dialogs.
"""

import re

EXAMPLES = re.compile(r"(?<!\w)(например|к примеру|такие как|такие, как|в том числе)(?!\w)", re.I)
EXCEPT = re.compile(r"(?<!\w)кроме(?!\w)", re.I)
MAX_CHARS = 180  # B3's longest question is under 80; M2's narrow ones run to 200 and more


def flaws(text: str) -> list[str]:
    """Why a question is narrow, in Russian for the retry prompt; empty when it is fine."""
    found: list[str] = []
    if m := EXAMPLES.search(text):
        found.append(
            f"в вопросе есть примеры («{m.group(0)}…»): заказчик отвечает про них, а не про всё, "
            "что у него есть; убери примеры"
        )
    if EXCEPT.search(text):
        found.append("в вопросе есть «кроме…»: он отрезает уже названное; спроси обо всей области")
    if text.count("?") > 1:
        found.append("в тексте несколько вопросов: оставь один")
    if len(text) > MAX_CHARS:
        found.append(f"вопрос длиннее {MAX_CHARS} знаков: сократи до одного короткого предложения")
    return found
