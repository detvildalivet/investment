"""나무증권(NH PLUG) 과거 일봉 조회. 검증(calibrate) 전용.

앱키는 주문 권한이 있으므로 ALLOWED 밖의 경로는 호출 전에 막는다.
규격: https://www.nhplug.com/llms.txt
"""
import json
import sqlite3
import time
from datetime import date, datetime
from pathlib import Path

import requests

BASE = "https://api.nhplug.com:8443"
TOKEN_PATH, PERIOD_PATH = "/oauth2/token", "/krstock/quote/v1/period"
ALLOWED = {TOKEN_PATH, PERIOD_PATH}
INTERVAL = 0.25  # 한도는 초당 5건


class NHError(Exception):
    pass


def adjust(bars: list[dict]) -> list[tuple[date, float]]:
    """분할·병합·권리락을 반영한 종가 흐름(오름차순). 비율만 의미가 있다.

    거래소 기준가(stck_sdpr)는 그날의 조정된 전일 종가이므로 종가/기준가가 실제 일간 수익률이다.
    """
    out, previous, level = [], None, None
    for b in sorted(bars, key=lambda b: b["bsop_date"]):
        close = float(b.get("stck_prpr") or 0)
        if close <= 0:
            continue
        base = float(b.get("stck_sdpr") or 0) or previous
        level = close if level is None else level * close / base
        previous = close
        out.append((datetime.strptime(b["bsop_date"], "%Y%m%d").date(), level))
    return out


class NH:
    def __init__(self, app_key: str, app_secret: str, db_path: Path,
                 session: requests.Session | None = None):
        self.key, self.secret = app_key, app_secret
        self.session = session or requests.Session()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(db_path, autocommit=True)
        self.db.execute("create table if not exists cache (k text primary key, v text, at real)")

    def daily_prices(self, code: str, start: date, end: date) -> list[tuple[date, float]]:
        key = f"{code}:{start}:{end}"
        bars = self._load(key)
        if bars is None:
            bars = self._fetch(code, start, end)
            self._save(key, bars)
        return adjust(bars)

    def _fetch(self, code: str, start: date, end: date) -> list[dict]:
        body = {"Input_0": {"market_cd": "KRX", "iem_cd": code, "gubun": "1", "view_main_yn": "Y",
                            "edate": f"{end:%Y%m%d}", "array_cnt": "500"}}
        first, last = f"{start:%Y%m%d}", f"{end:%Y%m%d}"
        bars, cts = {}, None
        while True:
            headers = {"Authorization": f"Bearer {self._token()}"}
            if cts:
                headers |= {"cts": cts, "cts_flag": "Y"}
            r = self._post(PERIOD_PATH, json=body, headers=headers)
            if r.status_code == 401:  # 토큰 무효일 때만 재발급
                headers["Authorization"] = f"Bearer {self._token(renew=True)}"
                r = self._post(PERIOD_PATH, json=body, headers=headers)
            data = self._json(r)
            if "Output_1" not in data and "Output_0" not in data:
                raise NHError(f"{code}: {data.get('rsp_cd')} {data.get('rsp_msg')}")
            rows = data.get("Output_1") or []
            bars |= {b["bsop_date"]: b for b in rows if first <= b["bsop_date"] <= last}
            following = r.headers.get("cts")
            if (not rows or min(b["bsop_date"] for b in rows) < first or not following
                    or following == cts or r.headers.get("cts_flag") == "N"):
                return list(bars.values())
            cts = following

    def _token(self, renew: bool = False) -> str:
        cached = None if renew else self._load("token")
        if cached and cached["expires"] > time.time() + 60:
            return cached["token"]
        r = self._post(TOKEN_PATH, params={"appkey": self.key, "appsecretkey": self.secret,
                                           "grant_type": "client_credentials", "scope": "oob"},
                       headers={"content-type": "application/x-www-form-urlencoded"})
        data = self._json(r)
        if "access_token" not in data:
            raise NHError(f"토큰 발급 실패: HTTP {r.status_code}")
        self._save("token", {"token": data["access_token"],
                             "expires": time.time() + int(data.get("expires_in", 86400))})
        return data["access_token"]

    def _post(self, path: str, **kwargs):
        if path not in ALLOWED:
            raise NHError(f"허용되지 않은 경로: {path}")
        for attempt in range(3):
            time.sleep(INTERVAL * (attempt * 4 + 1))
            try:
                r = self.session.post(BASE + path, timeout=30, **kwargs)
            except requests.RequestException as e:
                # 원본 예외에 키가 들어갈 수 있어 연결을 끊는다
                raise NHError(f"{path}: {type(e).__name__}") from None
            if r.status_code != 429:
                return r
        raise NHError(f"{path}: 호출 유량 초과")

    def _json(self, r) -> dict:
        try:
            return r.json()
        except ValueError:
            raise NHError(f"JSON이 아닌 응답: HTTP {r.status_code}") from None

    def _load(self, key: str):
        row = self.db.execute("select v from cache where k = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def _save(self, key: str, value) -> None:
        self.db.execute("replace into cache values (?, ?, ?)", (key, json.dumps(value), time.time()))
