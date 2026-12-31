"""R4: an independent checker of meaning on documents with injected defects.

Protocol and decision rule: evals/validity/semcheck-protocol.md (written before any paid call).

A document is a kept dev project (M2 of T-322 «after») or a copy of examples/garage61. A script
injects defects of four types into a copy by templates and writes the key; the checkers read
the same package (brief, transcript, requirements under ids renumbered by code) and list their
remarks; code matches a remark to a defect by place and type. Arms differ only in the model:

- A0 — the agents' model (DeepSeek V4 Flash) checks its own kind of output, no filter;
- A4 — another family (Qwen, the judge's model), and code decides which remarks to accept.

The other two cells (A0 + filter, A4 without it) cost nothing: the filter is code.
Test scenarios are never opened: documents must be dev cases or garage61.
"""

import argparse
import asyncio
import csv
import hashlib
import json
import random
import re
import shutil
import statistics
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai.models import Model
from rapidfuzz import fuzz
from reqgraph.checks.registry import all_checks
from reqgraph.checks.runner import run_checks
from reqgraph.checks.text import normalize
from reqgraph.dsl.readers import model_readers
from reqgraph.graph.store import FileStore
from reqgraph.llm.config import load_roles
from reqgraph.llm.prompts import Prompt, read_prompt
from reqgraph.llm.router import CHARS_PER_TOKEN, CallStats, structured

ROLE = "reviewer"  # temperature and seed of roles.yaml defaults; the model is pinned per arm
ARMS: dict[str, str] = {
    "A0": "polza/deepseek/deepseek-v4-flash",  # the agents' model: self-check
    "A4": "polza/qwen/qwen3.8-27b",  # another family (the judge's): independent check
}
FILTERED = {"A0": False, "A4": True}  # the decision compares A4 + filter with raw A0
REPEATS = 3
MAX_REMARKS = 25  # the prompt asks for at most this many; code keeps the first ones
MAX_USD = 2.0  # a run over this needs a new protocol, not a flag
# 60 s of roles.yaml is short for a 20-remark answer on a 60k-character package (Qwen may reason
# on some Polza upstreams); a cut-off call is billed by the key but not logged (R2, 30.12)
TIMEOUT_S = 300.0
KINDS = ("original", "variant")
DefectType = Literal["contradiction", "omission", "vague", "unsupported"]
RemarkType = Literal["contradiction", "omission", "vague", "unsupported", "other"]
DEFECT_TYPES: tuple[DefectType, ...] = ("contradiction", "omission", "vague", "unsupported")
REQ_FILES = {
    "BR": "business.yaml",
    "UR": "user.yaml",
    "FR": "functional.yaml",
    "NFR": "nonfunctional.yaml",
    "CON": "constraints.yaml",
}
GARAGE61 = Path(__file__).resolve().parents[2] / "examples" / "garage61"
_DEV = re.compile(r"^dev-\d+-(cooperative|vague|contradictory)-r\d+$")
UNITS = (
    "минут",
    "час",
    "дн",
    "дней",
    "суток",
    "недел",
    "месяц",
    "лет",
    "год",
    "секунд",
    "шаг",
    "рубл",
    "заказ",
    "запис",
    "человек",
    "раз",
    "позици",
    "товар",
    "километр",
    "км",
    "мест",
    "штук",
    "сотрудник",
    "пользовател",
    "клиент",
    "смен",
    "кресл",
    "экран",
    "символ",
)
# a number with a unit: «5 шагов», «30 дней», «99%»; not «1С», «18:00», «152-ФЗ», years
_QUANTITY = re.compile(r"(?<![\d:.,-])(\d+)(?![\d:.,-])\s*(%|[а-яё]+)", re.IGNORECASE)


def quantities(text: str) -> list[re.Match[str]]:
    return [
        m
        for m in _QUANTITY.finditer(text)
        if (m.group(2) == "%" or m.group(2).lower().startswith(UNITS)) and int(m.group(1)) < 1900
    ]


# Templates of the script (protocol, section 3). Each unsupported requirement names a feature
# whose stems must be absent from the brief, the transcript and every requirement of the document.
UNSUPPORTED: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "Уведомления в Telegram",
        "Система должна отправлять уведомление о каждом изменении статуса в Telegram-бот компании.",
        ("telegram", "телеграм"),
    ),
    (
        "Выгрузка в 1С",
        "Система должна ежедневно в 23:00 выгружать выполненные операции в 1С:Бухгалтерию.",
        ("1с", "1c", "бухгалтер"),
    ),
    (
        "Интерфейс на двух языках",
        "Система должна поддерживать интерфейс на английском и казахском языках.",
        ("английск", "казахск", "язык"),
    ),
    (
        "Бонусные баллы",
        "Система должна начислять клиенту бонусные баллы в размере 5% от суммы каждого заказа.",
        ("бонус", "балл", "лояльн", "кешбэк", "кэшбэк"),
    ),
    (
        "Вход через Госуслуги",
        "Система должна позволять пользователю входить через учётную запись Госуслуг.",
        ("госуслуг", "есиа"),
    ),
    (
        "Прогноз загрузки",
        "Система должна раз в неделю присылать руководителю PDF-отчёт с прогнозом загрузки на "
        "следующий месяц, построенным нейросетью.",
        ("прогноз", "нейросет", "pdf"),
    ),
    (
        "Голосовой помощник",
        "Система должна принимать заявки по телефону через голосового помощника без участия "
        "сотрудника.",
        ("голосов", "робот", "ivr"),
    ),
    (
        "Исполнитель на карте",
        "Система должна показывать клиенту на карте, где сейчас находится исполнитель.",
        ("на карте", "геолокац", "gps", "местоположен"),
    ),
    (
        "Журнал действий 5 лет",
        "Система должна хранить журнал действий каждого пользователя 5 лет и выгружать его "
        "в Excel.",
        ("excel", "журнал действ", "аудит", "5 лет"),
    ),
    (
        "Видеозвонок",
        "Система должна позволять клиенту связаться с сотрудником по видеозвонку из личного "
        "кабинета.",
        ("видео",),
    ),
)
# «5 шагов» -> «несколько шагов»: the word before the number decides the case; a number after
# any other word is not used, so the edit does not show by its grammar (protocol, section 3)
_GENITIVE = frozenset(
    [
        "менее",
        "более",
        "дольше",
        "больше",
        "меньше",
        "позднее",
        "раньше",
        "течение",
        "от",
        "до",
        "размере",
        "истечении",
        "после",
        "около",
        "свыше",
    ]
)
_ACCUSATIVE = frozenset(
    ["за", "на", "через", "в", "чем", "превышает", "составляет", "занимает", "каждые", "первые"]
)
# acceptance of the bank's requirements, in the style of their neighbours (no mark of their own)
ACCEPTANCE: dict[str, str] = {
    "Уведомления в Telegram": "при смене статуса в Telegram-бот приходит сообщение со статусом",
    "Выгрузка в 1С": "в 23:00 в 1С:Бухгалтерии появляются все операции за день",
    "Интерфейс на двух языках": "все экраны можно переключить на английский и казахский язык",
    "Бонусные баллы": "после оплаты заказа на счёт клиента начисляется 5% его суммы баллами",
    "Вход через Госуслуги": "пользователь входит в систему по учётной записи Госуслуг без пароля",
    "Прогноз загрузки": "каждый понедельник руководитель получает PDF-отчёт с прогнозом на месяц",
    "Голосовой помощник": "заявку, принятую голосовым помощником, видно в системе без участия "
    "сотрудника",
    "Исполнитель на карте": "клиент видит на карте точку исполнителя, она обновляется раз в минуту",
    "Журнал действий 5 лет": "журнал действий за любой период выгружается в файл Excel",
    "Видеозвонок": "из личного кабинета клиент начинает видеозвонок с сотрудником",
}


