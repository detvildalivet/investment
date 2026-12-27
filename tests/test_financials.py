from datetime import date

import pytest

from investment.financials import load_financials, parse_amount


def row(account_id, amounts, sj="BS", rcept="20260315000001", name="", add=None):
    a = list(amounts) + [""] * (3 - len(amounts))
    r = {"account_id": account_id, "account_nm": name, "sj_div": sj, "rcept_no": rcept,
         "thstrm_amount": a[0], "frmtrm_amount": a[1], "bfefrmtrm_amount": a[2]}
    if add is not None:
        r["thstrm_add_amount"] = add
    return r


class FakeDart:
    def __init__(self, data):
        self.data = data  # (endpoint, year, reprt_code, fs_div) -> rows

    def get(self, endpoint, **p):
        return self.data.get((endpoint, p.get("bsns_year"), p.get("reprt_code"), p.get("fs_div")), [])


FS = "fnlttSinglAcntAll"


def annual(year, fs, rows):
    return {(FS, year, "11011", fs): rows}


@pytest.mark.parametrize("text,value", [
    ("1,234", 1234), ("(1,234)", -1234), ("-1234", -1234), ("0", 0),
    ("", None), ("-", None), (None, None)])
def test_parse_amount(text, value):
    assert parse_amount(text) == value


def test_years_newest_first_and_filed_on():
    d = FakeDart(annual(2025, "CFS", [row("ifrs-full_Assets", ["30", "20", "10"])])
                 | annual(2023, "CFS", [row("ifrs-full_Assets", ["10", "5", "1"])]))
    f = load_financials(d, "c", date(2026, 12, 26))
    assert [(y.year, y.assets) for y in f.years] == [(2025, 30), (2024, 20), (2023, 10), (2022, 5), (2021, 1)]
    assert f.filed_on == date(2026, 3, 15)


def test_cfs_falls_back_to_ofs():
    d = FakeDart(annual(2025, "OFS", [row("ifrs-full_Assets", ["7"]),
                                      row("ifrs-full_Equity", ["4"]),
                                      row("dart_OperatingIncomeLoss", ["1", "-2", "3"], sj="IS")]))
    f = load_financials(d, "c", date(2026, 12, 26))
    assert f.years[0].assets == 7 and f.years[0].equity_controlling == 4
    assert f.separate_operating_income == [1, -2, 3]


def test_account_name_fallback_and_sce_ignored():
    d = FakeDart(annual(2025, "CFS", [
        row("ifrs-full_Equity", ["999"], sj="SCE"),
        row("ifrs-full_Equity", ["50"]),
        row("-표준계정코드 미사용-", ["80"], sj="IS", name="매 출 액")]))
    y = load_financials(d, "c", date(2026, 12, 26)).years[0]
    assert y.equity == 50 and y.revenue == 80


def test_missing_account_is_none():
    d = FakeDart(annual(2025, "CFS", [row("ifrs-full_Assets", ["7"])]))
    f = load_financials(d, "c", date(2026, 12, 26))
    assert f.years[0].revenue is None and f.audit_opinion is None and f.issued_shares is None


def test_no_report_gives_empty_years():
    assert load_financials(FakeDart({}), "c", date(2026, 12, 26)).years == []


def test_report_filed_after_as_of_is_ignored():
    d = FakeDart(annual(2025, "CFS", [row("ifrs-full_Assets", ["2"], rcept="20260620000001")])
                 | annual(2024, "CFS", [row("ifrs-full_Assets", ["1"], rcept="20250620000001")]))
    f = load_financials(d, "c", date(2026, 6, 1))
    assert f.years[0].year == 2024 and f.filed_on == date(2025, 6, 20)


def test_side_reports():
    d = FakeDart(
        annual(2025, "CFS", [row("ifrs-full_Revenue", ["100"], sj="CIS")])
        | {(FS, 2025, "11014", "CFS"): [row("ifrs-full_Revenue", ["20"], sj="CIS", add="60")],
           (FS, 2026, "11012", "CFS"): [row("ifrs-full_Equity", ["-1"], rcept="20260814000001"),
                                        row("ifrs-full_IssuedCapital", ["9"], rcept="20260814000001")],
           ("accnutAdtorNmNdAdtOpinion", 2025, "11011", None): [
               {"bsns_year": "제10기(당기)", "adt_opinion": "적정의견", "emphs_matter": "계속기업 관련 불확실성"},
               {"bsns_year": "제9기(전기)", "adt_opinion": "의견거절", "emphs_matter": "-"}],
           ("irdsSttus", 2025, "11011", None): [
               {"isu_dcrs_de": "2024.03.05", "isu_dcrs_stle": "유상증자(제3자배정)"},
               {"isu_dcrs_de": "2024.04.05", "isu_dcrs_stle": "무상증자"}],
           ("hyslrChgSttus", 2025, "11011", None): [{"change_on": "2025-01-02"}, {"change_on": "-"}],
           ("stockTotqySttus", 2025, "11011", None): [
               {"se": "보통주", "istc_totqy": "90", "tesstk_co": "1"},
               {"se": "합계", "istc_totqy": "1,000", "tesstk_co": "-"}]})
    f = load_financials(d, "c", date(2026, 12, 26))
    assert f.revenue_9m == 60
    assert (f.half_equity, f.half_capital_stock) == (-1, 9)
    assert f.audit_opinion == "적정의견" and f.going_concern
    assert f.rights_issue_dates == [date(2024, 3, 5)]
    assert f.owner_change_dates == [date(2025, 1, 2)]
    assert (f.issued_shares, f.treasury_shares) == (1000, 0)


def side_data(**sides):
    return FakeDart(annual(2025, "CFS", [row("ifrs-full_Assets", ["1"])])
                    | {(k, 2025, "11011", None): v for k, v in sides.items()})


