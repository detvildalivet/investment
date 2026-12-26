from datetime import date

import pytest
import requests

from investment.nh import ALLOWED, NH, NHError, adjust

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


def test_split_is_adjusted_with_base_price():
    # 1:5 분할: 기준가가 200으로 바뀐다
    got = adjust([bar("20260105", 210, 200), bar("20260102", 1000, 990)])
    assert [d for d, _ in got] == [date(2026, 1, 2), date(2026, 1, 5)]
    assert got[1][1] / got[0][1] == pytest.approx(1.05)


def test_missing_base_price_uses_previous_close():
    got = adjust([bar("20260102", 100, 0), bar("20260105", 90, 0)])
    assert got[1][1] / got[0][1] == pytest.approx(0.9)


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
