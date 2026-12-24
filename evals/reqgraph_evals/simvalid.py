"""T-609: is the simulator like a person? People's interviews against the simulator's.

The protocol is evals/validity/simulator-protocol.md (written before the sessions). For each
session with a person the simulator answers the same scenario with the same number of questions,
once per character; this module compares them:

- recall and recall with partials — from the results CSV of `reqgraph-evals metrics`;
- the answers themselves — deterministic features of the text, the same for a person and the
  simulator: length, a number, a condition, «I do not understand», numbers the card does not have;
- which character is closest to people, by the decision rule of the protocol.

`replay` gives the simulator the very questions a person got (a paired comparison of the answers,
without the interviewer's own variation). `sheet` builds a blind sheet for the manual mark «a fact
not from the card»: a person marks it, the code only counts.
"""

import csv
import json
import random
import re
import statistics
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pydantic_ai.models import Model
from reqgraph.sim.scenario import Scenario
from reqgraph.sim.stakeholder import Character, Stakeholder

from reqgraph_evals.scenario import load_scenario

CHARACTERS: tuple[Character, ...] = ("cooperative", "vague", "contradictory")
THRESHOLD_PP = 20.0  # the decision rule (backlog T-609): median |Δ recall| of the closest character
SEED = 42
REPEATS = 10_000

# The lists below are fixed before the sessions (protocol, «Признаки ответа»); a change after the
# first session goes to the journal with its reason.
_DIGITS = re.compile(r"\d+(?:[ \u00a0]\d{3})*(?:[.,]\d+)?")
NUMBER_WORDS = frozenset(
    {
        "ноль",
        "один",
        "одна",
        "одно",
        "одного",
        "одной",
        "одну",
        "два",
        "две",
        "двух",
        "трёх",
        "трех",
        "три",
        "четыре",
        "четырёх",
        "четырех",
        "пять",
        "пяти",
        "шесть",
        "шести",
        "семь",
        "семи",
        "восемь",
        "восьми",
        "девять",
        "девяти",
        "десять",
        "десяти",
        "одиннадцать",
        "двенадцать",
        "пятнадцать",
        "двадцать",
        "двадцати",
        "тридцать",
        "тридцати",
        "сорок",
        "сорока",
        "пятьдесят",
        "шестьдесят",
        "сто",
        "ста",
        "двести",
        "триста",
        "пятьсот",
        "тысяча",
        "тысячи",
        "тысяч",
        "тысячу",
        "миллион",
        "миллиона",
        "миллионов",
        "полчаса",
        "полтора",
        "полторы",
        "половина",
        "половину",
        "половины",
        "четверть",
    }
)
CONDITIONS = (
    "если",
    "когда",
    "в случае",
    "кроме",
    "за исключением",
    "при условии",
    "иначе",
    "только после",
    "только если",
    "не позже",
    "не позднее",
    "не раньше",
    "не более",
    "не менее",
    "не больше",
    "не меньше",
    "не чаще",
    "не реже",
)
_CONDITION = re.compile(r"(?<!\w)(" + "|".join(re.escape(c) for c in CONDITIONS) + r")(?!\w)")
_NOT_UNDERSTOOD = re.compile(
    r"не понима|не понял|не поняла|непонятно|не знаю, что так|что такое|что значит|"
    r"что это значит|объясните|поясните"
)
_WORD = re.compile(r"\w+")


def numbers(text: str) -> set[str]:
    """Numbers written in digits, normalised: «1 000» = «1000», «2,5» = «2.5»."""
    return {
        m.replace(" ", "").replace("\u00a0", "").replace(",", ".") for m in _DIGITS.findall(text)
    }


@dataclass(frozen=True)
class Features:
    words: int
    number: bool  # a number in digits or in words
    condition: bool  # «если», «кроме», «не позже»… (CONDITIONS)
    not_understood: bool  # the client says the question is not clear
    outside: tuple[str, ...] = ()  # numbers in digits the card does not have


def card_numbers(scenario: Scenario) -> set[str]:
    """Every number a person could take from the card: the brief, the persona's facts and every
    hidden requirement (the ones in the brief included)."""
    texts = [scenario.brief, *scenario.persona.facts]
    texts += [r.statement for r in scenario.hidden.requirements]
    return set().union(*(numbers(t) for t in texts))


_SPELLED = frozenset(w.replace("ё", "е") for w in NUMBER_WORDS)


