import io
import zipfile

import pytest
import requests

from investment.dart import Dart, DartError, DartLimitError, DartUnavailableError

KEY = "SECRETKEY123"


class Resp:
    def __init__(self, payload=None, content=b""):
        self.payload, self.content = payload, content

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class Session:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def dart(tmp_path, *responses):
    s = Session(*responses)
    return Dart(KEY, tmp_path / "c.db", s), s


def ok(rows):
    return Resp({"status": "000", "message": "정상", "list": rows})


def test_second_call_served_from_cache(tmp_path):
    d, s = dart(tmp_path, ok([{"a": "1"}]))
    assert d.get("x", corp_code="1") == d.get("x", corp_code="1") == [{"a": "1"}]
    assert len(s.calls) == 1


def test_object_response_returned_as_dict(tmp_path):
    d, _ = dart(tmp_path, Resp({"status": "000", "message": "", "induty_code": "264"}))
    assert d.get("company", corp_code="1") == {"induty_code": "264"}


def test_limit_raises_and_is_not_cached(tmp_path):
    d, _ = dart(tmp_path, Resp({"status": "020", "message": "한도"}), ok([{"a": "1"}]))
    with pytest.raises(DartLimitError):
        d.get("x", corp_code="1")
    assert d.get("x", corp_code="1") == [{"a": "1"}]


def test_no_data_returns_empty_and_expires(tmp_path):
    none = Resp({"status": "013", "message": "없음"})
    d, s = dart(tmp_path, none, ok([{"a": "1"}]))
    assert d.get("x", corp_code="1") == []
    assert d.get("x", corp_code="1") == []
    d.db.execute("update cache set at = at - 8*86400")
    assert d.get("x", corp_code="1") == [{"a": "1"}]
    assert len(s.calls) == 2


def test_other_status_raises(tmp_path):
    d, _ = dart(tmp_path, Resp({"status": "010", "message": "등록되지 않은 키"}))
    with pytest.raises(DartError, match="010"):
        d.get("x")


def test_key_not_in_cache_or_error(tmp_path):
    boom = [requests.ConnectionError(f"failed url ...?crtfc_key={KEY}")] * 3
    d, _ = dart(tmp_path, ok([{"a": "1"}]), *boom)
    d.get("x", corp_code="1")
    with pytest.raises(DartError) as e:
        d.get("x", corp_code="2")
    assert KEY not in str(e.value)
    assert e.value.__cause__ is None and e.value.__suppress_context__
    d.db.close()
    assert KEY.encode() not in (tmp_path / "c.db").read_bytes()


def test_get_pages_reads_all_pages(tmp_path):
    def page(n):
        return Resp({"status": "000", "message": "", "total_page": 2, "list": [{"n": n}]})

    d, _ = dart(tmp_path, page(1), page(2))
    assert d.get_pages("list") == [{"n": 1}, {"n": 2}]


def test_corp_codes_maps_listed_only(tmp_path):
    xml = ("<result><list><corp_code>001</corp_code><stock_code>005930</stock_code></list>"
           "<list><corp_code>002</corp_code><stock_code> </stock_code></list></result>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("CORPCODE.xml", xml)
    d, s = dart(tmp_path, Resp(content=buf.getvalue()))
    assert d.corp_codes() == d.corp_codes() == {"005930": "001"}
    assert len(s.calls) == 1


def test_no_data_for_old_business_year_never_expires(tmp_path):
    d, s = dart(tmp_path, Resp({"status": "013", "message": "없음"}))
    d.get("x", bsns_year=2016)
    d.db.execute("update cache set at = at - 30*86400")
    assert d.get("x", bsns_year=2016) == []
    assert len(s.calls) == 1


@pytest.mark.parametrize("first", [requests.ConnectionError("x"),
                                   Resp({"status": "800", "message": "점검"}),
                                   Resp({"status": "900", "message": "오류"})])
def test_transient_failure_is_retried(tmp_path, first):
    d, s = dart(tmp_path, first, ok([{"a": "1"}]))
    assert d.get("x") == [{"a": "1"}]
    assert len(s.calls) == 2


def test_persistent_outage_raises_unavailable(tmp_path):
    d, s = dart(tmp_path, *[requests.ConnectionError("x")] * 3)
    with pytest.raises(DartUnavailableError):
        d.get("x")
    assert len(s.calls) == 3
