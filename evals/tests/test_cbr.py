"""The Bank of Russia rate for rub_per_usd (before the S6 matrix): parsed offline."""

from collections.abc import Callable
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


@pytest.fixture
def clean_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    """`cbr.apply` sets the env and drops the router's config: both are restored after the test."""
    from reqgraph.llm import router

    monkeypatch.setenv(cbr.ENV, "1")
    monkeypatch.delenv(cbr.ENV)
    monkeypatch.setattr(router, "_CONFIG", None)


def bank(value: float, on: date) -> Callable[[date | None], tuple[float, date]]:
    return lambda _day: (value, on)


def closed(_day: date | None) -> tuple[float, date]:
    raise OSError("403 Forbidden")


def test_the_final_matrix_takes_the_bank_rate_of_the_day() -> None:
    rate = cbr.launch_rate(
        None, day=None, final=True, roles_rate=80, fetch=bank(93.4567, date(2027, 1, 24))
    )
    assert rate == cbr.Rate(93.4567, "cbr", "2027-01-24")
    assert rate.label() == "ЦБ 2027-01-24"
    assert rate.line(43.75) == (
        "Курс: 93.4567 ₽ за $1 (курс ЦБ на 2027-01-24); лимит $43.75 ≈ 4 089 ₽"
    )


def test_other_launches_keep_the_roles_yaml_rate_by_default() -> None:
    rate = cbr.launch_rate(None, day=None, final=False, roles_rate=80, fetch=closed)
    assert rate == cbr.Rate(80, "roles.yaml") and rate.label() == "roles.yaml"


def test_the_final_matrix_refuses_the_roles_yaml_rate() -> None:
    with pytest.raises(ValueError, match="по курсу ЦБ"):
        cbr.launch_rate("roles", day=None, final=True, roles_rate=80)


def test_a_closed_bank_site_names_the_hand_way() -> None:
    with pytest.raises(ValueError, match="--rate-date"):
        cbr.launch_rate("cbr", day=None, final=True, roles_rate=80, fetch=closed)


def test_a_rate_by_hand_needs_its_day() -> None:
    hand = cbr.launch_rate("93,45", day=date(2027, 1, 24), final=True, roles_rate=80)
    assert hand == cbr.Rate(93.45, "manual", "2027-01-24")
    with pytest.raises(ValueError, match="--rate-date"):
        cbr.launch_rate("93.45", day=None, final=True, roles_rate=80)
    with pytest.raises(ValueError, match="больше нуля"):
        cbr.launch_rate("0", day=date(2027, 1, 24), final=True, roles_rate=80)
    with pytest.raises(ValueError, match="cbr, roles или число"):
        cbr.launch_rate("usd", day=None, final=True, roles_rate=80)


@pytest.mark.usefixtures("clean_rate")
def test_a_resumed_launch_keeps_the_rate_it_started_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from reqgraph.llm import router
    from reqgraph_evals.cli import _launch_rate

    progress = tmp_path / "results-2027-01-24-polza-final.progress.jsonl"
    progress.write_text("", encoding="utf-8")
    monkeypatch.setattr(cbr, "fetch_usd", bank(93.4567, date(2027, 1, 24)))
    first = _launch_rate("cbr", None, final=True, progress=progress, resume=None)
    kept = tmp_path / "results-2027-01-24-polza-final.rate.json"
    assert cbr.load(kept) == first
    assert router._config().rub_per_usd == pytest.approx(93.4567)  # roles.yaml says 80

    monkeypatch.setattr(cbr, "fetch_usd", bank(99.0, date(2027, 1, 25)))
    again = _launch_rate(None, None, final=True, progress=progress, resume=progress)
    assert again == first


@pytest.mark.usefixtures("clean_rate")
def test_the_matrix_stops_before_any_run_on_a_bad_rate() -> None:
    from reqgraph_evals.cli import app
    from typer.testing import CliRunner

    args = ["matrix", "--profile", "free", "--scenarios", "dev-01", "--out", "/nonexistent"]
    bad = CliRunner().invoke(app, [*args, "--rub-per-usd", "93.45"])
    assert bad.exit_code == 2 and "--rate-date" in bad.output
