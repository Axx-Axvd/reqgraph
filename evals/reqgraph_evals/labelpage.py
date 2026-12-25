"""Labelling pages: the manual marks of T-608, T-609 and T-308 in a browser instead of a terminal.

A page shows one item at a time and saves answers by itself: in the browser, and, on a claude.ai
page that declares a database, in the viewer's own document there, so Claude collects the file
and the author never runs a command. The file is the CSV the counting commands already read
(`judge-check agree|outside`, `simvalid extra`, `groups apply`). The page carries only what the
blind package carries: no judge verdict, no method, no key, no existing label.

The protocols are unchanged: a page is another way to type the same answers.
"""

import csv
import html
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from reqgraph_evals.groups import ANSWERS, CHEAT_SHEET, set_group
from reqgraph_evals.scenario import SCENARIOS, load_scenario

_HERE = Path(__file__).parent
TEMPLATE = _HERE / "label_page.html"
STORE = _HERE / "page_store.js"
LEVELS = [["full", "Полностью", "f"], ["partial", "Частично", "p"], ["none", "Нет", "n"]]
# db rules for a published page: each person writes and reads only their own document, the owner
# (who collects the files) reads all of them
DB_RULES = [
    {"path": "answers", "read": "admin", "write": "owner"},
    {"path": "answers/{self}", "read": "interact", "write": "interact"},
]
CAPABILITIES = {"db": {"rules": DB_RULES}, "user": {}, "downloads": True}


def store_js() -> str:
    return STORE.read_text(encoding="utf-8")


def render(spec: Mapping[str, Any]) -> str:
    """The page for `spec`: title, intro, key, file, columns, answer, items (label_page.html)."""
    data = json.dumps(spec, ensure_ascii=False).replace("<", "\\u003c")
    return (
        TEMPLATE.read_text(encoding="utf-8")
        .replace("/*TITLE*/", html.escape(str(spec["title"])))
        .replace("/*STORE*/", store_js())
        .replace("/*SPEC*/null", data)
    )


def _keys(answers: str) -> str:
    return f"Клавиши: {answers}, стрелки — назад и дальше, Esc — выйти из поля комментария."


def _p(*lines: str) -> str:
    return "".join(f"<p>{line}</p>" for line in lines)


SAVE_NOTE = (
    "Ответы сохраняются сами: можно закрыть страницу и продолжить позже. На странице в Claude "
    "достаточно написать в чат «разметил»: файл соберёт Claude. Если страница открыта из файла, "
    "в конце нажмите «Скачать файл» и пришлите его в чат. Свои ответы видите только вы."
)


def _md_line(line: str) -> str:
    text = html.escape(line.removeprefix("- "))
    while "**" in text:
        text = text.replace("**", "<b>", 1).replace("**", "</b>", 1)
    return text


def package_rules(package: Path) -> str:
    """The labelling rules of package.md word for word (the question and the levels), as HTML."""
    text = (package / "package.md").read_text(encoding="utf-8").split("\n## ", 1)[0]
    lines = [ln.strip() for ln in text.splitlines()[1:] if ln.strip()]
    lines = [ln for ln in lines if not ln.startswith("Правила —")]
    points = "".join(f"<li>{_md_line(ln)}</li>" for ln in lines if ln.startswith("- "))
    head = "".join(f"<p>{_md_line(ln)}</p>" for ln in lines if not ln.startswith("- "))
    return head + f"<ul>{points}</ul>" + "Правила — <code>evals/validity/judge-protocol.md</code>."


def judge_page(package: Path, *, title: str | None = None) -> str:
    """T-608: the package of judge-check (package.json) as a page; the file is labels-<name>.csv
    in the columns of labels-template.csv."""
    items = json.loads((package / "package.json").read_text(encoding="utf-8"))
    full = bool(items) and "requirements" in items[0]
    rule = package_rules(package)
    keys = _keys("<b>f</b>, <b>p</b>, <b>n</b> — ответ")
    if full:
        intro = rule + _p(
            "Это полный список требований прогона. Отметьте галочкой все совпадающие требования "
            "(при «нет» — ни одного), затем ответ. Поиск над списком помогает найти слово или "
            "число.",
            keys,
            SAVE_NOTE,
        )
        spec_items = [
            {
                "code": i["code"],
                "blocks": [["Эталон", i["reference"]]],
                "list": i["requirements"],
                "listTitle": f"Требования прогона ({len(i['requirements'])})",
            }
            for i in items
        ]
    else:
        intro = rule + _p("Под эталоном — три ближайших требования из прогона.", keys, SAVE_NOTE)
        spec_items = [
            {
                "code": i["code"],
                "blocks": [["Эталон", i["reference"]]],
                "list": i["candidates"],
                "listTitle": "Ближайшие требования",
            }
            for i in items
        ]
    return render(
        {
            "title": title
            or ("Совпадение во всём списке (T-608)" if full else "Совпадение с эталоном (T-608)"),
            "intro": intro,
            "key": f"t608:{package.name}:{len(items)}:{items[0]['code'] if items else ''}",
            "file": "labels",
            "columns": ["code", "level", *(["matches"] if full else []), "comment"],
            "answer": {
                "field": "level",
                "options": LEVELS,
                "needsMatches": ["full", "partial"],
                "matchDefault": "full",
            },
            "matches": full,
            "items": spec_items,
        }
    )


