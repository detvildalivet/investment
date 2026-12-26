from dataclasses import replace
from datetime import date

import pytest

from investment import calibrate
from investment.calibrate import Row, auc, fit_penalties, fit_weights, label
from investment.models import Financials, Stock, YearData
from investment.rules import DEFAULT_PENALTIES
from investment.score import Weights


def test_auc():
    assert auc([3, 2, 1, 0], [True, True, False, False]) == 1.0
    assert auc([1, 1], [True, False]) == 0.5
    assert auc([1, 2], [False, False]) is None


def test_signal_without_lift_gets_no_penalty():
    signals = [["going_concern"], ["going_concern"], ["cogs_high"], ["cogs_high"], [], []]
    labels = [True, True, True, False, False, False]
    got = fit_penalties(signals, labels)
    assert set(got) == set(DEFAULT_PENALTIES)
    assert got["going_concern"] == 50 and got["cogs_high"] == 0 and got["q4_spike"] == 0


def test_penalty_capped_at_100():
    signals = [["going_concern"], ["cogs_high"], ["cogs_high"], ["q4_spike"], ["q4_spike"],
               ["current_ratio_low"], ["current_ratio_low"]] + [[]] * 13
    labels = [True, True, False, True, False, True, False] + [False] * 13
    assert fit_penalties(signals, labels)["going_concern"] <= 100


def test_weights_follow_discrimination_and_sum_1000():
    names = list(Weights().__dict__)
    good = {n: 0.5 for n in names} | {"safety_z": 0.9}
    bad = {n: 0.5 for n in names} | {"safety_z": 0.1}
    w = fit_weights([good, bad], [False, True], Weights())
    assert w.safety_z == 1000 and w.profit_f == 0
    assert fit_weights([good, good], [False, True], Weights()) == Weights()


def test_weights_ignore_rows_without_price():
    a = dict.fromkeys(Weights().__dict__, 0.5) | {"price_srim": 0.9, "safety_z": 0.9}
    b = dict.fromkeys(Weights().__dict__, 0.5) | {"price_srim": None, "safety_z": 0.1}
    c = dict.fromkeys(Weights().__dict__, 0.5) | {"price_srim": 0.1}
    w = fit_weights([a, b, c], [False, True, True], Weights())
    assert w.price_srim > 0 and w.safety_z > 0


FILED = date(2020, 3, 30)
TODAY = date(2026, 12, 26)


def test_label_union_and_window():
    assert label(FILED, [date(2021, 1, 1)], [], None, TODAY) == {
        "delisted": True, "managed": False, "drop": False, "any": True}
    # 2년 뒤 상장폐지, 주가를 모르면 정상으로 치지 않는다
    assert label(FILED, [date(2022, 6, 1)], [], None, TODAY) is None
    assert label(FILED, [date(2022, 6, 1)], [], False, TODAY)["any"] is False
    assert label(FILED, [], [], True, TODAY)["any"] is True
    # 2년이 안 지났고 아직 사건이 없으면 판단하지 않는다
    assert label(date(2025, 3, 30), [], [], False, TODAY) is None
    assert label(date(2025, 3, 30), [], [date(2025, 6, 1)], None, TODAY)["managed"] is True


def test_rows_use_only_information_known_at_filing(monkeypatch):
    seen = []

    def load(dart, corp, as_of):
        seen.append(as_of)
        year = min(as_of.year - 1, 2016)
        y = YearData(year, equity_controlling=100)
        return Financials(corp, [y], filed_on=date(year + 1, 3, 30))

    class Dart:
        def get(self, endpoint, **p):
            return {"induty_code": "264"}

    monkeypatch.setattr(calibrate, "load_financials", load)
    got = calibrate.company_rows(Dart(), "000010", "가", "KOSPI", "c1", [2016, 2017])
    assert [r.fin.filed_on for r in got] == [date(2017, 3, 30)]  # 같은 사업연도는 한 번만
    assert len([2016, 2017]) - len(got) == 1
    assert date(2017, 3, 30) in seen and got[0].sector == "26"


def row(code, year, label_any, signals_on, cap=10**12, cogs=None):
    y = YearData(year, cogs=cogs, assets=1000, liabilities=400, equity=600, equity_controlling=600,
                 capital_stock=100, revenue=10**11, operating_income=80, operating_cash_flow=60)
    f = Financials("c", [y], audit_opinion="적정", going_concern=signals_on,
                   filed_on=date(year + 1, 3, 30))
    return Row(Stock(code, code, "KOSPI", None, cap, False, False, False, "0"), "26", f,
               {"delisted": label_any, "managed": False, "drop": False, "any": label_any})


