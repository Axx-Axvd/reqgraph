"""The Bank of Russia's dollar rate for `rub_per_usd` in roles.yaml (set before a matrix: Polza.ai
bills in roubles, `--max-usd` and the results keep dollars).

The rate comes from the bank's daily XML (www.cbr.ru/scripts/XML_daily.asp). The host may be closed
in a cloud session: then the rate is passed by hand (`--rate`) from the bank's site."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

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
