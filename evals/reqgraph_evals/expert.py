"""T-607: one package of reqgraph documents for a requirements specialist, and their form.

The protocol is evals/validity/expert-protocol.md. `build` exports the SRS and the TZ of one saved
project (no model is called), and writes one page that works from disk with no network and as a
claude.ai page opened by a public link: the documents, the brief and the interview, and the form of
4 points. The answers stay in the specialist's browser; the page gives them as a CSV file to send
to the author. `summary` reads that file back."""

import asyncio
import base64
import csv
import html
import json
import re
import zipfile
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from reqgraph.graph.store import FileStore

from reqgraph_evals.labelpage import store_js

_HERE = Path(__file__).parent
TEMPLATE = _HERE / "expert_page.html"
# key, title, what to look at (the protocol's wording)
CRITERIA = (
    (
        "trace",
        "Трассировка",
        "У каждого требования виден источник (бизнес-цель, слова заказчика) и место в моделях; "
        "нет требований «ниоткуда» и целей без требований; матрица трассировки верна.",
    ),
    (
        "impact",
        "Взаимное влияние требований",
        "Требования не противоречат друг другу; зависимости и конфликты видны и разрешены; "
        "изменение одного не ломает другое незаметно.",
    ),
    (
        "complete",
        "Полнота",
        "Всё, что сказал заказчик, есть в документах; не пропущены роли, сценарии, исключения, "
        "нефункциональные требования; пустые разделы оправданы.",
    ),
    (
        "clear",
        "Однозначность",
        "Каждое требование понимается одним способом и проверяемо (числа, условия), без "
        "«быстро», «удобно», «и т. п.».",
    ),
)
SCORES = {"2": "серьёзных замечаний нет", "1": "есть замечания", "0": "по пункту не годится"}
SEVERITY = {"critical": "критичное", "major": "существенное", "minor": "мелкое"}
VERDICTS = {"yes": "да", "rework": "после доработки", "no": "нет"}
COLUMNS = ("kind", "criterion", "score", "severity", "place", "text", "fix")
DOCS = (("srs", "SRS", "srs.md"), ("tz", "ТЗ", "tz_gost34.md"))


class FormError(ValueError):
    """A form file that cannot be read as it is: the message says what is wrong."""


def _inline_images(fragment: str, folder: Path) -> str:
    """Put the schemes into the page itself (data: URLs), so the page is one file."""

    def repl(m: re.Match[str]) -> str:
        path = folder / m.group(1)
        if not path.is_file():
            return m.group(0)
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        return f'src="data:image/svg+xml;base64,{data}"'

    return re.sub(r'src="(img/[^"]+\.svg)"', repl, fragment)


def to_html(markdown: str, folder: Path) -> str:
    """One document as an HTML fragment (pandoc), schemes inlined, tables kept."""
    import pypandoc  # lazy, as in the exporters

    fragment: str = pypandoc.convert_text(
        markdown, "html", format="markdown", extra_args=["--quiet"]
    )
    return _inline_images(fragment, folder)


def sources(project: Path) -> dict[str, Any]:
    """The brief and the interview as the specialist reads them: who says what, in order."""
    brief = (project / "brief.md").read_text(encoding="utf-8")
    turns = []
    transcript = project / "interview" / "transcript.jsonl"
    if transcript.is_file():
        for line in transcript.read_text(encoding="utf-8").splitlines():
            if line.strip():
                turn = json.loads(line)
                who = "Заказчик" if turn.get("role") == "client" else "Аналитик (система)"
                turns.append([turn.get("id", ""), who, turn.get("text", "")])
    return {"brief": brief, "turns": turns}


def render(spec: Mapping[str, Any]) -> str:
    """The page for `spec`: key, criteria, docs [[id, title, html]], brief, turns."""
    data = json.dumps(spec, ensure_ascii=False).replace("<", "\\u003c")
    return (
        TEMPLATE.read_text(encoding="utf-8")
        .replace("/*TITLE*/", html.escape(str(spec["title"])))
        .replace("/*STORE*/", store_js())
        .replace("/*SPEC*/null", data)
    )


def page_spec(docs_dir: Path, project: Path, *, case: str) -> dict[str, Any]:
    src = sources(project)
    docs = [
        [key, title, to_html((docs_dir / name).read_text(encoding="utf-8"), docs_dir)]
        for key, title, name in DOCS
        if (docs_dir / name).is_file()
    ]
    return {
        "title": "Проверка пакета требований",
        "key": f"t607:{case}:v1",
        "criteria": [list(c) for c in CRITERIA],
        "scores": SCORES,
        "severity": SEVERITY,
        "verdicts": VERDICTS,
        "columns": list(COLUMNS),
        "docs": docs,
        "brief": to_html(src["brief"], docs_dir),
        "turns": src["turns"],
    }


