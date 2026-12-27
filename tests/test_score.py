from dataclasses import replace
from datetime import date

import pytest

from investment.models import Candidate, Financials, Stock, YearData
from investment.score import (f_score, percentiles, roe_series, roe_expected, score, srim_points,
                              srim_value, z_score)

AS_OF = date(2026, 12, 26)
Y = YearData(2025, assets=1000, liabilities=500, equity=500, equity_controlling=500,
             capital_stock=100, current_assets=400, current_liabilities=200,
             noncurrent_liabilities=300, retained_earnings=300, receivables=100, revenue=800,
             cogs=500, operating_income=100, interest_expense=10, pretax_income_continuing=90,
             net_income_controlling=50, operating_cash_flow=60)


def fin(*net_incomes, **changes):
    """[0]이 최신. 지배자본은 4개년 모두 1000."""
    years = [replace(Y, year=2025 - i, equity_controlling=1000, equity=1000, net_income_controlling=n)
             for i, n in enumerate([*net_incomes, 0][:4])]
    return Financials("c", years, audit_opinion="적정의견", **changes)


def test_z_score():
    y = replace(Y, current_assets=400, current_liabilities=200, retained_earnings=300,
                operating_income=100, equity=500, liabilities=500)
    assert z_score(y) == pytest.approx(6.56 * .2 + 3.26 * .3 + 6.72 * .1 + 1.05)
    assert z_score(replace(y, retained_earnings=None)) is None


def test_f_score_counts_improvements():
    prev = replace(Y, year=2024, net_income_controlling=30, noncurrent_liabilities=400,
                   current_assets=300, cogs=600, revenue=700)
    assert f_score(Financials("c", [Y, prev])) == 9
    issued = Financials("c", [Y, prev], rights_issue_dates=[date(2025, 5, 1)])
    assert f_score(issued) == 8
    assert f_score(Financials("c", [YearData(2025)])) == 0


def test_roe_weights_recent_years_more_even_in_a_trend():
    assert roe_expected(roe_series(fin(150, 100, 50))) == pytest.approx((3 * .15 + 2 * .1 + .05) / 6)


def test_roe_uses_up_to_seven_years():
    y = replace(Y, equity_controlling=1000, equity=1000)
    f = Financials("c", [replace(y, year=2025 - i, net_income_controlling=10 * (i + 1)) for i in range(9)])
    assert roe_series(f) == pytest.approx([.01, .02, .03, .04, .05, .06, .07])
    assert roe_expected(roe_series(f)) == pytest.approx(sum((8 - i) * i / 100 for i in range(1, 8)) / 28)


def test_new_money_counts_at_face_without_excess_return_or_loss():
    for net in (150, 50):  # 할인율 10%보다 높거나 낮아도
        f = fin(net, net, net)
        raised = replace(f, latest=replace(Y, year=2026, equity=3000, equity_controlling=3000,
                                           retained_earnings=300))
        assert srim_value(raised, 0.1) - srim_value(f, 0.1) == pytest.approx(2000)


def test_retained_profit_growth_earns_the_same_excess_return():
    f = fin(150, 150, 150)
    grown = replace(f, latest=replace(Y, year=2026, equity=2000, equity_controlling=2000,
                                      retained_earnings=1300))
    assert srim_value(grown, 0.1) == pytest.approx(2 * srim_value(f, 0.1))


def test_money_raised_during_last_fiscal_year_is_also_new():
    f = fin(150, 150, 150)
    years = [replace(f.years[0], equity=3000, equity_controlling=3000), *f.years[1:]]
    value = srim_value(replace(f, years=years), 0.1)
    assert value == pytest.approx(3000 + 1000 * (roe_expected(roe_series(replace(f, years=years))) - .1) * .8 / .3)


def test_srim_value():
    assert srim_value(fin(150, 150, 150), rate=0.10) == pytest.approx(1000 + 50 * 0.8 / 0.30)
    assert srim_value(Financials("c", [YearData(2025)]), rate=0.1) is None


@pytest.mark.parametrize("cap,value,points", [
    (50, 100, 1), (100, 100, 1), (150, 100, .5), (200, 100, 0), (10, -5, 0), (10, None, 0)])
def test_srim_points(cap, value, points):
    assert srim_points(cap, value) == pytest.approx(points)


def test_percentiles_none_is_worst():
    p = percentiles({"a": 1.0, "b": 2.0, "c": None}, higher_is_better=True)
    assert p == {"a": 0.5, "b": 1.0, "c": 0.0}
    assert percentiles({"a": 1.0, "b": 2.0}, higher_is_better=False) == {"a": 1.0, "b": 0.5}


def test_single_member_group():
    assert percentiles({"a": 5.0}, True) == {"a": 1.0}


def candidate(code, f, sector="26", market="KOSPI", cap=10**11):
    return Candidate(Stock(code, code, market, 1000, cap, False, False, False, "0"), sector, f, 0)


def test_zero_interest_and_zero_revenue_do_not_divide_by_zero():
    f = Financials("c", [replace(Y, interest_expense=0, revenue=0, current_liabilities=0, assets=0,
                                 equity=0, equity_controlling=0, liabilities=0, operating_income=0)],
                   issued_shares=0)
    [r] = score([candidate("1", f)], rate=0.1, as_of=AS_OF)
    assert 0 <= r.score <= 1000


def test_penalty_capped_at_300():
    f = fin(150, 150, 150, going_concern=True)
    penalties = {"going_concern": 5000}
    [r] = score([candidate("1", f)], rate=0.1, as_of=AS_OF, penalties=penalties)
    [clean] = score([candidate("1", replace(f, going_concern=False))], rate=0.1, as_of=AS_OF)
    assert clean.score - r.score == 300
    assert any("계속기업" in reason for reason in r.reasons)
    assert (r.fiscal_year, r.metrics["debt"]) == (2025, 0.5)


def test_results_sorted_and_areas_sum():
    good = candidate("good", fin(150, 150, 150))
    bad = candidate("bad", replace(fin(-10, -10, -10), going_concern=True), cap=10**13)
    results = score([bad, good], rate=0.1, as_of=AS_OF)
    assert [r.code for r in results] == ["good", "bad"]
    for r in results:
        assert 0 <= r.score <= 1000 and r.status == "scored"
        assert set(r.areas) == {"safety_z", "safety_ratios", "profit_f", "profit_stability",
                                "price_srim", "price_multiples"}


def test_missing_market_cap_gets_no_price_credit():
    no_cap = candidate("x", fin(150, 150, 150), cap=None)
    [r] = score([no_cap], rate=0.1, as_of=AS_OF)
    assert r.areas["price_srim"] == 0 and r.areas["price_multiples"] == 0


def test_latest_balance_used_for_ratios_and_book_value():
    f = fin(50, 50, 50)
    later = replace(f, latest=replace(Y, year=2026, liabilities=2000, equity=1000, equity_controlling=2000))
    item = Candidate(Stock("000010", "가", "KOSPI", 1, 1000, False, False, False, "0"), "26", later, 0)
    got = score([item], 0.1, AS_OF)[0].metrics
    assert got["debt"] == 2.0 and got["pbr"] == 0.5
    assert srim_value(later, 0.1) != srim_value(f, 0.1)