@pytest.mark.parametrize("audit,expected", [
    ({"adt_reprt_spcmnt_matter": "계속기업 존속능력에 유의적 의문"}, True),
    ({"emphs_matter": "계속기업 관련 중요한 불확실성"}, True),
    ({"emphs_matter": "계속기업 불확실성 해당사항 없음"}, False),
    ({"emphs_matter": "-", "adt_reprt_spcmnt_matter": "해당사항 없음"}, False)])
def test_going_concern_reads_both_fields(audit, expected):
    d = side_data(accnutAdtorNmNdAdtOpinion=[{"bsns_year": "당기", "adt_opinion": "적정", **audit}])
    assert load_financials(d, "c", date(2026, 12, 26)).going_concern is expected


def test_same_day_rights_issue_and_same_owner_counted_once():
    d = side_data(
        irdsSttus=[{"isu_dcrs_de": "2024.03.05", "isu_dcrs_stle": "유상증자", "isu_dcrs_stock_knd": k}
                   for k in ("보통주", "우선주")],
        hyslrChgSttus=[{"change_on": "2024-01-02", "mxmm_shrholdr_nm": "갑"},
                       {"change_on": "2025-01-02", "mxmm_shrholdr_nm": "갑"},
                       {"change_on": "2025-06-02", "mxmm_shrholdr_nm": "을"}])
    f = load_financials(d, "c", date(2026, 12, 26))
    assert f.rights_issue_dates == [date(2024, 3, 5)]
    assert f.owner_change_dates == [date(2024, 1, 2), date(2025, 6, 2)]


def test_no_request_before_2015():
    class Recording(FakeDart):
        years = []

        def get(self, endpoint, **p):
            self.years.append(p["bsns_year"])
            return super().get(endpoint, **p)

    d = Recording(annual(2016, "CFS", [row("ifrs-full_Assets", ["1"], rcept="20170330000001")]))
    load_financials(d, "c", date(2017, 3, 30))
    assert min(d.years) >= 2015


def test_interest_paid_preferred_over_finance_costs():
    d = FakeDart(annual(2025, "CFS", [
        row("ifrs-full_FinanceCosts", ["117"], sj="IS"),
        row("ifrs-full_InterestPaidClassifiedAsOperatingActivities", ["-4"], sj="CF")]))
    assert load_financials(d, "c", date(2026, 12, 26)).years[0].interest_expense == 4


def test_foreign_currency_filer_is_marked():
    krw = row("ifrs-full_Assets", ["1"])
    d = FakeDart(annual(2025, "CFS", [{**krw, "currency": "USD"}]))
    assert load_financials(d, "c", date(2026, 12, 26)).currency == "USD"
    d = FakeDart(annual(2025, "CFS", [{**krw, "currency": "KRW"}]))
    assert load_financials(d, "c", date(2026, 12, 26)).currency == "KRW"


def test_blank_audit_opinion_taken_from_later_report():
    ep = "accnutAdtorNmNdAdtOpinion"
    d = FakeDart(annual(2025, "CFS", [row("ifrs-full_Assets", ["1"])])
                 | {(ep, 2025, "11011", None): [{"bsns_year": "-", "adtor": "-"}],
                    (ep, 2026, "11014", None): [
                        {"bsns_year": "제59기\n(당분기)", "adtor": "x"},
                        {"bsns_year": "제58기\n(전기)", "adt_opinion": "한정", "emphs_matter": "계속기업 불확실성"},
                        {"bsns_year": "제57기\n(전전기)", "adt_opinion": "의견거절"}]})
    f = load_financials(d, "c", date(2026, 12, 26))
    assert f.audit_opinion == "한정" and f.going_concern


def test_capital_stock_from_common_share_account():
    d = FakeDart(annual(2025, "CFS", [row("dart_IssuedCapitalOfCommonStock", ["7"])]))
    assert load_financials(d, "c", date(2026, 12, 26)).years[0].capital_stock == 7


def bs(amount, **kw):
    ids = ("Assets", "Liabilities", "Equity")
    return [row(f"ifrs-full_{i}", [amount], **kw) for i in ids]


def test_latest_quarter_balance_replaces_balance_items_only():
    d = FakeDart(annual(2025, "CFS", bs("10") + [row("ifrs-full_Revenue", ["100"], sj="IS")])
                 | {(FS, 2026, "11014", "CFS"): bs("20", rcept="20261116000001"),
                    (FS, 2026, "11012", "CFS"): bs("15", rcept="20260814000001")})
    f = load_financials(d, "c", date(2026, 12, 26))
    assert (f.current.assets, f.current.revenue, f.years[0].assets) == (20, 100, 10)
    # 3분기 접수 전이면 반기, 그것도 전이면 연간
    assert load_financials(d, "c", date(2026, 9, 1)).current.assets == 15
    assert load_financials(d, "c", date(2026, 5, 1)).current.assets == 10


def test_incomplete_quarter_balance_is_not_mixed_in():
    d = FakeDart(annual(2025, "CFS", bs("10"))
                 | {(FS, 2026, "11014", "CFS"): [row("ifrs-full_Assets", ["20"], rcept="20261116000001")]})
    assert load_financials(d, "c", date(2026, 12, 26)).current.assets == 10


def test_history_reaches_eight_year_ends():
    def report(year):
        return annual(year, "CFS", [row("ifrs-full_Assets", [str(year), str(year - 1), str(year - 2)])])

    d = FakeDart(report(2025) | report(2023) | report(2020))
    f = load_financials(d, "c", date(2026, 12, 26))
    assert [(y.year, y.assets) for y in f.years] == [(y, y) for y in range(2025, 2017, -1)]