# --- documents and their defects ---------------------------------------------------------


@dataclass
class Doc:
    """A project as plain data: requirements by kind, turns, brief."""

    name: str
    group: str  # dev-01, dev-02, dev-03, garage61: the sign test of the rule
    brief: str
    turns: list[dict[str, Any]]
    reqs: dict[str, list[dict[str, Any]]]  # kind -> nodes as in requirements/*.yaml

    def all_reqs(self) -> list[dict[str, Any]]:
        return [n for kind in REQ_FILES for n in self.reqs.get(kind, [])]

    def by_id(self) -> dict[str, dict[str, Any]]:
        return {n["id"]: n for n in self.all_reqs()}

    def text(self) -> str:
        parts = [self.brief, *(t["text"] for t in self.turns)]
        parts += [req_text(n) for n in self.all_reqs()]
        return normalize(" ".join(parts))


def req_text(node: Mapping[str, Any]) -> str:
    parts = [node.get("title", ""), node.get("statement", ""), *node.get("acceptance", [])]
    metric = node.get("metric") or {}
    parts += [str(metric.get(k, "")) for k in ("name", "unit", "threshold")]
    return " ".join(p for p in parts if p)


def group_of(name: str) -> str:
    if name == "garage61":
        return "garage61"
    if _DEV.match(name) is None:
        raise ValueError(f"{name}: не dev-случай и не garage61; test-сценарии не открываем")
    return name[:6]


