from dataclasses import replace
from datetime import date

import pytest

from investment import __main__ as cli
from investment import pipeline
from investment.dart import DartError, DartLimitError
from investment.models import Financials, Result, Stock, YearData

AS_OF = date(2026, 12, 26)
EOK = 100_000_000


def stock(code, cap=2000 * EOK):
    return Stock(code, f"회사{code}", "KOSPI", 1000, cap, False, False, False, "0")


def fin(net=50):
    y = YearData(2025, assets=1000 * EOK, liabilities=400 * EOK, equity=600 * EOK,
                 equity_controlling=600 * EOK, capital_stock=100 * EOK, revenue=800 * EOK,
                 operating_income=80 * EOK, net_income_controlling=net * EOK,
                 operating_cash_flow=60 * EOK)
    return Financials("c", [replace(y, year=2025 - i) for i in range(4)], audit_opinion="적정")


class FakeDart:
    def __init__(self, induty=None):
        self.induty = induty or {}

    def corp_codes(self):
        return {f"0000{i}0": str(i) for i in range(1, 6)}

    def get(self, endpoint, corp_code):
        return {"induty_code": self.induty.get(corp_code, "264")}

    def get_pages(self, endpoint, corp_code, **params):
        return [] if corp_code == "1" else [{"report_nm": "사업보고서"}]


def run(monkeypatch, stocks, outcomes, dart=None):
    def load(_dart, corp, as_of):
        value = outcomes[corp]
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(pipeline, "load_financials", load)
    return pipeline.run(dart or FakeDart(), stocks, 0.1, AS_OF)


def test_end_to_end_orders_by_score(monkeypatch):
    got = run(monkeypatch, [stock("000010"), stock("000020"), stock("000030", cap=EOK)],
              {"1": fin(net=-50), "2": fin(net=90), "3": fin()})
    assert [r.code for r in got] == ["000020", "000010"]
    assert all(r.status == "scored" for r in got)


def test_one_company_error_does_not_stop_run(monkeypatch):
    got = run(monkeypatch, [stock("000010"), stock("000020"), stock("000090")],
              {"1": DartError("x"), "2": fin()})
    assert {r.code: r.status for r in got} == {
        "000020": "scored", "000010": "unavailable", "000090": "unavailable"}


def test_limit_marks_rest_unavailable(monkeypatch):
    got = run(monkeypatch, [stock("000010"), stock("000020"), stock("000030")],
              {"1": fin(), "2": DartLimitError("한도"), "3": AssertionError("호출하면 안 됨")})
    assert [(r.code, r.status) for r in got] == [
        ("000010", "scored"), ("000020", "unavailable"), ("000030", "unavailable")]
    assert got[2].reasons == [pipeline.LIMIT_REASON]


def test_financial_company_skipped(monkeypatch):
    got = run(monkeypatch, [stock("000010"), stock("000020")], {"2": fin()},
              FakeDart({"1": "641"}))
    assert [r.code for r in got] == ["000020"]


def test_excluded_company_has_no_score(monkeypatch):
    bad = replace(fin(), audit_opinion="의견거절")
    [r] = run(monkeypatch, [stock("000010")], {"1": bad})
    assert (r.status, r.score) == ("excluded", None)


def test_missing_key_exits_2(monkeypatch, capsys):
    monkeypatch.delenv("DART_API_KEY", raising=False)
    monkeypatch.delenv("ECOS_API_KEY", raising=False)
    assert cli.main([]) == 2
    assert "DART_API_KEY" in capsys.readouterr().err


def test_cli_writes_csv_and_warns_when_incomplete(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("DART_API_KEY", "a")
    monkeypatch.setenv("ECOS_API_KEY", "b")
    results = [Result("000010", "가", 700, "scored", ["q4_spike"], {"profit_f": 100.0}, AS_OF),
               Result("000020", "나", None, "unavailable", [pipeline.LIMIT_REASON], {}, AS_OF)]
    monkeypatch.setattr(cli, "score_universe", lambda data_dir: results)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["--top", "1"]) == 0
    out = capsys.readouterr().out
    assert "700" in out and "불완전" in out
    assert "fiscal_year,filed_on" in (tmp_path / "data" / "scores_2026-12-26.csv").read_text(encoding="utf-8-sig")
    text = (tmp_path / "data" / "scores_2026-12-26.csv").read_text(encoding="utf-8-sig")
    assert "000010,가,700,scored,q4_spike" in text and "000020,나,," in text


def test_any_collection_failure_marks_run_incomplete(monkeypatch):
    got = run(monkeypatch, [stock("000010"), stock("000020")], {"1": DartError("x"), "2": fin()})
    assert not pipeline.is_complete(got)
    assert pipeline.is_complete([r for r in got if r.status == "scored"])


def test_financial_holding_without_revenue_skipped(monkeypatch):
    holding = Financials("c", [YearData(2025, assets=1)], audit_opinion="적정")
    got = run(monkeypatch, [stock("000010"), stock("000020")], {"1": holding, "2": fin()},
              FakeDart({"1": "64992"}))
    assert [r.code for r in got] == ["000020"]


def test_company_without_any_annual_report_is_marked_new_listing(monkeypatch):
    empty = Financials("c", [])
    got = run(monkeypatch, [stock("000010"), stock("000020")], {"1": empty, "2": empty})
    assert {r.code: r.reasons for r in got} == {
        "000010": [pipeline.NEW_LISTING], "000020": ["사업보고서 없음"]}
