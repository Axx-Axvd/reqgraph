"""Is a question of the coverage interviewer (M2) narrow (T-321)? Checked by code, not a model.

M2 named examples («например, врач заболел…»), cut the area with «кроме…» or held several
questions, though its prompt forbids it, while the questionnaire B3 asks short open questions about
the whole area (the analysis is in docs/journal.md, 29.12). A question with such a flaw is asked
again once with the reasons; the second answer is kept as it is, so the interview never stalls.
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