def features(text: str, known: AbstractSet[str] = frozenset()) -> Features:
    low = text.lower().replace("ё", "е")
    words = _WORD.findall(low)
    said = numbers(text)
    spelled = any(w in _SPELLED for w in words)
    return Features(
        words=len(words),
        number=bool(said) or spelled,
        condition=bool(_CONDITION.search(low)),
        not_understood=bool(_NOT_UNDERSTOOD.search(low)),
        outside=tuple(sorted(said - known)),
    )


@dataclass(frozen=True)
class Turn:
    number: int
    question: str
    answer: str


def read_turns(path: Path) -> list[Turn]:
    """The turns of one interview: the person's log (`.human/human.jsonl`, T-306), a replay log
    (`*.jsonl` of `replay`) or a dialog for the manual check (`dialogs/**/*.md`)."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        out = []
        for line in text.splitlines():
            if line.strip():
                t = json.loads(line)
                out.append(Turn(int(t["number"]), t["question"], t["answer"]))
        return out
    return _dialog_turns(text)


def _dialog_turns(text: str) -> list[Turn]:
    turns: list[Turn] = []
    number, question, state = 0, "", ""
    answer: list[str] = []
    head = re.compile(r"^## Вопрос (\d+)")

    def close() -> None:
        if number:
            turns.append(Turn(number, question, " ".join(answer).strip()))

    previous_blank = False
    for line in text.splitlines():
        if m := head.match(line):
            close()
            number, question, answer, state = int(m.group(1)), "", [], ""
        elif line.startswith("## "):  # «Не рассказано» and the like: the turns are over
            close()
            number, state = 0, ""
        elif line.startswith("**Интервьюер:** "):
            question, state = line.removeprefix("**Интервьюер:** ").strip(), "q"
        elif line.startswith("**Заказчик:** "):
            answer, state = [line.removeprefix("**Заказчик:** ").strip()], "a"
        elif state == "a" and line.startswith("- ") and previous_blank:
            state = ""  # what the answer told, written by the code
        elif state == "a" and line.strip():
            answer.append(line.strip())
        previous_blank = not line.strip()
    close()
    return turns


@dataclass
class Profile:
    """The answers of one interview, summed up."""

    answers: int = 0
    number: float = 0.0  # share of answers with a number
    condition: float = 0.0
    not_understood: float = 0.0
    outside: float = 0.0  # share of answers with a number the card does not have
    words: float = 0.0  # median length in words


def profile(turns: Sequence[Turn], known: AbstractSet[str]) -> Profile:
    if not turns:
        return Profile()
    f = [features(t.answer, known) for t in turns]
    n = len(f)
    return Profile(
        answers=n,
        number=round(sum(x.number for x in f) / n, 4),
        condition=round(sum(x.condition for x in f) / n, 4),
        not_understood=round(sum(x.not_understood for x in f) / n, 4),
        outside=round(sum(bool(x.outside) for x in f) / n, 4),
        words=float(statistics.median(x.words for x in f)),
    )


@dataclass
class Source:
    """One interview of a session: the person's or the simulator's with one character."""

    who: str  # human | cooperative | vague | contradictory
    recall: float | None = None
    recall_partial: float | None = None
    turns: int = 0
    answers: Profile = field(default_factory=Profile)
    error: str = ""


@dataclass
class SessionRow:
    """A row of evals/validity/simulator/sessions.csv (template: sessions-template.csv)."""

    session: str
    participant: str
    it_self: str
    scenario: str
    date: str
    include: bool
    human_results: str
    human_run: str
    human_turns: str
    sim_results: str
    sim_dialogs: str
    note: str = ""


SESSION_FIELDS = [
    "session",
    "participant",
    "it_self",
    "scenario",
    "date",
    "include",
    "human_results",
    "human_run",
    "human_turns",
    "sim_results",
    "sim_dialogs",
    "note",
]


def read_sessions(path: Path) -> list[SessionRow]:
    with path.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    out = []
    for r in rows:
        if r["scenario"].strip().startswith("test"):
            raise ValueError(f"{r['session']}: test-сценарии — только в финальной матрице (S6)")
        values = {k: (r.get(k) or "").strip() for k in SESSION_FIELDS}
        include = values.pop("include") not in ("0", "нет", "no", "false")
        out.append(SessionRow(**values, include=include))
    return out


def _results(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _float(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


def _resolve(base: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else base / path


def _sim_dialog(folder: Path, scenario: str, character: str) -> Path | None:
    found = sorted(folder.glob(f"{scenario}-{character}*.jsonl")) or sorted(
        folder.glob(f"{scenario}-{character}*.md")
    )
    return found[0] if found else None


def session_sources(row: SessionRow, base: Path) -> list[Source]:
    """The person and the three characters of one session, each with its recall and answers."""
    scenario = load_scenario(row.scenario)  # refuses a sealed test scenario
    known = card_numbers(scenario)
    sources = []
    human = Source("human")
    for r in _results(_resolve(base, row.human_results)):
        if r["run"] == row.human_run:
            human.recall, human.recall_partial = _float(r["recall"]), _float(r["recall_partial"])
            human.turns = int(r.get("turns") or 0)
            human.error = r.get("error", "")
    turns = read_turns(_resolve(base, row.human_turns))
    human.answers = profile(turns, known)
    human.turns = human.turns or len(turns)
    sources.append(human)
    sim_rows = _results(_resolve(base, row.sim_results))
    dialogs = _resolve(base, row.sim_dialogs)
    for character in CHARACTERS:
        src = Source(character)
        mine = [
            r for r in sim_rows if r["scenario"] == row.scenario and r["character"] == character
        ]
        if not mine:
            src.error = "нет прогона симулятора"
        else:
            r = mine[0]
            src.recall, src.recall_partial = _float(r["recall"]), _float(r["recall_partial"])
            src.turns, src.error = int(r.get("turns") or 0), r.get("error", "")
        if (dialog := _sim_dialog(dialogs, row.scenario, character)) is not None:
            src.answers = profile(read_turns(dialog), known)
        sources.append(src)
    return sources


def _median(values: Sequence[float]) -> float | None:
    return float(statistics.median(values)) if values else None


def _boot_median(values: Sequence[float], repeats: int, seed: int) -> tuple[float, float] | None:
    """95% bootstrap interval of the median, resampling sessions."""
    if len(values) < 2:
        return None
    rnd = random.Random(seed)
    boot = sorted(statistics.median(rnd.choices(values, k=len(values))) for _ in range(repeats))
    return (
        round(boot[int(0.025 * repeats)], 2),
        round(boot[min(repeats - 1, int(0.975 * repeats))], 2),
    )


METRICS = ("number", "condition", "not_understood", "outside", "words")


def compare(
    sessions: Mapping[str, Sequence[Source]], *, repeats: int = REPEATS, seed: int = SEED
) -> dict[str, Any]:
    """Per character: Δ = simulator − person for every session (recall in percentage points), the
    median |Δ recall| with its 95% bootstrap interval, the median Δ of every answer feature; the
    closest character and the verdict of the decision rule."""
    per: dict[str, dict[str, Any]] = {}
    for character in CHARACTERS:
        d_recall, d_partial = [], []
        d_answers: dict[str, list[float]] = {m: [] for m in METRICS}
        for sources in sessions.values():
            human = next(s for s in sources if s.who == "human")
            sim = next((s for s in sources if s.who == character), None)
            if sim is None or sim.error or human.error:
                continue
            if sim.recall is not None and human.recall is not None:
                d_recall.append(round(100 * (sim.recall - human.recall), 2))
            if sim.recall_partial is not None and human.recall_partial is not None:
                d_partial.append(round(100 * (sim.recall_partial - human.recall_partial), 2))
            if sim.answers.answers and human.answers.answers:
                for m in METRICS:
                    d_answers[m].append(getattr(sim.answers, m) - getattr(human.answers, m))
        absolute = [abs(x) for x in d_recall]
        per[character] = {
            "sessions": len(d_recall),
            "delta_recall": d_recall,
            "median_abs_recall": _median(absolute),
            "ci_abs_recall": _boot_median(absolute, repeats, seed),
            "median_recall": _median(d_recall),
            "median_abs_partial": _median([abs(x) for x in d_partial]),
            "median_answers": {
                m: None if (v := _median(d_answers[m])) is None else round(v, 4) for m in METRICS
            },
        }
    ranked = sorted(
        (c for c in CHARACTERS if per[c]["median_abs_recall"] is not None),
        key=lambda c: (
            per[c]["median_abs_recall"],
            per[c]["median_abs_partial"] if per[c]["median_abs_partial"] is not None else 1e9,
            CHARACTERS.index(c),
        ),
    )
    closest = ranked[0] if ranked else None
    gap = per[closest]["median_abs_recall"] if closest else None
    verdict = (
        "нет данных"
        if gap is None
        else ("основной в S6" if gap <= THRESHOLD_PP else "вывод S6 — «на симуляторе»")
    )
    return {"characters": per, "closest": closest, "gap_pp": gap, "verdict": verdict}


TITLES = {
    "human": "Человек",
    "cooperative": "Сотрудничающий",
    "vague": "Расплывчатый",
    "contradictory": "Противоречивый",
}


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{100 * value:.0f}%"


def markdown(
    rows: Sequence[SessionRow],
    sessions: Mapping[str, Sequence[Source]],
    result: Mapping[str, Any],
    *,
    title: str = "Похож ли симулятор на человека (T-609)",
) -> str:
    lines = [
        f"# {title}",
        "",
        "Протокол и правило решения — `evals/validity/simulator-protocol.md`. Δ — симулятор минус "
        "человек; recall — полностью, вне брифа, со слов заказчика; признаки ответа — "
        "детерминированные (`reqgraph_evals/simvalid.py`), одни и те же для человека и симулятора.",
        "",
        "## Сессии",
        "",
        "| Сессия | Участник | ИТ | Сценарий | Вопросов | Кто | recall | с частичными | "
        "с числом | с условием | «не понял» | числа не из карточки | слов (медиана) |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    by_id = {r.session: r for r in rows}
    for sid, sources in sessions.items():
        r = by_id[sid]
        for s in sources:
            a = s.answers
            lines.append(
                f"| {sid} | {r.participant} | {r.it_self or '—'} | {r.scenario} | {s.turns} | "
                f"{TITLES[s.who]}{' ⚠ ' + s.error if s.error else ''} | {_pct(s.recall)} | "
                f"{_pct(s.recall_partial)} | {_pct(a.number)} | {_pct(a.condition)} | "
                f"{_pct(a.not_understood)} | {_pct(a.outside)} | {a.words:g} |"
            )
    lines += [
        "",
        "## Характеры против людей",
        "",
        "| Характер | Сессий | Медиана Δ recall, п. п. | Медиана модуля Δ recall (95% интервал) | "
        "Медиана модуля Δ с частичными | Δ с числом | Δ с условием | Δ «не понял» | "
        "Δ числа не из карточки | Δ слов |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]

    def pp(value: float | None) -> str:
        return "—" if value is None else f"{value:+.0f}" if value else "0"

    for c, v in result["characters"].items():
        ci = v["ci_abs_recall"]
        interval = f" ({ci[0]:.0f}–{ci[1]:.0f})" if ci else ""
        ans = v["median_answers"]
        shares = [
            "—" if ans[m] is None else f"{100 * ans[m]:+.0f} п. п."
            for m in ("number", "condition", "not_understood", "outside")
        ]
        words = "—" if ans["words"] is None else f"{ans['words']:+g}"
        abs_recall = "—" if v["median_abs_recall"] is None else f"{v['median_abs_recall']:.0f}"
        abs_partial = "—" if v["median_abs_partial"] is None else f"{v['median_abs_partial']:.0f}"
        lines.append(
            f"| {TITLES[c]} | {v['sessions']} | {pp(v['median_recall'])} | "
            f"{abs_recall}{interval} | {abs_partial} | {' | '.join(shares)} | {words} |"
        )
    closest = result["closest"]
    lines += [
        "",
        "## Правило решения",
        "",
        f"Самый близкий характер — {TITLES[closest].lower() if closest else '—'}: медиана "
        f"модуля Δ recall {'—' if result['gap_pp'] is None else result['gap_pp']} п. п. "
        f"при пороге {THRESHOLD_PP:.0f}. Итог: **{result['verdict']}**.",
        "",
    ]
    return "\n".join(lines)


def run(sessions_csv: Path, *, base: Path | None = None) -> tuple[str, dict[str, Any]]:
    """The report and the comparison for the sessions marked to include."""
    rows = [r for r in read_sessions(sessions_csv) if r.include]
    base = base or sessions_csv.parent
    sessions = {r.session: session_sources(r, base) for r in rows}
    result = compare(sessions)
    return markdown(rows, sessions, result), result


async def replay(
    turns: Sequence[Turn],
    scenario_id: str,
    out: Path,
    *,
    characters: Iterable[Character] = CHARACTERS,
    profile: str = "free",
    it_level: int | None = 3,
    seed: int = SEED,
    model: Model | None = None,
) -> dict[str, Path]:
    """The simulator answers the very questions a person got, in the same order, once per
    character; one `<scenario>-<character>-replay.jsonl` per character in `out`."""
    scenario = load_scenario(scenario_id)
    out.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    for character in characters:
        sim = Stakeholder(
            scenario, character, seed=seed, profile=profile, model=model, it_level=it_level
        )
        history: list[tuple[str, str]] = []
        path = out / f"{scenario_id}-{character}-replay.jsonl"
        with path.open("w", encoding="utf-8") as fh:
            for t in turns:
                reply = await sim.answer(t.question, history)
                history.append((t.question, reply.text))
                record = {
                    "number": t.number,
                    "question": t.question,
                    "answer": reply.text,
                    "told": [asdict(x) for x in reply.told],
                }
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        paths[character] = path
    return paths


def paired(
    human: Sequence[Turn], sims: Mapping[str, Sequence[Turn]], known: AbstractSet[str]
) -> dict[str, dict[str, float]]:
    """Replay: per character, the share of questions where the simulator's answer and the person's
    differ in a feature (number, condition, «not understood»), and the median Δ of length."""
    out: dict[str, dict[str, float]] = {}
    h = {t.number: features(t.answer, known) for t in human}
    for character, turns in sims.items():
        pairs = [(h[t.number], features(t.answer, known)) for t in turns if t.number in h]
        if not pairs:
            continue
        n = len(pairs)
        out[character] = {
            "questions": n,
            "number": round(sum(a.number != b.number for a, b in pairs) / n, 4),
            "condition": round(sum(a.condition != b.condition for a, b in pairs) / n, 4),
            "not_understood": round(
                sum(a.not_understood != b.not_understood for a, b in pairs) / n, 4
            ),
            "words": float(statistics.median(b.words - a.words for a, b in pairs)),
        }
    return out


@dataclass(frozen=True)
class SheetItem:
    code: str
    session: str
    who: str
    scenario: str
    number: int
    question: str
    answer: str


def sheet(
    rows: Sequence[SessionRow],
    base: Path,
    out: Path,
    key: Path,
    *,
    seed: int = SEED,
) -> list[SheetItem]:
    """A blind sheet for the manual mark «a fact not from the card»: every answer of the person and
    of the three characters, shuffled, under codes A0001…; who answered — only in `key`."""
    items: list[tuple[str, str, str, Turn]] = []
    for r in rows:
        if not r.include:
            continue
        items += [
            (r.session, "human", r.scenario, t) for t in read_turns(_resolve(base, r.human_turns))
        ]
        dialogs = _resolve(base, r.sim_dialogs)
        for character in CHARACTERS:
            if (dialog := _sim_dialog(dialogs, r.scenario, character)) is not None:
                items += [(r.session, character, r.scenario, t) for t in read_turns(dialog)]
    random.Random(seed).shuffle(items)
    coded = [
        SheetItem(f"A{i:04d}", s, who, sc, t.number, t.question, t.answer)
        for i, (s, who, sc, t) in enumerate(items, 1)
    ]
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["code", "scenario", "question", "answer", "extra", "comment"])
        writer.writerows([[i.code, i.scenario, i.question, i.answer, "", ""] for i in coded])
    key.parent.mkdir(parents=True, exist_ok=True)
    with key.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["code", "session", "who", "number"])
        writer.writerows([[i.code, i.session, i.who, i.number] for i in coded])
    return coded


YES = {"да", "1", "yes", "y", "+"}
NO = {"нет", "0", "no", "n", "-"}


def extra_facts(marks: Path, key: Path) -> dict[str, dict[str, float]]:
    """The manual marks of the sheet, opened with the key: per source the share of answers with a
    fact not from the card; an unmarked answer is not counted."""
    with key.open(encoding="utf-8") as fh:
        who = {r["code"]: r["who"] for r in csv.DictReader(fh)}
    counts: dict[str, list[int]] = {}
    with marks.open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            value = (r.get("extra") or "").strip().lower()
            if value in YES | NO and r["code"] in who:
                counts.setdefault(who[r["code"]], []).append(value in YES)
    return {
        w: {"marked": len(v), "extra": round(sum(v) / len(v), 4)} for w, v in counts.items() if v
    }
