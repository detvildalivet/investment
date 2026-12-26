from dataclasses import replace

from investment.models import Stock
from investment.universe import is_candidate, is_financial, sector_of

BASE = Stock("005930", "삼성전자", "KOSPI", 1000, 100_000_000_000, False, False, False, "0")


def test_boundary_market_cap():
    assert is_candidate(BASE)
    assert not is_candidate(replace(BASE, market_cap=99_999_999_999))
    assert not is_candidate(replace(BASE, market_cap=None))


def test_excluded_kinds_and_flags():
    for change in ({"code": "005935"}, {"name": "무슨스팩1호"}, {"kind": "8"}, {"kind": "6"},
                   {"managed": True}, {"halted": True}, {"liquidating": True}):
        assert not is_candidate(replace(BASE, **change)), change


def test_financial_by_ksic_except_holding():
    assert is_financial("64110") and is_financial("65") and is_financial("66121")
    assert not is_financial("64992") and not is_financial("264")


def test_sector_is_two_digits():
    assert sector_of("264") == "26"


def test_kind_codes_apply_to_kospi_only():
    # 코스닥의 A는 우량기업, 6은 외국기업이다
    for kind in ("6", "8", "9", "A"):
        assert is_candidate(replace(BASE, market="KOSDAQ", kind=kind)), kind
