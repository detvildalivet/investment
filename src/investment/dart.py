"""OpenDART 호출과 SQLite 캐시. 인증키는 캐시와 예외 메시지에 남기지 않는다."""
import io
import json
import sqlite3
import time
import zipfile
from datetime import date
from pathlib import Path
from xml.etree import ElementTree

import requests

BASE = "https://opendart.fss.or.kr/api"
NO_DATA_TTL = 7 * 86400  # 013은 접수 전 보고서일 수 있다
CORP_CODE_TTL = 86400
ATTEMPTS = 3
RETRY_WAIT = 1.0


class DartError(Exception):
    pass


class DartLimitError(DartError):
    pass


class DartUnavailableError(DartError):
    """재시도해도 안 된 일시 장애. 다음 실행에서는 될 수 있다."""


class Dart:
    def __init__(self, api_key: str, db_path: Path, session: requests.Session | None = None):
        self.key = api_key
        self.session = session or requests.Session()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(db_path, autocommit=True)
        self.db.execute("create table if not exists cache (k text primary key, v text, at real)")

    def get(self, endpoint: str, **params) -> list[dict] | dict:
        data = self._data(endpoint, params)
        if data["status"] == "013":
            return []
        if "list" in data:
            return data["list"]
        return {k: v for k, v in data.items() if k not in ("status", "message")}

    def get_pages(self, endpoint: str, **params) -> list[dict]:
        rows, page = [], 1
        while True:
            data = self._data(endpoint, {**params, "page_no": page, "page_count": 100})
            rows += data.get("list", [])
            if page >= int(data.get("total_page", 1)):
                return rows
            page += 1

    def corp_codes(self) -> dict[str, str]:
        hit = self._cached("corpCode", CORP_CODE_TTL)
        if hit is None:
            content = self._request("corpCode.xml", {}).content
            try:
                with zipfile.ZipFile(io.BytesIO(content)) as z:
                    root = ElementTree.fromstring(z.read(z.namelist()[0]))
            except (zipfile.BadZipFile, ElementTree.ParseError):
                # 오류는 zip이 아니라 XML 본문으로 온다
                if b"<status>020</status>" in content:
                    raise DartLimitError("DART 일일 한도 초과") from None
                raise DartError("corpCode 응답을 읽을 수 없음") from None
            hit = {
                stock: item.findtext("corp_code").strip()
                for item in root.iter("list")
                if (stock := (item.findtext("stock_code") or "").strip())
            }
            self._store("corpCode", hit)
        return hit

    def _data(self, endpoint: str, params: dict) -> dict:
        key = f"{endpoint}?{json.dumps(params, sort_keys=True, default=str)}"
        # 2년보다 오래된 사업연도는 이제 새로 접수되지 않는다
        old = int(params.get("bsns_year") or date.today().year) < date.today().year - 2
        hit = self._cached(key, keep_no_data=old)
        if hit is not None:
            return hit
        for attempt in range(ATTEMPTS):
            try:
                data = self._request(f"{endpoint}.json", params).json()
            except ValueError:
                raise DartUnavailableError(f"{endpoint}: JSON이 아닌 응답") from None
            status = data.get("status")
            if status not in ("800", "900"):  # 점검, 정의되지 않은 오류
                break
            time.sleep(RETRY_WAIT * attempt)
        else:
            raise DartUnavailableError(f"{endpoint}: {status} {data.get('message')}")
        if status == "020":
            raise DartLimitError("DART 일일 한도 초과")
        if status not in ("000", "013"):
            raise DartError(f"{endpoint}: {status} {data.get('message')}")
        self._store(key, data)
        return data

    def _request(self, path: str, params: dict):
        for attempt in range(ATTEMPTS):
            time.sleep(0.1 + RETRY_WAIT * attempt)
            try:
                r = self.session.get(f"{BASE}/{path}", params={**params, "crtfc_key": self.key}, timeout=30)
                r.raise_for_status()
                return r
            except requests.RequestException as e:
                failure = type(e).__name__
        # 원본 예외의 URL에 키가 있어 연결하지 않는다
        raise DartUnavailableError(f"{path}: {failure}") from None

    def _cached(self, key: str, ttl: float | None = None, keep_no_data: bool = False):
        row = self.db.execute("select v, at from cache where k = ?", (key,)).fetchone()
        if not row:
            return None
        value = json.loads(row[0])
        if ttl is None and not keep_no_data and isinstance(value, dict) and value.get("status") == "013":
            ttl = NO_DATA_TTL
        if ttl is not None and time.time() - row[1] > ttl:
            return None
        return value

    def _store(self, key: str, value) -> None:
        self.db.execute("replace into cache values (?, ?, ?)",
                        (key, json.dumps(value, ensure_ascii=False), time.time()))