README = """Проверка пакета требований: инструкция для специалиста

Файл page.html открывается двойным щелчком в браузере (Chrome, Edge, Firefox). Интернет не нужен,
ставить ничего не надо. В нём всё: документы (SRS и ТЗ со схемами), бриф и интервью, форма.
srs.docx и tz_gost34.docx — те же документы для Word, если так удобнее читать.

1. Откройте page.html, прочитайте вкладку «Как проверять» (5 минут).
2. Работа рассчитана на 60–90 минут. Можно закрыть файл и продолжить позже: ответы сохраняются
   в этом браузере на этом компьютере. Не открывайте файл в режиме инкогнито.
3. Когда закончите, на вкладке «Форма» нажмите «Скачать файл»: браузер сохранит
   expert-<псевдоним>.csv в папку «Загрузки». Пришлите этот файл Алексею.
   Если файл не скачивается, нажмите «Копировать» и вставьте текст в письмо.

Пожалуйста, не обсуждайте пакет с Алексеем, пока не отправите форму.
Персональные данные не нужны: псевдоним латиницей вместо имени.
"""


def build(project: Path, out: Path, *, case: str, offline: bool = False) -> list[Path]:
    """Export the documents of `project` into out/docs, write out/page.html, out/README.txt and
    out/package.zip (page, README, the two DOCX) to hand to the specialist."""
    from reqgraph.exporters.srs import export_documents

    loaded = FileStore(project).load()
    docs_dir = out / "docs"
    asyncio.run(export_documents(loaded, docs_dir, ["srs", "tz"], ["md", "docx"], offline=offline))
    out.mkdir(parents=True, exist_ok=True)
    page = out / "page.html"
    page.write_text(render(page_spec(docs_dir, project, case=case)), encoding="utf-8", newline="\n")
    readme = out / "README.txt"
    readme.write_text(README, encoding="utf-8", newline="\n")
    package = out / "package.zip"
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(page, "page.html")
        zf.write(readme, "README.txt")
        for _, _, name in DOCS:
            docx = docs_dir / name.replace(".md", ".docx")
            if docx.is_file():
                zf.write(docx, docx.name)
    return [page, readme, package]


def read_form(path: Path) -> list[dict[str, str]]:
    """The rows of a form file; refuses unknown kinds, criteria, scores and severities."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise FormError(f"{path.name}: столбцы должны быть {','.join(COLUMNS)}")
        rows = [{k: (v or "").strip() for k, v in row.items()} for row in reader]
    keys = {c[0] for c in CRITERIA}
    for n, row in enumerate(rows, start=2):
        kind = row["kind"]
        if kind not in ("meta", "score", "remark", "summary"):
            raise FormError(f"{path.name}, строка {n}: неизвестный вид {kind!r}")
        if kind == "score" and (row["criterion"] not in keys or row["score"] not in SCORES):
            raise FormError(f"{path.name}, строка {n}: оценка пункта — 0, 1 или 2 по 4 пунктам")
        if kind == "remark" and (
            row["criterion"] not in keys | {"other"} or row["severity"] not in SEVERITY
        ):
            raise FormError(f"{path.name}, строка {n}: у замечания нужны пункт и важность")
        if kind == "summary" and row["score"] not in VERDICTS:
            raise FormError(f"{path.name}, строка {n}: итог — yes, rework или no")
    return rows


def summary(rows: Sequence[Mapping[str, str]]) -> str:
    """Markdown: who, the score and the remarks by importance for each point, the verdict."""
    meta = {r["criterion"]: r["text"] for r in rows if r["kind"] == "meta"}
    scores = {r["criterion"]: r["score"] for r in rows if r["kind"] == "score"}
    remarks = Counter((r["criterion"], r["severity"]) for r in rows if r["kind"] == "remark")
    titles = {c[0]: c[1] for c in CRITERIA} | {"other": "Другое"}
    lines = [
        f"Специалист: {meta.get('rater', '—')}, опыт {meta.get('experience', '—')} лет, "
        f"роль: {meta.get('role', '—')}; ушло минут: {meta.get('minutes', '—')}",
        "",
        "| Пункт | Оценка | Критичных | Существенных | Мелких |",
        "|---|---|---|---|---|",
    ]
    for key, title in titles.items():
        score = scores.get(key, "—" if key != "other" else "")
        counts = [remarks[(key, s)] for s in SEVERITY]
        if key == "other" and not any(counts):
            continue
        lines.append(f"| {title} | {score} | " + " | ".join(map(str, counts)) + " |")
    total = sum(remarks.values())
    lines += ["", f"Замечаний всего: {total}"]
    for r in rows:
        if r["kind"] == "summary":
            lines.append(f"Итог: {VERDICTS[r['score']]}. {r['text']}".rstrip())
    return "\n".join(lines) + "\n"
