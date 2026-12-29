"""The Bank of Russia rate for rub_per_usd (before the S6 matrix): parsed offline."""

from datetime import date
from pathlib import Path

import pytest
from reqgraph.llm.config import load_roles
from reqgraph_evals import cbr

XML = """<?xml version="1.0" encoding="windows-1251"?>
<ValCurs Date="24.01.2027" name="Foreign Currency Market">
<Valute ID="R01035"><NumCode>826</NumCode><CharCode>GBP</CharCode><Nominal>1</Nominal>
<Name>Фунт</Name><Value>120,1000</Value></Valute>
<Valute ID="R01235"><NumCode>840</NumCode><CharCode>USD</CharCode><Nominal>1</Nominal>
<Name>Доллар США</Name><Value>93,4567</Value></Valute>
<Valute ID="R01820"><NumCode>392</NumCode><CharCode>JPY</CharCode><Nominal>100</Nominal>
<Name>Иен</Name><Value>61,2000</Value></Valute>
</ValCurs>""".encode("windows-1251")


def test_the_dollar_rate_and_its_date_are_read_from_the_daily_xml() -> None:
    assert cbr.parse_usd(XML) == (93.4567, date(2027, 1, 24))


def test_no_dollar_in_the_xml_is_an_error() -> None:
    xml = XML.replace(b"<CharCode>USD</CharCode>", b"<CharCode>XXX</CharCode>")
    with pytest.raises(ValueError, match="USD"):
        cbr.parse_usd(xml)


def test_the_rate_replaces_only_the_rub_per_usd_line(tmp_path: Path) -> None:
    from reqgraph.llm.config import ROLES_YAML

    roles = tmp_path / "roles.yaml"
    roles.write_bytes(ROLES_YAML.read_bytes())
    before = roles.read_text(encoding="utf-8").splitlines()
    old = cbr.write_rate(roles, 93.4567, date(2027, 1, 24))
    after = roles.read_text(encoding="utf-8").splitlines()
    assert old.startswith("rub_per_usd:")
    changed = [(a, b) for a, b in zip(before, after, strict=True) if a != b]
    assert changed == [(old, "rub_per_usd: 93.4567  # курс ЦБ на 2027-01-24")]
    assert load_roles(roles).rub_per_usd == pytest.approx(93.4567)
    assert b"\r\n" not in roles.read_bytes()


def test_a_rate_of_zero_is_refused(tmp_path: Path) -> None:
    roles = tmp_path / "roles.yaml"
    roles.write_text("rub_per_usd: 80\n", encoding="utf-8")
    with pytest.raises(ValueError):
        cbr.write_rate(roles, 0, date(2027, 1, 24))