def _card_blocks(scenario_id: str) -> list[list[str]]:
    from reqgraph_evals import human

    card = human.card(scenario_id)
    persona = card["persona"]
    blocks = [
        ["Кто", f"{persona['name']}, {persona['role']}"],
        ["Бриф", card["brief"]],
        ["Факты персоны", "\n".join(f"— {f}" for f in persona["facts"])],
    ]
    for area in card["areas"]:
        blocks.append(
            [area["title"], "\n".join(f"— {r['statement']}" for r in area["requirements"])]
        )
    return blocks


def extra_page(sheet: Path) -> str:
    """T-609: the blind sheet of `simvalid sheet` (extra-sheet.csv) as a page; the card of each
    scenario is one click away. The file is extra-<name>.csv: code, extra (да / нет), comment."""
    with sheet.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    scenarios = sorted({r["scenario"] for r in rows})
    return render(
        {
            "title": "Лишние факты в ответах (T-609)",
            "intro": _p(
                "Есть ли в ответе факт, правило или число, которого нет в карточке заказчика "
                "(бриф, факты персоны, требования)? <b>Да</b> — есть хотя бы один, <b>нет</b> — "
                "всё из карточки или ничего нового. Кто ответил, не показано. Правила — "
                "<code>evals/validity/simulator-protocol.md</code>.",
                _keys("<b>y</b> — да, <b>n</b> — нет"),
                SAVE_NOTE,
            ),
            "key": f"t609:{sheet.name}:{len(rows)}",
            "file": "extra",
            "columns": ["code", "extra", "comment"],
            "answer": {"field": "extra", "options": [["да", "Да, есть", "y"], ["нет", "Нет", "n"]]},
            "matches": False,
            "cards": {s: _card_blocks(s) for s in scenarios},
            "items": [
                {
                    "code": r["code"],
                    "card": r["scenario"],
                    "blocks": [["Вопрос аналитика", r["question"]], ["Ответ", r["answer"]]],
                }
                for r in rows
            ],
        }
    )


def groups_page(scenario_ids: Sequence[str], *, root: Path = SCENARIOS) -> str:
    """T-308: «typical or unique» for every hidden requirement without a group. For the test
    references the page is built where only the author sees it (the labelling-pages workflow), and
    `apply_groups` writes the answers back printing counts only. The file is groups-<name>.csv:
    scenario, id, group, comment."""
    items = []
    for scenario_id in scenario_ids:
        scenario = load_scenario(scenario_id, root, final=True)
        for r in scenario.hidden.requirements:
            if r.group is None:
                items.append(
                    {
                        "code": f"{scenario_id}/{r.id}",
                        "meta": {"scenario": scenario_id, "id": r.id},
                        "blocks": [
                            ["", r.statement],
                            ["Вид и область", f"{r.kind} · {r.area} · {scenario.info.title}"],
                        ],
                    }
                )
    rule = html.escape(CHEAT_SHEET).replace("\n", "<br>")
    return render(
        {
            "title": "Типовое или уникальное (T-308)",
            "intro": _p(rule, _keys("<b>t</b>, <b>u</b> — ответ"), SAVE_NOTE),
            "key": f"t308:{','.join(scenario_ids)}:{len(items)}",
            "file": "groups",
            "columns": ["scenario", "id", "group", "comment"],
            "answer": {
                "field": "group",
                "options": [["typical", "Типовое", "t"], ["unique", "Уникальное", "u"]],
            },
            "matches": False,
            "items": items,
        }
    )


def read_groups(path: Path) -> list[dict[str, str]]:
    """The answered rows of a groups file (empty group — not answered yet)."""
    with path.open(encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if (r.get("group") or "").strip()]
    for r in rows:
        value = r["group"].strip().lower()
        r["group"] = ANSWERS.get(value, value)
        if r["group"] not in ANSWERS.values():
            where = f"{r['scenario']}/{r['id']}"
            raise ValueError(f"{where}: group — typical или unique, а не «{value}»")
    return rows


def apply_groups(path: Path, *, root: Path = SCENARIOS) -> dict[str, int]:
    """Write the answers of a groups file into hidden.yaml (only the line of each requirement
    changes); returns counts only, so nothing of the references is printed."""
    counts = {"typical": 0, "unique": 0}
    for r in read_groups(path):
        set_group(root / r["scenario"] / "hidden.yaml", r["id"], r["group"])
        counts[r["group"]] += 1
    return counts
