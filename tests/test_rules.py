from dataclasses import replace
from datetime import date

import pytest

from investment.models import Financials, YearData
from investment.rules import DEFAULT_PENALTIES, describe_signal, disqualify, warning_signals

AS_OF = date(2026, 12, 26)
EOK = 100_000_000
Y = YearData(2025, assets=1000 * EOK, liabilities=400 * EOK, equity=600 * EOK,
             equity_controlling=600 * EOK, capital_stock=100 * EOK, current_assets=500 * EOK,
             current_liabilities=250 * EOK, receivables=100 * EOK, revenue=800 * EOK,
             cogs=500 * EOK, operating_income=80 * EOK, pretax_income_continuing=70 * EOK,
             net_income_controlling=50 * EOK, operating_cash_flow=60 * EOK)
GOOD = Financials("c", [Y, replace(Y, year=2024), replace(Y, year=2023)],
                  separate_operating_income=[1, 1, 1], revenue_9m=600 * EOK, audit_opinion="적정의견")


def fin(year0=None, **changes):
    f = replace(GOOD, **changes)
    return replace(f, years=[replace(f.years[0], **year0), *f.years[1:]]) if year0 else f


def test_good_company_passes_without_signals():
    assert disqualify(GOOD, "KOSPI") is None
    assert warning_signals(GOOD, AS_OF) == []


@pytest.mark.parametrize("equity,excluded", [(50 * EOK, True), (51 * EOK, False), (-EOK, True)])
def test_capital_impairment(equity, excluded):
    got = disqualify(fin({"equity_controlling": equity, "equity": equity}), "KOSPI")
    assert (got is not None and got[0] == "excluded") == excluded


def test_half_year_full_impairment():
    assert disqualify(fin(half_equity=0, half_capital_stock=EOK), "KOSPI")[0] == "excluded"


def test_kosdaq_pretax_loss_twice_in_three_years():
    loss = replace(Y, pretax_income_continuing=-301 * EOK)
    f = replace(GOOD, years=[loss, replace(loss, year=2024), replace(Y, year=2023)])
    assert disqualify(f, "KOSDAQ")[0] == "excluded"
    assert disqualify(f, "KOSPI") is None
    half = replace(Y, pretax_income_continuing=-300 * EOK)  # 정확히 50%는 초과가 아니다
    assert disqualify(replace(GOOD, years=[half, half, half]), "KOSDAQ") is None


@pytest.mark.parametrize("market,year,revenue,excluded", [
    ("KOSPI", 2026, 50, False), ("KOSPI", 2026, 49, True), ("KOSPI", 2027, 99, True),
    ("KOSDAQ", 2026, 30, False), ("KOSDAQ", 2026, 29, True), ("KOSDAQ", 2027, 49, True)])
def test_revenue_threshold(market, year, revenue, excluded):
    got = disqualify(fin({"year": year, "revenue": revenue * EOK}), market)
    assert (got is not None) == excluded


def test_large_market_cap_exempts_revenue_rule():
    f = fin({"revenue": EOK})
    assert disqualify(f, "KOSPI", 1000 * EOK) is None
    assert disqualify(f, "KOSDAQ", 600 * EOK) is None
    assert disqualify(f, "KOSDAQ", 599 * EOK) is not None


def test_audit_opinion():
    assert disqualify(fin(audit_opinion="한정"), "KOSPI")[0] == "excluded"
    assert disqualify(fin(audit_opinion="적정"), "KOSPI") is None


def test_missing_core_value_is_unavailable():
    assert disqualify(fin({"operating_cash_flow": None}), "KOSPI")[0] == "unavailable"
    assert disqualify(fin(audit_opinion=None), "KOSPI")[0] == "unavailable"
    assert disqualify(Financials("c", []), "KOSPI")[0] == "unavailable"


def signals(f):
    return warning_signals(f, AS_OF)


def test_each_signal_boundary():
    assert signals(fin(separate_operating_income=[-1, -1, -1])) == ["op_loss_3y"]
    assert signals(fin(separate_operating_income=[-1, -1, 0])) == []
    assert signals(fin({"operating_cash_flow": -1})) == ["profit_negative_cfo"]
    assert signals(fin(going_concern=True)) == ["going_concern"]
    assert signals(fin({"current_assets": 249 * EOK})) == ["current_ratio_low"]
    assert signals(fin({"current_assets": 250 * EOK})) == []
    two = [date(2024, 1, 1), date(2025, 1, 1)]
    assert signals(fin(rights_issue_dates=two)) == ["rights_issues"]
    assert signals(fin(rights_issue_dates=[date(2020, 1, 1), date(2025, 1, 1)])) == []
    assert signals(fin(owner_change_dates=two)) == ["owner_changes"]
    assert signals(fin({"revenue": 700 * EOK, "cogs": 1, "receivables": 101 * EOK},
                       revenue_9m=600 * EOK)) == ["receivables_up"]
    assert signals(fin({"cogs": 760 * EOK})) == ["cogs_high"]
    assert signals(fin({"cogs": 759 * EOK})) == []
    assert signals(fin(revenue_9m=533 * EOK)) == ["q4_spike"]  # 4분기 267 >= 1.5 * 177.7
    assert signals(fin(revenue_9m=534 * EOK)) == []


def test_none_values_raise_no_signal_error():
    f = Financials("c", [YearData(2025), YearData(2024)])
    assert warning_signals(f, AS_OF) == []
    assert warning_signals(Financials("c", []), AS_OF) == []


def test_every_signal_has_default_penalty():
    assert set(DEFAULT_PENALTIES) == {
        "op_loss_3y", "profit_negative_cfo", "going_concern", "current_ratio_low", "rights_issues",
        "owner_changes", "receivables_up", "cogs_high", "q4_spike"}
    assert set(DEFAULT_PENALTIES.values()) == {50}


@pytest.mark.parametrize("changes", [
    {"equity": -EOK, "equity_controlling": 600 * EOK},
    {"equity_controlling": -EOK, "capital_stock": 0}])
def test_any_non_positive_equity_excluded(changes):
    assert disqualify(fin(changes), "KOSPI")[0] == "excluded"


def test_reasons_carry_figures():
    _, reasons = disqualify(fin({"equity_controlling": 40 * EOK}), "KOSPI")
    assert "60.0%" in reasons[0]
    assert "49%" not in describe_signal("cogs_high", GOOD)
    assert "95.0%" in describe_signal("cogs_high", fin({"cogs": 760 * EOK}))
    for signal in DEFAULT_PENALTIES:
        assert describe_signal(signal, GOOD) != signal


def test_foreign_currency_is_unavailable():
    status, reasons = disqualify(fin(currency="USD"), "KOSPI")
    assert status == "unavailable" and "USD" in reasons[0]


def test_latest_balance_decides_impairment_and_current_ratio():
    bad = replace(Y, year=2026, equity=40 * EOK, equity_controlling=40 * EOK)
    assert disqualify(fin(latest=bad), "KOSPI")[0] == "excluded"
    weak = replace(Y, year=2026, current_assets=100 * EOK)
    assert warning_signals(fin(latest=weak), AS_OF) == ["current_ratio_low"]
    assert "40.0%" in describe_signal("current_ratio_low", fin(latest=weak))
