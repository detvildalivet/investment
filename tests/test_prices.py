import pytest

from investment.prices import parse_master, preferred_market_cap


def record(code="005930", market="1", name="삼성전자", venture="0", under="N", stop="N",
           avls="000010657765", sltr="N", price="0071000"):
    b = bytearray(b" " * 236 + b"\n")
    for off, length, value in [(0, 6, code), (6, 1, market), (7, 41, name), (152, 7, price),
                               (160, 1, under), (161, 1, stop), (165, 1, venture),
                               (174, 12, avls), (189, 1, sltr)]:
        raw = value.encode("cp949")[:length]
        b[off:off + len(raw)] = raw
    return bytes(b)


def test_parses_korean_name_and_market_cap():
    [s] = parse_master(record(name="*삼성전자"))
    assert (s.code, s.name, s.market, s.kind) == ("005930", "삼성전자", "KOSPI", "0")
    assert s.market_cap == 1_065_776_500_000_000
    assert s.prev_close == 71000


def test_flags():
    [s] = parse_master(record(under="Y", stop="Y", sltr="Y"))
    assert s.managed and s.halted and s.liquidating


def test_blank_numbers_are_none():
    [s] = parse_master(record(avls="", price=""))
    assert s.market_cap is None and s.prev_close is None


def test_other_markets_skipped():
    assert [s.market for s in parse_master(record(market="4") + record(market="A"))] == ["KOSDAQ"]


def test_truncated_file_raises():
    with pytest.raises(ValueError):
        parse_master(record()[:-1])


def test_preferred_market_cap():
    stocks = parse_master(record() + record(code="005935", avls="000000000100")
                          + record(code="000660", avls="000000000500"))
    assert preferred_market_cap(stocks, "005930") == 100 * 100_000_000
    assert preferred_market_cap(stocks, "000660") == 0
