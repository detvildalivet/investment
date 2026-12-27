from datetime import date

import pytest
import requests

from investment.rates import RateError, bbb_minus_rate

KEY = "SECRETKEY123"


class Session:
    def __init__(self, payload):
        self.payload = payload

    def get(self, url, timeout=None):
        self.url = url
        if isinstance(self.payload, Exception):
            raise self.payload
        payload = self.payload

        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return payload

        return R()


def rows(*pairs):
    return {"StatisticSearch": {"row": [{"TIME": t, "DATA_VALUE": v} for t, v in pairs]}}


def test_uses_latest_and_converts_percent():
    s = Session(rows(("20261223", "10.59"), ("20261224", "10.61"), ("20261222", "9")))
    assert bbb_minus_rate(KEY, date(2026, 12, 26), s) == pytest.approx(0.1061)
    assert "/1/10/817Y002/D/20261214/20261226/010320000" in s.url  # sample 키는 10행까지


@pytest.mark.parametrize("key", [None, ""])
def test_public_sample_key_when_no_key(key):
    s = Session(rows(("20261224", "10")))
    bbb_minus_rate(key, date(2026, 12, 26), s)
    assert "/StatisticSearch/sample/" in s.url


def test_no_rows_raises():
    with pytest.raises(RateError):
        bbb_minus_rate(KEY, date(2026, 12, 26), Session({"RESULT": {"CODE": "INFO-200"}}))


def test_key_not_in_error():
    boom = requests.ConnectionError(f"https://ecos/api/StatisticSearch/{KEY}/...")
    with pytest.raises(RateError) as e:
        bbb_minus_rate(KEY, date(2026, 12, 26), Session(boom))
    assert KEY not in str(e.value) and e.value.__suppress_context__