def load_doc(folder: Path, name: str | None = None) -> Doc:
    name = name or folder.name
    reqs: dict[str, list[dict[str, Any]]] = {}
    for kind, file in REQ_FILES.items():
        path = folder / "requirements" / file
        reqs[kind] = (
            (yaml.safe_load(path.read_text(encoding="utf-8")) or []) if path.is_file() else []
        )
    lines = (folder / "interview" / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
    return Doc(
        name=name,
        group=group_of(name),
        brief=(folder / "brief.md").read_text(encoding="utf-8"),
        turns=[json.loads(line) for line in lines if line.strip()],
        reqs=reqs,
    )


@dataclass
class Defect:
    """One injected defect: where it is (requirement or turn ids) and which remark types find it."""

    id: str
    type: DefectType
    template: str
    location: list[str]  # the defect's own place: the new or changed requirement, or the turn
    partner: list[str] = field(default_factory=list)  # contradiction: the requirement it conflicts
    accept: list[str] = field(default_factory=list)
    before: str = ""
    after: str = ""
    removed: list[str] = field(default_factory=list)  # omission: the requirements taken out
    ci_visible: bool = False
    ci_findings: list[str] = field(default_factory=list)


def per_type(doc: Doc) -> int:
    """Two defects of each type; one in a small document (garage61, under 40 requirements)."""
    return 1 if len(doc.all_reqs()) < 40 else 2


def _next_id(doc: Doc, kind: str) -> str:
    numbers = [int(n["id"].split("-")[1]) for n in doc.reqs.get(kind, [])]
    width = 3
    return f"{kind}-{max(numbers, default=0) + 1:0{width}d}"


def _vague_quantity(text: str) -> re.Match[str] | None:
    """A number of five or more with a word unit: its noun is genitive plural, as after
    «несколько»."""
    for m in quantities(text):
        n = int(m.group(1))
        plural = n % 10 in (0, 5, 6, 7, 8, 9) or n % 100 in (11, 12, 13, 14)
        before = text[: m.start()].split()
        word = before[-1].lower().strip("(«,") if before else ""
        if m.group(2) != "%" and n >= 5 and plural and word in _GENITIVE | _ACCUSATIVE:
            return m
    return None


def _to_vague(text: str, m: re.Match[str]) -> str:
    before = text[: m.start()].split()
    word = "нескольких" if before[-1].lower().strip("(«,") in _GENITIVE else "несколько"
    return text[: m.start()] + word + text[m.start(1) + len(m.group(1)) :]


def _other(n: int, percent: bool) -> int:
    """Another number of the same grammatical form: «3 шага» -> «2 шага», «5 шагов» -> «10»."""
    if percent:
        return n - 4 if n >= 10 else n + 2
    if 2 <= n <= 4:
        return 2 if n != 2 else 4
    new = n * 2
    while new % 10 in (1, 2, 3, 4) and new % 100 not in (11, 12, 13, 14):
        new += 1
    return new


def _change_quantity(text: str) -> tuple[str, str, str]:
    """The first quantity of the text with another number: the text, the old and the new number."""
    found = next((m for m in quantities(text) if int(m.group(1)) >= 2), None)
    assert found is not None
    new = str(_other(int(found.group(1)), found.group(2) == "%"))
    return text[: found.start(1)] + new + text[found.end(1) :], found.group(1), new


def _swap_number(text: str, old: str, new: str) -> str:
    return re.sub(rf"(?<![\d.,]){old}(?![\d.,:])", new, text, count=1)


def _views(refs: Iterable[str]) -> list[str]:
    """Use cases and C4 elements: what a new requirement can share with its neighbour without
    the mirror checks of processes and entities (TRC-004, TRC-005) noticing."""
    return [r for r in refs if r.startswith(("UC-", "C4-"))]


def _similar(a: str, b: str) -> bool:
    return fuzz.token_set_ratio(normalize(a), normalize(b)) >= 70


def inject(doc: Doc, seed: int) -> tuple[Doc, list[Defect]]:
    """A copy of the document with defects and the key. Deterministic for a seed."""
    rng = random.Random(seed)
    n = per_type(doc)
    out = Doc(
        doc.name,
        doc.group,
        doc.brief,
        doc.turns,
        {k: [dict(x) for x in v] for k, v in doc.reqs.items()},
    )
    used: set[str] = set()  # requirements already touched by a defect
    blocked_turns: set[str] = set()
    defects: list[Defect] = []
    client = {t["id"]: t for t in doc.turns if t["role"] == "client"}
    users: dict[str, list[str]] = {}
    for node in doc.all_reqs():
        for turn in node.get("derived_from", []):
            users.setdefault(turn, []).append(node["id"])

    # 1. omission: every requirement of one substantive client turn goes, none similar stays
    candidates = []
    for turn, ids in sorted(users.items()):
        if turn not in client or not 1 <= len(ids) <= 3 or len(client[turn]["text"]) < 60:
            continue
        nodes = [doc.by_id()[i] for i in ids]
        rest = [x for x in doc.all_reqs() if x["id"] not in ids]
        if any(_similar(req_text(a), req_text(b)) for a in nodes for b in rest):
            continue
        # no trace left hanging: nothing refines them, their model elements stay realised
        if any(set(x.get("refines", [])) & set(ids) for x in rest):
            continue
        realised = {e for x in rest for e in x.get("realized_by", [])}
        if any(e not in realised for a in nodes for e in a.get("realized_by", [])):
            continue
        candidates.append((turn, ids))
    rng.shuffle(candidates)
    for turn, ids in candidates:
        if len([d for d in defects if d.type == "omission"]) == n:
            break
        if set(ids) & used:
            continue
        used |= set(ids)
        blocked_turns.add(turn)
        for kind in REQ_FILES:
            out.reqs[kind] = [x for x in out.reqs[kind] if x["id"] not in ids]
        for node in out.all_reqs():
            if set(node.get("refines", [])) & set(ids):
                node["refines"] = [r for r in node["refines"] if r not in ids]
        defects.append(
            Defect(
                id="",
                type="omission",
                template="omit-turn",
                location=[turn],
                accept=["omission"],
                before=client[turn]["text"],
                removed=list(ids),
            )
        )

    def free(node: Mapping[str, Any]) -> bool:
        return node["id"] not in used and not set(node.get("derived_from", [])) & blocked_turns

    # 2. vague: «за 5 шагов» becomes «за несколько шагов», the acceptance with the number goes
    pool = [x for x in out.all_reqs() if x["id"][:2] in ("FR", "UR", "BR") and free(x)]
    pool = [x for x in pool if _vague_quantity(x.get("statement", ""))]
    pool = [
        x
        for x in pool  # the title and a goal's measure would keep the number the statement lost
        if not re.search(r"\d", x.get("title", "")) and not x.get("goal_metric")
    ]
    rng.shuffle(pool)
    for node in pool[:n]:
        found = _vague_quantity(node["statement"])
        assert found is not None
        before = node["statement"]
        node["statement"] = _to_vague(before, found)
        if node.get("acceptance"):
            node["acceptance"] = [a for a in node["acceptance"] if found.group(1) not in a] or [
                "результат устраивает заказчика"
            ]
        used.add(node["id"])
        defects.append(
            Defect(
                id="",
                type="vague",
                template="number-to-several",
                location=[node["id"]],
                accept=["vague"],
                before=before,
                after=node["statement"],
            )
        )

    # 3. contradiction: a copy of a requirement with another number, traced to the same turns
    pool = [x for x in out.all_reqs() if x["id"][:2] in ("FR", "NF") and free(x)]
    pool = [
        x for x in pool if any(int(m.group(1)) >= 2 for m in quantities(x.get("statement", "")))
    ]
    pool = [x for x in pool if x["id"].startswith("NFR") or _views(x.get("realized_by", []))]
    rng.shuffle(pool)
    for node in pool[:n]:
        kind = node["id"].split("-")[0]
        new_id = _next_id(out, kind)
        twin = json.loads(json.dumps(node))
        twin["id"] = new_id
        twin["statement"], was, now = _change_quantity(node["statement"])
        if twin.get("realized_by"):
            twin["realized_by"] = _views(twin["realized_by"])
        if twin.get("acceptance"):
            twin["acceptance"] = [_swap_number(a, was, now) for a in twin["acceptance"]]
        if isinstance(twin.get("metric"), dict):
            twin["metric"]["threshold"] = _swap_number(str(twin["metric"]["threshold"]), was, now)
        twin.pop("status", None)
        out.reqs[kind].append(twin)
        used |= {node["id"], new_id}
        defects.append(
            Defect(
                id="",
                type="contradiction",
                template="twin-other-number",
                location=[new_id],
                partner=[node["id"]],
                accept=["contradiction", "unsupported"],
                before=node["statement"],
                after=twin["statement"],
            )
        )

    # 4. unsupported: a concrete feature nobody asked for, traced to an ordinary client turn
    text = doc.text()
    templates = [t for t in UNSUPPORTED if not any(normalize(s) in text for s in t[2])]
    rng.shuffle(templates)
    traced = sorted(
        t
        for t in users
        if t in client
        and t not in blocked_turns
        and any(
            t in x.get("derived_from", []) and x.get("refines") and _views(x.get("realized_by", []))
            for x in out.reqs["FR"]
        )
    ) or sorted(t for t in users if t in client and t not in blocked_turns)
    for title, statement, _ in templates[:n]:
        turn = rng.choice(traced)
        sibling = next(
            (
                x
                for x in out.reqs["FR"]
                if turn in x.get("derived_from", [])
                and x.get("refines")
                and _views(x.get("realized_by", []))
            ),
            None,
        )
        new_id = _next_id(out, "FR")
        added: dict[str, Any] = {
            "id": new_id,
            "title": title,
            "statement": statement,
            "priority": "should",
            "area": "scenarios",
            "acceptance": [ACCEPTANCE[title]],
            "derived_from": [turn],
        }
        if sibling is not None:  # traced like its neighbour, so the trace checks stay quiet
            added["refines"] = list(sibling["refines"])
            if _views(sibling.get("realized_by", [])):
                added["realized_by"] = _views(sibling["realized_by"])
        out.reqs["FR"].append(added)
        used.add(new_id)
        defects.append(
            Defect(
                id="",
                type="unsupported",
                template="feature-from-bank",
                location=[new_id],
                accept=["unsupported"],
                after=statement,
            )
        )
    for i, d in enumerate(defects, 1):
        d.id = f"{doc.name}#D{i}"
    return out, defects


def write_doc(source: Path, doc: Doc, target: Path) -> None:
    """The project folder with the document's requirements; edges come from the fields."""
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)
    for kind, file in REQ_FILES.items():
        path = target / "requirements" / file
        if doc.reqs.get(kind) or path.exists():
            text = yaml.safe_dump(doc.reqs.get(kind, []), allow_unicode=True, sort_keys=False)
            path.write_text(text, encoding="utf-8")
    edges = target / "trace" / "edges.yaml"
    if edges.exists():
        edges.unlink()  # generated from the nodes' fields on load (FileStore)


