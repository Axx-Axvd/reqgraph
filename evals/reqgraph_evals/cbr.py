"""The Bank of Russia's dollar rate for `rub_per_usd` in roles.yaml (set before a matrix: Polza.ai
bills in roubles, `--max-usd` and the results keep dollars).

The rate comes from the bank's daily XML (www.cbr.ru/scripts/XML_daily.asp). `matrix` takes it at
the start of a launch (`launch_rate`) and keeps it beside the launch's progress file, so a resumed
launch counts by the same rate; roles.yaml stays frozen (T-601). The host may be closed in a cloud
session: then the rate is passed by hand (`--rub-per-usd <курс> --rate-date`) from the bank's
site."""

from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Literal

URL = "https://www.cbr.ru/scripts/XML_daily.asp"
LINE = re.compile(r"^rub_per_usd:.*$", re.MULTILINE)


def parse_usd(xml: bytes) -> tuple[float, date]:
    """The rouble price of one dollar and the rate's date from the daily XML (windows-1251)."""
    root = ET.fromstring(xml)
    day, month, year = (int(p) for p in root.attrib["Date"].split("."))
    for valute in root.iter("Valute"):
        if valute.findtext("CharCode") == "USD":
            value = float((valute.findtext("Value") or "").replace(",", "."))
            nominal = int(valute.findtext("Nominal") or "1")
            return round(value / nominal, 4), date(year, month, day)
    raise ValueError("в курсах ЦБ нет USD")


def fetch_usd(on: date | None = None) -> tuple[float, date]:
    """The rate set for `on` (today by default); needs www.cbr.ru."""
    import httpx

    params = {} if on is None else {"date_req": on.strftime("%d/%m/%Y")}
    response = httpx.get(URL, params=params, timeout=30, follow_redirects=True)
    response.raise_for_status()
    return parse_usd(response.content)


def write_rate(roles: Path, rate: float, on: date) -> str:
    """Replace the `rub_per_usd` line of roles.yaml; the previous line is returned."""
    if rate <= 0:
        raise ValueError(f"курс {rate}: должен быть больше нуля")
    text = roles.read_text(encoding="utf-8")
    found = LINE.search(text)
    if found is None:
        raise ValueError(f"{roles}: нет строки rub_per_usd")
    line = f"rub_per_usd: {rate:g}  # курс ЦБ на {on.isoformat()}"
    new = text[: found.start()] + line + text[found.end() :]
    roles.write_text(new, encoding="utf-8", newline="\n")
    return found.group(0)


ENV = "REQGRAPH_RUB_PER_USD"  # read by reqgraph.llm.config.load_roles
Source = Literal["cbr", "manual", "roles.yaml"]
SOURCE_NAMES = {"cbr": "курс ЦБ", "manual": "курс ЦБ вручную", "roles.yaml": "roles.yaml"}


@dataclass(frozen=True)
class Rate:
    """The rate a launch counts roubles by, where it came from and the day the bank set it."""

    rub_per_usd: float
    source: Source
    day: str = ""  # ISO date; empty for the roles.yaml value

    def label(self) -> str:
        """`ЦБ 2027-01-24` for results.csv: the source and the day."""
        return {"cbr": "ЦБ", "manual": "ЦБ вручную", "roles.yaml": "roles.yaml"}[self.source] + (
            f" {self.day}" if self.day else ""
        )

    def line(self, max_usd: float) -> str:
        on = f" на {self.day}" if self.day else ""
        return (
            f"Курс: {self.rub_per_usd:g} ₽ за $1 ({SOURCE_NAMES[self.source]}{on}); "
            f"лимит ${max_usd:g} ≈ {max_usd * self.rub_per_usd:,.0f} ₽".replace(",", " ")
        )


def sidecar(progress: Path) -> Path:
    """`results-….rate.json` beside `results-….progress.jsonl`."""
    return progress.with_name(progress.name.removesuffix(".progress.jsonl") + ".rate.json")


def save(rate: Rate, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(rate), ensure_ascii=False) + "\n", encoding="utf-8")


def load(path: Path) -> Rate:
    data = json.loads(path.read_text(encoding="utf-8"))
    return Rate(float(data["rub_per_usd"]), data["source"], data.get("day", ""))


def launch_rate(
    choice: str | None,
    *,
    day: date | None,
    final: bool,
    roles_rate: float | None,
    fetch: Callable[[date | None], tuple[float, date]] | None = None,
) -> Rate:
    """The rate of a new launch. `choice`: `cbr` — the bank's rate of the day (the default of the
    final matrix), `roles` — the value of roles.yaml (the default otherwise), a number — the
    bank's rate typed by hand, with `day`. The final matrix counts only by the bank's rate."""
    choice = (choice or ("cbr" if final else "roles")).strip().lower()
    if choice == "roles":
        if final:
            raise ValueError(
                "--rub-per-usd roles: финальная матрица считает по курсу ЦБ на день запуска "
                "(cbr или курс вручную с --rate-date)"
            )
        if roles_rate is None:
            raise ValueError("--rub-per-usd roles: в roles.yaml нет rub_per_usd")
        return Rate(roles_rate, "roles.yaml")
    if choice == "cbr":
        try:
            value, on = (fetch or fetch_usd)(day)
        except Exception as exc:  # the host closed, a timeout, a page without USD
            raise ValueError(
                f"курс ЦБ не получен ({type(exc).__name__}: {exc}). Откройте доступ к "
                "www.cbr.ru или передайте курс вручную: --rub-per-usd <курс> --rate-date "
                "<ГГГГ-ММ-ДД>"
            ) from exc
        return Rate(value, "cbr", on.isoformat())
    try:
        value = float(choice.replace(",", "."))
    except ValueError:
        raise ValueError(
            f"--rub-per-usd {choice}: нужно cbr, roles или число (курс ЦБ вручную)"
        ) from None
    if value <= 0:
        raise ValueError(f"--rub-per-usd {choice}: курс должен быть больше нуля")
    if day is None:
        raise ValueError("--rub-per-usd <курс>: укажите и --rate-date — день курса ЦБ")
    return Rate(round(value, 4), "manual", day.isoformat())


def apply(rate: Rate) -> None:
    """Every later roles.yaml read in this process counts by `rate` (the file is not changed)."""
    from reqgraph.llm import router

    os.environ[ENV] = repr(rate.rub_per_usd)
    router._CONFIG = None  # read again with the rate
