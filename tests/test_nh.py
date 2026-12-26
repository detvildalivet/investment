from datetime import date

import pytest
import requests

from investment.nh import ALLOWED, NH, NHError, closes

KEY, SECRET = "APPKEYVALUE", "APPSECRETVALUE"


class Resp:
    def __init__(self, payload, status=200, headers=None):
        self.payload, self.status_code, self.headers = payload, status, headers or {}

    def json(self):
        return self.payload


class Session:
    def __init__(self, *pages):
        self.pages, self.calls = list(pages), []

    def post(self, url, params=None, json=None, headers=None, timeout=None):
        self.calls.append((url, headers or {}, json))
        if url.endswith("/oauth2/token"):
            return Resp({"access_token": "TOKEN", "expires_in": 86400})
        page = self.pages.pop(0)
        if isinstance(page, Exception):
            raise page
        return page


def bar(d, close, base):
    return {"bsop_date": d, "stck_prpr": str(close), "stck_sdpr": str(base)}


def page(*bars, cts=None):
    return Resp({"Output_0": {}, "Output_1": list(bars)},
                headers={"cts": cts, "cts_flag": "Y"} if cts else {"cts_flag": "N"})


def nh(tmp_path, *pages):
    s = Session(*pages)
    return NH(KEY, SECRET, tmp_path / "nh.db", s), s


def test_only_token_and_period_paths_are_allowed(tmp_path):
    assert ALLOWED == {"/oauth2/token", "/krstock/quote/v1/period"}
    client, s = nh(tmp_path)
    with pytest.raises(NHError, match="허용되지 않은"):
        client._post("/krstock/order/v1/cashBuy", json={})
    assert s.calls == []


def test_token_cached_across_instances(tmp_path):
    client, s = nh(tmp_path, page(bar("20260102", 100, 100)))
    client.daily_prices("005930", date(2026, 1, 1), date(2026, 1, 31))
    other, s2 = nh(tmp_path, page(bar("20260102", 100, 100)))
    other.daily_prices("000660", date(2026, 1, 1), date(2026, 1, 31))
    assert sum(u.endswith("/oauth2/token") for u, *_ in s.calls + s2.calls) == 1


def test_closes_are_used_as_is_ignoring_base_price():
    # NH 종가는 이미 분할 보정값이고, 거래정지일 기준가는 1999999 같은 가짜 값이다(2018 삼성전자 실측)
    got = closes([bar("20180503", 53000, 53000), bar("20180502", 53000, 1999999), bar("20180430", 0, 0)])
    assert got == [(date(2018, 5, 2), 53000.0), (date(2018, 5, 3), 53000.0)]


def test_follows_continuation_and_stops_on_repeated_key(tmp_path):
    client, s = nh(tmp_path, page(bar("20260105", 100, 100), cts="A"),
                   page(bar("20260102", 100, 100), cts="A"))
    got = client.daily_prices("005930", date(2025, 1, 1), date(2026, 1, 31))
    assert len(got) == 2 and s.calls[-1][1]["cts"] == "A"


def test_range_filtered_and_cached(tmp_path):
    client, s = nh(tmp_path, page(bar("20260105", 100, 100), bar("20251230", 100, 100), cts="A"))
    for _ in range(2):
        got = client.daily_prices("005930", date(2026, 1, 1), date(2026, 1, 31))
    assert [d for d, _ in got] == [date(2026, 1, 5)]
    assert len(s.calls) == 2  # 토큰 1 + 시세 1


def test_secret_not_in_error(tmp_path):
    client, _ = nh(tmp_path, requests.ConnectionError(f"url?appkey={KEY}&appsecretkey={SECRET} TOKEN"))
    with pytest.raises(NHError) as e:
        client.daily_prices("005930", date(2026, 1, 1), date(2026, 1, 31))
    assert not any(x in str(e.value) for x in (KEY, SECRET, "TOKEN"))
    assert e.value.__suppress_context__


def test_response_without_data_blocks_raises(tmp_path):
    client, _ = nh(tmp_path, Resp({"rsp_cd": "X", "rsp_msg": "오류"}))
    with pytest.raises(NHError, match="오류"):
        client.daily_prices("005930", date(2026, 1, 1), date(2026, 1, 31))
