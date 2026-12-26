from datetime import date

import pytest

from investment.outcomes import (delistings, is_distress_reason, managed_designations,
                                 parse_delistings, price_drop)


@pytest.mark.parametrize("reason,expected", [
    ("감사의견 거절(감사범위 제한 및 계속기업 존속능력 불확실성)", True),
    ("기업의 계속성 및 경영의 투명성 등을 종합적으로 고려하여 상장폐지기준에 해당한다고 결정", True),
    ("해산사유 발생(파산선고)", True), ("자본전액잠식", True), ("시가총액 200억원 미달", True),
    ("피흡수합병", False), ("신청에 의한 상장폐지", False), ("상장폐지 신청", False),
    ("코스닥시장 이전상장", False), ("유가증권시장 상장", False), ("존속기간 만료", False),
    ("해산 사유 발생", False), ("타법인의 완전자회사로 편입", False),
    ("상장예비심사 청구서 미제출로 관리종목 지정 후 1개월 이내 동 사유 미해소", False)])
def test_distress_reason(reason, expected):
    assert is_distress_reason(reason) == expected


def table(*rows):
    body = "".join("<tr>" + "".join(f"<td style='x'>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><tr><th>번호</th></tr>{body}</table>".encode("cp949")


def test_parse_skips_spac_and_bad_rows():
    data = table(("2", "한창", "005110", "2026-12-01", "감사의견 거절", ""),
                 ("1", "하나33호스팩", "400000", "2026-11-01", "해산 사유 발생", ""))
    assert parse_delistings(data, "KOSPI") == [("005110", date(2026, 12, 1), "감사의견 거절", "KOSPI")]


def test_delistings_requests_both_markets():
    class Session:
        markets = []

        def post(self, url, data=None, headers=None, timeout=None):
            self.markets.append(data["marketType"])
            content = table(("1", "회사", "000010", "2026-01-02", "자본전액잠식", ""))

            class R:
                def raise_for_status(self):
                    pass

            R.content = content
            return R()

    got = delistings(Session(), date(2016, 1, 1), date(2026, 12, 26))
    assert [r[3] for r in got] == ["KOSPI", "KOSDAQ"] and Session.markets == ["1", "2"]


def test_empty_table_from_kind_is_an_error():
    with pytest.raises(ValueError):
        parse_delistings(b"<html>blocked</html>", "KOSPI")


def test_managed_designations_quarterly_and_excludes_release():
    class Dart:
        calls = []

        def get_pages(self, endpoint, **p):
            self.calls.append((p["bgn_de"], p["end_de"]))
            if p["bgn_de"] != "20250101":
                return []
            return [{"stock_code": "000010", "report_nm": "관리종목지정(자본잠식)", "rcept_dt": "20250105"},
                    {"stock_code": "000020", "report_nm": "관리종목지정해제", "rcept_dt": "20250105"},
                    {"stock_code": "000030", "report_nm": "관리종목지정우려", "rcept_dt": "20250105"},
                    {"stock_code": "000040", "report_nm": "기타시장안내 (관리종목 지정 사유해소)", "rcept_dt": "20250105"},
                    {"stock_code": "000050", "report_nm": "관리종목 지정사유 추가 관련 시장조치 미진행", "rcept_dt": "20250105"},
                    {"stock_code": "", "report_nm": "관리종목지정", "rcept_dt": "20250105"}]

    got = managed_designations(Dart(), date(2025, 1, 1), date(2025, 7, 15))
    assert got == [("000010", date(2025, 1, 5))]
    assert Dart.calls == [("20250101", "20250331"), ("20250401", "20250630"), ("20250701", "20250715")]


FILED = date(2020, 3, 30)


def test_price_drop_exactly_half():
    assert price_drop([(date(2020, 3, 31), 100.0), (date(2021, 1, 4), 50.0)], FILED) is True


def test_price_drop_needs_full_window_when_no_drop():
    prices = [(date(2020, 3, 31), 100.0), (date(2021, 1, 4), 51.0)]
    assert price_drop(prices, FILED) is None
    assert price_drop(prices + [(date(2022, 3, 30), 90.0)], FILED) is False
    # 2년 뒤의 급락은 세지 않는다
    assert price_drop(prices + [(date(2022, 3, 30), 90.0), (date(2022, 6, 1), 10.0)], FILED) is False


def test_price_drop_without_prices():
    assert price_drop([], FILED) is None
    assert price_drop([(date(2020, 3, 30), 100.0)], FILED) is None
    assert price_drop([(date(2021, 3, 30), 100.0)], FILED) is None