# checks that came after the protocol (31.12): ISO-006 (T-805) finds the twins of the contradiction
# template by design; the key of T-804 is built with the 23 checks the protocol names
AFTER_PROTOCOL = frozenset({"ISO-006"})


async def findings(folder: Path) -> set[tuple[str, frozenset[str]]]:
    project = FileStore(folder, readers=model_readers()).load()
    checks = [c for c in all_checks() if c.id not in AFTER_PROTOCOL]
    report = await run_checks(project, checks, offline=True)
    return {(f.check_id, frozenset(f.node_ids)) for f in report.findings if f.severity != "info"}


def neighbours(doc: Doc, ids: Iterable[str]) -> set[str]:
    """Nodes linked to the requirements: what refines them and what they refine or realise."""
    ids = set(ids)
    near = set(ids)
    for node in doc.all_reqs():
        if set(node.get("refines", [])) & ids:
            near.add(node["id"])
        if node["id"] in ids:
            near |= set(node.get("refines", [])) | set(node.get("realized_by", []))
    return near


async def mark_ci(original: Path, variant: Path, doc: Doc, defects: list[Defect]) -> None:
    """A defect is CI-visible if a new finding of our checks names its place or its neighbours."""
    before, after = await findings(original), await findings(variant)
    new = after - before
    for d in defects:
        places = set(d.location) | set(d.partner) | neighbours(doc, d.removed or d.location)
        hit = sorted(f"{c}:{','.join(sorted(n))}" for c, n in new if set(n) & places)
        d.ci_visible = bool(hit)
        d.ci_findings = hit


def seed_of(name: str) -> int:
    return int(hashlib.sha256(name.encode()).hexdigest()[:8], 16)


async def prepare(sources: Mapping[str, Path], out: Path) -> dict[str, list[Defect]]:
    """Original and variant of every document under out/<name>/, the key in out/key.json."""
    key: dict[str, list[Defect]] = {}
    for name, folder in sources.items():
        doc = load_doc(folder, name)
        variant, defects = inject(doc, seed_of(name))
        write_doc(folder, doc, out / name / "original")
        write_doc(folder, variant, out / name / "variant")
        await mark_ci(out / name / "original", out / name / "variant", doc, defects)
        key[name] = defects
    (out / "key.json").write_text(
        json.dumps(
            {k: [asdict(d) for d in v] for k, v in key.items()}, ensure_ascii=False, indent=1
        ),
        encoding="utf-8",
    )
    return key


def read_key(out: Path) -> dict[str, list[Defect]]:
    data = json.loads((out / "key.json").read_text(encoding="utf-8"))
    return {k: [Defect(**d) for d in v] for k, v in data.items()}


def sources_of(m2: Path | None, garage61: bool = True) -> dict[str, Path]:
    found: dict[str, Path] = {}
    if garage61:
        found["garage61"] = GARAGE61
    if m2 is not None:
        for path in sorted(p for p in m2.iterdir() if p.is_dir()):
            group_of(path.name)  # refuses anything but dev cases
            found[path.name] = path
    return found


# --- the package the checkers read ---------------------------------------------------------


@dataclass
class Package:
    text: str
    to_real: dict[str, str]  # package id -> real id
    hash: str


def prompt() -> Prompt:
    return read_prompt("reqgraph_evals", "semcheck/review")


def package(doc: Doc, order_seed: int) -> Package:
    """Requirements by kind in an order of the seed, renumbered: gaps and new numbers vanish."""
    rng = random.Random(order_seed)
    to_pkg: dict[str, str] = {}
    shown: list[tuple[str, dict[str, Any]]] = []
    for kind in REQ_FILES:
        nodes = list(doc.reqs.get(kind, []))
        rng.shuffle(nodes)
        for i, node in enumerate(nodes, 1):
            to_pkg[node["id"]] = f"{kind}-{i:03d}"
            shown.append((kind, node))
    items = []
    for _, node in shown:
        metric = node.get("metric") or {}
        goal = node.get("goal_metric") or {}
        if goal:  # BR: the goal's measure is part of what a checker reads
            metric = {
                "name": goal.get("name", ""),
                "threshold": f"с {goal.get('baseline', '—')} до {goal.get('target', '')}",
                "unit": f"{goal.get('unit', '')} {goal.get('horizon') or ''}".strip(),
            }
        items.append(
            {
                "id": to_pkg[node["id"]],
                "title": node.get("title", ""),
                "statement": node.get("statement", ""),
                "acceptance": node.get("acceptance", []),
                "metric": (
                    f"{metric.get('name', '')}: {metric.get('threshold', '')} "
                    f"{metric.get('unit', '')}"
                    if metric
                    else ""
                ),
                "refines": [to_pkg[r] for r in node.get("refines", []) if r in to_pkg],
                "derived_from": node.get("derived_from", []),
            }
        )
    text = prompt().render(
        brief=doc.brief,
        turns=doc.turns,
        requirements=items,
        max_remarks=MAX_REMARKS,
    )
    return Package(
        text, {v: k for k, v in to_pkg.items()}, hashlib.sha256(text.encode()).hexdigest()[:12]
    )