def test_keeps_start_values_when_validation_gets_worse():
    # 학습 기간에는 계속기업 신호만, 확인 기간에는 원가율 신호만 부실과 맞는다
    rows = [row(f"{i}", 2016, i < 2, i < 2) for i in range(6)]
    rows += [row(f"{i}", 2022, i < 2, False, cogs=10**11 if i < 2 else 1) for i in range(6)]
    result = calibrate.calibrate(rows, {2016: 0.1, 2022: 0.1})
    assert result["adopted"] is False
    assert result["weights"] == Weights() and result["penalties"] == DEFAULT_PENALTIES
    assert result["fitted_penalties"]["going_concern"] > 0
    text = calibrate.report(result)
    assert "going_concern" in text
    assert "확인 기간 10분위: 시작값" in text and "확인 기간 10분위: 조정값" in text
    for key in ("deciles_before", "deciles_after"):
        assert sum(d["n"] for d in result[key]) == 6  # 확인 기간 행만


def test_transferred_listing_still_gets_prices(monkeypatch):
    fetched = []

    class NH:
        def daily_prices(self, code, start, end):
            fetched.append(code)
            return []

    class Dart:
        def corp_codes(self):
            return {"000010": "c"}

    y = YearData(2016, equity_controlling=100)
    monkeypatch.setattr(calibrate, "delistings", lambda *a: [("000010", date(2018, 2, 1), "유가증권시장 상장", "KOSDAQ")])
    monkeypatch.setattr(calibrate, "download_master", lambda d: b"")
    monkeypatch.setattr(calibrate, "parse_master", lambda b: [Stock("000010", "가", "KOSPI", 100, 50000, False, False, False, "0")])
    monkeypatch.setattr(calibrate, "managed_designations", lambda *a: [])
    monkeypatch.setattr(calibrate, "company_rows", lambda *a: [calibrate.Row(
        Stock("000010", "가", "KOSPI", None, None, False, False, False, "0"), "26",
        Financials("c", [y], filed_on=date(2017, 3, 30)), None)])
    monkeypatch.setattr(calibrate, "disqualify", lambda *a: None)
    rows, notes = calibrate.collect(Dart(), NH(), TODAY)
    assert fetched == ["000010"] and rows == []
    assert notes["결과를 알 수 없는 행"] == 1


def test_rows_without_price_are_not_penalized_for_it():
    rows = [row("1", 2016, False, False), row("2", 2016, True, False, cap=None)]
    scored = calibrate.evaluate(rows, {2016: 0.1}, Weights(), DEFAULT_PENALTIES)
    assert scored[1]["total"] == pytest.approx(scored[0]["total"], abs=1)
    assert scored[1]["areas"]["price_srim"] is None


def test_historical_cap_uses_current_shares_with_adjusted_price(monkeypatch):
    class NH:
        def daily_prices(self, code, start, end):
            return [(start, 100.0), (start.replace(year=start.year + 2), 90.0)]

    class Dart:
        def corp_codes(self):
            return {"000010": "c"}

    def history(*a):
        return [calibrate.Row(Stock("000010", "가", "KOSPI", None, None, False, False, False, "0"), "26",
                              Financials("c", [YearData(y)], filed_on=date(y + 1, 3, 30), issued_shares=n), None)
                for y, n in ((2016, 10), (2017, 10))]  # 마지막 보고서 뒤에 1:50 분할

    monkeypatch.setattr(calibrate, "delistings", lambda *a: [])
    monkeypatch.setattr(calibrate, "download_master", lambda d: b"")
    monkeypatch.setattr(calibrate, "parse_master", lambda b: [Stock("000010", "가", "KOSPI", 100, 50000, False, False, False, "0")])
    monkeypatch.setattr(calibrate, "managed_designations", lambda *a: [])
    monkeypatch.setattr(calibrate, "company_rows", history)
    monkeypatch.setattr(calibrate, "disqualify", lambda *a: None)
    rows, _ = calibrate.collect(Dart(), NH(), TODAY)
    assert [r.stock.market_cap for r in rows] == [50000, 50000]


@pytest.mark.parametrize("today,last", [
    (date(2026, 12, 26), 2023), (date(2027, 3, 31), 2023), (date(2027, 4, 1), 2024)])
def test_checked_years_grow_once_two_years_have_passed(today, last):
    assert calibrate.study_years(today) == list(range(2016, last + 1))