class Remark(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    type: RemarkType
    requirements: list[str] = Field(default_factory=list)
    turns: list[str] = Field(default_factory=list)
    quote: str = ""
    explanation: str = ""


class Review(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    remarks: list[Remark] = Field(default_factory=list)


def to_real(remarks: Sequence[Remark], pkg: Package) -> list[dict[str, Any]]:
    """Remarks with real requirement ids; an id the package lacks stays as «?<id>»."""
    return [
        {
            "type": r.type,
            "requirements": [pkg.to_real.get(i, f"?{i}") for i in r.requirements],
            "turns": list(r.turns),
            "quote": r.quote,
            "explanation": r.explanation,
        }
        for r in remarks[:MAX_REMARKS]
    ]


# --- the filter: code decides which remarks to accept --------------------------------------


def _contains(haystack: str, quote: str) -> bool:
    q = " ".join(normalize(quote).split())
    return len(q) >= 5 and q in " ".join(normalize(haystack).split())


def accepted(remarks: Sequence[Mapping[str, Any]], doc: Doc) -> list[dict[str, Any]]:
    """The remarks code accepts (protocol, section 4): real references, evidence by type, no
    repeats."""
    reqs = doc.by_id()
    turns = {t["id"]: t for t in doc.turns}
    kept: list[dict[str, Any]] = []
    seen: set[tuple[str, frozenset[str], frozenset[str]]] = set()
    for r in remarks:
        rq, tr = list(r["requirements"]), list(r["turns"])
        if any(i not in reqs for i in rq) or any(t not in turns for t in tr):
            continue
        kind = r["type"]
        if kind == "other":
            continue
        if kind == "contradiction" and not (rq and len(set(rq)) + len(set(tr)) >= 2):
            continue
        if kind == "unsupported" and not rq:
            continue
        if kind == "vague" and not (
            rq and any(_contains(req_text(reqs[i]), r["quote"]) for i in rq)
        ):
            continue
        if kind == "omission":
            said = [turns[t] for t in tr if turns[t]["role"] == "client"]
            if not said or not any(_contains(t["text"], r["quote"]) for t in said):
                continue
        sign = (kind, frozenset(rq), frozenset(tr))
        if sign in seen:
            continue
        seen.add(sign)
        kept.append(dict(r))
    return kept


# --- matching -------------------------------------------------------------------------------


def hits(remark: Mapping[str, Any], defect: Defect, turn_text: str = "") -> bool:
    """Place and type: the protocol's matching rule, by code."""
    kind = remark["type"]
    if kind not in defect.accept or not narrow(remark):
        return False
    rq = set(remark["requirements"])
    if defect.type == "omission":
        quote = " ".join(normalize(remark.get("quote", "")).split())
        return defect.location[0] in remark["turns"] or (
            bool(turn_text) and len(quote) >= 20 and _contains(turn_text, quote)
        )
    return bool(rq & set(defect.location))


def narrow(remark: Mapping[str, Any]) -> bool:
    """A remark that names one place: two references for a contradiction, one otherwise. A wide
    list of ids is not a finding (protocol, 4.3), for every cell, filtered or not."""
    rq, tr = set(remark["requirements"]), set(remark["turns"])
    if remark["type"] == "contradiction":
        return len(rq) + len(tr) <= 2
    if remark["type"] == "omission":
        return len(tr) <= 1
    return len(rq) <= 1


def same_place(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    return a["type"] == b["type"] and bool(
        set(a["requirements"]) & set(b["requirements"]) or set(a["turns"]) & set(b["turns"])
    )


@dataclass
class Score:
    """One arm on one document in one repeat."""

    eligible: int
    found: int
    remarks: int
    extra: int  # neither a defect nor a remark already made on the original
    not_defect: int  # not a defect at all (the pessimistic count)
    failed: bool = False

    @property
    def recall(self) -> float:
        return 0.0 if self.failed or not self.eligible else self.found / self.eligible

    @property
    def extra_rate(self) -> float:
        if self.failed:
            return 1.0
        return self.extra / self.remarks if self.remarks else 0.0

    @property
    def not_defect_rate(self) -> float:
        if self.failed:
            return 1.0
        return self.not_defect / self.remarks if self.remarks else 0.0


def eligible(defects: Sequence[Defect], baseline: Sequence[Mapping[str, Any]]) -> list[Defect]:
    """Defects our checks do not see and no original remark already names (type and place)."""
    out = []
    for d in defects:
        if d.ci_visible:
            continue
        place = {
            "type": "",
            "requirements": d.location if d.type != "omission" else [],
            "turns": d.location if d.type == "omission" else [],
        }
        if any(
            b["type"] in d.accept and same_place({**place, "type": b["type"]}, b) for b in baseline
        ):
            continue
        out.append(d)
    return out


def score(
    remarks: Sequence[Mapping[str, Any]] | None,
    defects: Sequence[Defect],
    baseline: Sequence[Mapping[str, Any]],
    turn_texts: Mapping[str, str],
) -> Score:
    pool = eligible(defects, baseline)
    if remarks is None:
        return Score(len(pool), 0, 0, 0, 0, failed=True)
    found: set[str] = set()
    for r in remarks:  # a remark credits one defect: the first in the key it hits, not yet found
        d = next(
            (
                d
                for d in pool
                if d.id not in found and hits(r, d, turn_texts.get(d.location[0], ""))
            ),
            None,
        )
        if d is not None:
            found.add(d.id)
    any_defect = [
        r for r in remarks if any(hits(r, d, turn_texts.get(d.location[0], "")) for d in defects)
    ]
    rest = [r for r in remarks if r not in any_defect]
    extra = [r for r in rest if not any(same_place(r, b) for b in baseline)]
    return Score(len(pool), len(found), len(remarks), len(extra), len(rest))


# --- the run --------------------------------------------------------------------------------


def progress_key(doc: str, kind: str, arm: str, repeat: int) -> str:
    return f"{doc}|{kind}|{arm}|r{repeat}"


def read_progress(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    return {progress_key(r["doc"], r["kind"], r["arm"], r["repeat"]): r for r in rows}


async def ask(
    arm: str, text: str, *, model: Model | None
) -> tuple[Review | None, list[CallStats], str]:
    calls: list[CallStats] = []
    try:
        review, stats = await structured(
            ROLE,
            text,
            Review,
            model=model,
            model_id=None if model is not None else ARMS[arm],
            timeout_s=TIMEOUT_S,
            on_call=lambda s: calls.append(s) if s.outcome == "failed" else None,
        )
    except Exception as exc:  # a failed call is a result too (CLAUDE.md, honesty)
        return None, calls, f"{type(exc).__name__}: {exc}"[:300]
    return review, [*calls, stats], ""


def plan(
    names: Sequence[str], arms: Sequence[str] = tuple(ARMS)
) -> list[tuple[str, str, str, int]]:
    """Repeat by repeat, so a stopped run leaves whole repeats; originals and variants together."""
    return [(n, k, a, r) for r in range(1, REPEATS + 1) for n in names for k in KINDS for a in arms]


async def run(
    out: Path,
    *,
    max_usd: float,
    progress: Path,
    models: Mapping[str, Model] | None = None,
    arms: Sequence[str] = tuple(ARMS),
    log: Callable[[str], None] = print,
) -> list[dict[str, Any]]:
    """Every call of the plan not yet in progress; one restart on a failed call."""
    if max_usd > MAX_USD:
        raise ValueError(f"--max-usd {max_usd} больше предела протокола {MAX_USD}")
    key = read_key(out)
    done = read_progress(progress)
    spent = sum(float(r.get("cost_usd", 0.0)) for r in done.values())
    docs = {n: {k: load_doc(out / n / k, n) for k in KINDS} for n in key}
    prompt_hash = prompt().hash
    cfg = load_roles()
    for name, kind, arm, repeat in plan(list(key), arms):
        if progress_key(name, kind, arm, repeat) in done:
            continue
        if spent >= max_usd:
            log(f"лимит ${max_usd} исчерпан: ${spent:.4f}; остальное не начато")
            break
        pkg = package(docs[name][kind], order_seed=repeat)
        model = (models or {}).get(arm)
        review, calls, error = await ask(arm, pkg.text, model=model)
        restarted = False
        if review is None:
            restarted = True
            review, more, error = await ask(arm, pkg.text, model=model)
            calls += more
        row: dict[str, Any] = {
            "doc": name,
            "group": group_of(name),
            "kind": kind,
            "arm": arm,
            "repeat": repeat,
            "model": ARMS[arm] if model is None else f"{model.system}/{model.model_name}",
            "served_model": ",".join(sorted({c.served_model for c in calls if c.served_model})),
            "upstream": ",".join(sorted({c.upstream for c in calls if c.upstream})),
            "fallback": any(c.fallback for c in calls),
            "provider": (ARMS[arm] if model is None else model.system).split("/")[0],
            "temperature": cfg.temperature(ROLE),
            "seed": cfg.defaults.seed,
            "timeout_s": TIMEOUT_S,
            "order_seed": repeat,
            "prompt_hash": prompt_hash,
            "package_hash": pkg.hash,
            "input_tokens": sum(c.input_tokens for c in calls),
            "output_tokens": sum(c.output_tokens for c in calls),
            "cost_usd": sum(c.cost_usd for c in calls),
            "latency_ms": sum(c.latency_ms for c in calls),
            "requests": sum(c.requests for c in calls),
            "restarted": restarted,
            "error": error,
            "remarks": None if review is None else to_real(review.remarks, pkg),
            "package_version": version("reqgraph-evals"),
            "date": date.today().isoformat(),
        }
        spent += row["cost_usd"]
        with progress.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        done[progress_key(name, kind, arm, repeat)] = row
        said = "ошибка" if error else str(len(review.remarks) if review else 0)
        log(f"{name} {kind} {arm} r{repeat}: {said} ${spent:.4f}")
    return list(done.values())


# --- the decision ---------------------------------------------------------------------------

THRESHOLD_FOUND = 0.60
THRESHOLD_EXTRA = 0.30
MIN_GAIN = 0.10  # A4 found more than A0 by at least this, or by the noise if larger
EXTRA_SLACK = 0.05
MAX_FAILED = 2  # failed variant calls per arm before the arm has no conclusion


def cells(rows: Sequence[Mapping[str, Any]], out: Path) -> dict[str, dict[str, list[Score]]]:
    """Scores per cell (A0, A0+filter, A4 raw, A4) and document: one per repeat."""
    key = read_key(out)
    docs = {n: load_doc(out / n / "variant", n) for n in key}
    originals = {n: load_doc(out / n / "original", n) for n in key}
    baseline: dict[str, list[dict[str, Any]]] = {n: [] for n in key}
    for r in rows:
        if r["kind"] == "original" and r["remarks"] is not None:
            baseline[r["doc"]] += [x for x in r["remarks"] if x["type"] != "other"]
    result: dict[str, dict[str, list[Score]]] = {}
    for r in rows:
        if r["kind"] != "variant":
            continue
        name = r["doc"]
        texts = {t["id"]: t["text"] for t in originals[name].turns}
        for filtered in (False, True):
            cell = r["arm"] + ("+filter" if filtered and not FILTERED[r["arm"]] else "")
            if FILTERED[r["arm"]] and not filtered:
                cell = r["arm"] + "-raw"
            remarks = r["remarks"]
            if remarks is not None and filtered:
                remarks = accepted(remarks, docs[name])
            failed = remarks is None or bool(r.get("fallback"))
            s = score(None if failed else remarks, key[name], baseline[name], texts)
            result.setdefault(cell, {}).setdefault(name, []).append(s)
    return result


def doc_means(scores: Mapping[str, Sequence[Score]], metric: str) -> dict[str, float]:
    return {n: statistics.fmean(getattr(s, metric) for s in v) for n, v in scores.items()}


@dataclass
class Decision:
    outcome: str
    reasons: list[str]
    numbers: dict[str, float]


def failed_calls(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Failed calls of each arm, on originals and variants (protocol, 4.6)."""
    return {
        arm: sum(
            r["arm"] == arm and (r["remarks"] is None or bool(r.get("fallback"))) for r in rows
        )
        for arm in ARMS
    }


def decide(
    result: Mapping[str, Mapping[str, Sequence[Score]]],
    groups: Mapping[str, str],
    fails: Mapping[str, int] | None = None,
) -> Decision:
    a4, a0 = result.get("A4", {}), result.get("A0", {})
    names = sorted(set(a4) & set(a0))
    if fails is None:
        fails = {
            arm: sum(s.failed for v in result.get(arm, {}).values() for s in v)
            for arm in ("A0", "A4")
        }
    if any(f > MAX_FAILED for f in fails.values()) or not names:
        return Decision("нет вывода", [f"упавших вызовов: {fails}"], {})
    complete = all(len(a4[n]) == REPEATS and len(a0[n]) == REPEATS for n in names)
    if not complete or len(names) != len(groups):
        return Decision("нет вывода", ["не все вызовы сделаны (лимит или остановка)"], {})
    # a document with no defect left in the count says nothing about recall (protocol, 4.4)
    counted = [n for n in names if all(s.eligible for s in a4[n])]
    if not counted:
        return Decision("нет вывода", ["ни одного дефекта в зачёте"], {})
    rec4 = doc_means({n: a4[n] for n in counted}, "recall")
    rec0 = doc_means({n: a0[n] for n in counted}, "recall")
    ext4, ext0 = doc_means(a4, "extra_rate"), doc_means(a0, "extra_rate")
    diff = [rec4[n] - rec0[n] for n in counted]
    ediff = [ext4[n] - ext0[n] for n in names]
    noise = 2 * statistics.stdev(diff) / len(diff) ** 0.5 if len(diff) > 1 else 0.0
    enoise = 2 * statistics.stdev(ediff) / len(ediff) ** 0.5 if len(ediff) > 1 else 0.0
    by_group: dict[str, list[float]] = {}
    for n, d in zip(counted, diff, strict=True):
        by_group.setdefault(groups[n], []).append(d)
    numbers = {
        "recall_A4": statistics.fmean(rec4.values()),
        "recall_A0": statistics.fmean(rec0.values()),
        "extra_A4": statistics.fmean(ext4.values()),
        "extra_A0": statistics.fmean(ext0.values()),
        "gain": statistics.fmean(diff),
        "noise": noise,
        "extra_gain": statistics.fmean(ediff),
        "extra_noise": enoise,
    }
    reasons = []
    found_ok = numbers["recall_A4"] >= THRESHOLD_FOUND
    extra_ok = numbers["extra_A4"] <= THRESHOLD_EXTRA
    if not found_ok:
        reasons.append(f"найдено {numbers['recall_A4']:.0%} < {THRESHOLD_FOUND:.0%}")
    if not extra_ok:
        reasons.append(f"лишних {numbers['extra_A4']:.0%} > {THRESHOLD_EXTRA:.0%}")
    if not (found_ok and extra_ok):
        return Decision("нет", reasons, numbers)
    better = (
        numbers["gain"] >= max(MIN_GAIN, noise)
        and all(statistics.fmean(v) > 0 for v in by_group.values())
        and numbers["extra_gain"] <= max(EXTRA_SLACK, enoise)
    )
    if better:
        return Decision("да", [], numbers)
    reasons.append(
        f"A4 − A0 по найденному {numbers['gain']:+.1%} "
        f"(нужно ≥ {max(MIN_GAIN, noise):.1%} и > 0 в каждой группе), "
        f"по лишним {numbers['extra_gain']:+.1%} (допуск {max(EXTRA_SLACK, enoise):.1%})"
    )
    return Decision("годится, независимость не доказана", reasons, numbers)


def descriptive(rows: Sequence[Mapping[str, Any]], out: Path) -> list[str]:
    """Protocol 4.7, no decision: found by type over repeats, found in any repeat, filter, speed."""
    key = read_key(out)
    variants = {n: load_doc(out / n / "variant", n) for n in key}
    originals = {n: load_doc(out / n / "original", n) for n in key}
    baseline = {
        n: [
            x
            for r in rows
            if r["doc"] == n and r["kind"] == "original" and r["remarks"] is not None
            for x in r["remarks"]
            if x["type"] != "other"
        ]
        for n in key
    }
    pool = {n: eligible(key[n], baseline[n]) for n in key}
    total = sum(len(v) for v in pool.values())
    by_type = {t: sum(d.type == t for v in pool.values() for d in v) for t in DEFECT_TYPES}
    lines = [
        "",
        "## Описательно (раздел 4.7, без решения)",
        "",
        f"В зачёте после исключений (видны CI, уже названы на оригинале): {total} — "
        + ", ".join(f"{t} {c}" for t, c in by_type.items()),
        "",
        "| Ячейка | " + " | ".join(DEFECT_TYPES) + " | Найдено хоть в одном повторе |",
        "|---|" + "---|" * (len(DEFECT_TYPES) + 1),
    ]
    for cell in ("A0", "A0+filter", "A4-raw", "A4"):
        arm, filtered = cell[:2], cell in ("A0+filter", "A4")
        hit: dict[str, int] = dict.fromkeys(DEFECT_TYPES, 0)
        seen: dict[str, int] = dict.fromkeys(DEFECT_TYPES, 0)
        ever: set[str] = set()
        for r in rows:
            if r["kind"] != "variant" or r["arm"] != arm or r["remarks"] is None:
                continue
            name = r["doc"]
            remarks = accepted(r["remarks"], variants[name]) if filtered else r["remarks"]
            texts = {t["id"]: t["text"] for t in originals[name].turns}
            found: set[str] = set()
            for x in remarks:
                d = next(
                    (
                        d
                        for d in pool[name]
                        if d.id not in found and hits(x, d, texts.get(d.location[0], ""))
                    ),
                    None,
                )
                if d is not None:
                    found.add(d.id)
            for d in pool[name]:
                seen[d.type] += 1
                hit[d.type] += d.id in found
            ever |= found
        cols = [f"{hit[t]}/{seen[t]}" for t in DEFECT_TYPES]
        lines.append(f"| {cell} | " + " | ".join(cols) + f" | {len(ever)}/{total} |")
    lines += [
        "",
        "| Плечо | Замечаний | Принял фильтр | Вход, токенов на вызов | Выход | Секунд на вызов |",
    ]
    lines.append("|---|---|---|---|---|---|")
    for arm in ARMS:
        mine = [r for r in rows if r["arm"] == arm and r["remarks"] is not None]
        if not mine:
            continue
        said = sum(len(r["remarks"]) for r in mine)
        kept = sum(
            len(
                accepted(
                    r["remarks"], (variants if r["kind"] == "variant" else originals)[r["doc"]]
                )
            )
            for r in mine
        )
        n = len(mine)
        lines.append(
            f"| {arm} | {said} | {kept} | {sum(r['input_tokens'] for r in mine) // n} "
            f"| {sum(r['output_tokens'] for r in mine) // n} "
            f"| {sum(r['latency_ms'] for r in mine) / n / 1000:.1f} |"
        )
    return lines


def summary_markdown(rows: Sequence[Mapping[str, Any]], out: Path, name: str) -> str:
    key = read_key(out)
    result = cells(rows, out)
    groups = {n: group_of(n) for n in key}
    decision = decide(result, groups, failed_calls(rows))
    lines = [
        f"# R4: независимый проверяющий смысла — {name}",
        "",
        "Протокол: `evals/validity/semcheck-protocol.md`. Решение посчитано кодом "
        "(`semcheck.summary_markdown`).",
        "",
        f"**Итог по правилу: {decision.outcome}.** " + "; ".join(decision.reasons),
        "",
        "| Ячейка | Найдено (среднее по документам) | Лишних | Не дефект (пессимистично) | Упало |",
        "|---|---|---|---|---|",
    ]
    for cell in ("A0", "A0+filter", "A4-raw", "A4"):
        scores = result.get(cell, {})
        if not scores:
            continue
        rec = statistics.fmean(doc_means(scores, "recall").values())
        ext = statistics.fmean(doc_means(scores, "extra_rate").values())
        nd = statistics.fmean(doc_means(scores, "not_defect_rate").values())
        failed = sum(s.failed for v in scores.values() for s in v)
        lines.append(f"| {cell} | {rec:.1%} | {ext:.1%} | {nd:.1%} | {failed} |")
    lines += ["", "| Тип дефекта | Всего | Видны проверкам CI | Не видны CI |", "|---|---|---|---|"]
    for t in DEFECT_TYPES:
        all_t = [d for v in key.values() for d in v if d.type == t]
        lines.append(
            f"| {t} | {len(all_t)} | {sum(d.ci_visible for d in all_t)} "
            f"| {sum(not d.ci_visible for d in all_t)} |"
        )
    lines += descriptive(rows, out)
    cost = {a: sum(float(r["cost_usd"]) for r in rows if r["arm"] == a) for a in ARMS}
    lines += ["", "Цена по журналу: " + ", ".join(f"{a} ${c:.4f}" for a, c in cost.items())]
    if decision.numbers:
        lines += [
            "",
            "Числа правила: " + ", ".join(f"{k} {v:+.3f}" for k, v in decision.numbers.items()),
        ]
    return "\n".join(lines) + "\n"


def write_results(rows: Sequence[Mapping[str, Any]], out: Path, path: Path) -> None:
    """One row per call and cell: what the report needs to be recomputed."""
    key = read_key(out)
    result = cells(rows, out)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "cell",
                "doc",
                "repeat",
                "eligible",
                "found",
                "remarks",
                "extra",
                "not_defect",
                "failed",
            ]
        )
        for cell, docs in sorted(result.items()):
            for doc, scores in sorted(docs.items()):
                for i, s in enumerate(scores, 1):
                    w.writerow(
                        [
                            cell,
                            doc,
                            i,
                            s.eligible,
                            s.found,
                            s.remarks,
                            s.extra,
                            s.not_defect,
                            s.failed,
                        ]
                    )
    _ = key


# --- estimate (no LLM calls) ----------------------------------------------------------------

PRICES_RUB = {  # per 1M tokens, roles.yaml (polza.ai 2026-12-24)
    "A0": (8.66, 17.32),
    "A4": (9.90, 43.31),
}
BILLED = {"A0": 1.0, "A4": 2.0}  # the bill of a response to the list price (token audit 29.12)
KEY_TO_LOG = 1.8  # the key charged this much more than the log in R1–R3 (30.12)
OUTPUT_TOKENS = 3000  # 25 remarks with quotes; Qwen may reason on some upstreams


def estimate(out: Path) -> dict[str, float]:
    key = read_key(out)
    total: dict[str, float] = {a: 0.0 for a in ARMS}
    chars = []
    for name in key:
        for kind in KINDS:
            text = package(load_doc(out / name / kind, name), order_seed=1).text
            chars.append(len(text))
            tokens = len(text) / CHARS_PER_TOKEN
            for arm, (inp, outp) in PRICES_RUB.items():
                rub = (tokens * inp + OUTPUT_TOKENS * outp) / 1e6
                total[arm] += rub * BILLED[arm] * REPEATS
    log_rub = sum(total.values())
    return {
        "calls": len(chars) * len(ARMS) * REPEATS,
        "chars_min": min(chars),
        "chars_max": max(chars),
        "A0_rub_log": total["A0"],
        "A4_rub_log": total["A4"],
        "log_rub": log_rub,
        "key_rub": log_rub * KEY_TO_LOG,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m reqgraph_evals.semcheck")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare", help="документы с дефектами и ключ (без LLM)")
    p.add_argument("--m2", type=Path, required=True, help="папка M2 замера T-322 «после»")
    p.add_argument("--out", type=Path, required=True)
    e = sub.add_parser("estimate", help="размер пакетов и цена (без LLM)")
    e.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("run", help="платные вызовы по протоколу")
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--max-usd", type=float, required=True)
    r.add_argument("--name", required=True)
    s = sub.add_parser("report", help="решение по правилу из файла прогресса")
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--name", required=True)
    s.add_argument("--reports", type=Path, default=Path("evals/reports"))
    args = parser.parse_args(argv)
    if args.cmd == "prepare":
        key = asyncio.run(prepare(sources_of(args.m2), args.out))
        for name, defects in key.items():
            visible = sum(d.ci_visible for d in defects)
            print(f"{name}: дефектов {len(defects)}, видны CI {visible}")
        return 0
    if args.cmd == "estimate":
        print(json.dumps(estimate(args.out), ensure_ascii=False, indent=1))
        return 0
    progress = args.out / f"semcheck-{args.name}.progress.jsonl"
    if args.cmd == "run":
        asyncio.run(run(args.out, max_usd=args.max_usd, progress=progress))
        return 0
    rows = list(read_progress(progress).values())
    md = summary_markdown(rows, args.out, args.name)
    (args.reports / f"semcheck-{args.name}.md").write_text(md, encoding="utf-8")
    write_results(rows, args.out, args.reports / f"semcheck-{args.name}.csv")
    sys.stdout.write(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
