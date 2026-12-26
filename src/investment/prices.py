"""NH 종목 마스터 파일(인증 불필요). 구조: https://www.nhplug.com/instruments/m_new_stock.h"""
import time
from pathlib import Path

import requests

from .models import Stock

URL = "https://www.nhplug.com/instruments/m_new_stock.mst"
RECORD = 237
MARKETS = {b"1": "KOSPI", b"4": "KOSDAQ"}
EOK = 100_000_000


def download_master(cache_dir: Path) -> bytes:
    path = Path(cache_dir) / "m_new_stock.mst"
    if path.exists() and time.time() - path.stat().st_mtime < 86400:
        return path.read_bytes()
    r = requests.get(URL, timeout=60)
    r.raise_for_status()
    parse_master(r.content)  # 손상된 파일을 캐시하지 않는다
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(r.content)
    return r.content


def parse_master(data: bytes) -> list[Stock]:
    if not data or len(data) % RECORD:
        raise ValueError(f"마스터 파일 크기 {len(data)}가 레코드 크기 {RECORD}의 배수가 아님")
    stocks = []
    for i in range(0, len(data), RECORD):
        rec = data[i:i + RECORD]
        market = MARKETS.get(rec[6:7])
        if not market:
            continue

        def text(off: int, length: int) -> str:
            return rec[off:off + length].decode("cp949", "replace").strip()

        def number(off: int, length: int, unit: int = 1) -> int | None:
            value = text(off, length)
            return int(value) * unit if value.isdigit() and int(value) else None

        stocks.append(Stock(
            code=text(0, 6), name=text(7, 41).lstrip("*#").strip(), market=market,
            prev_close=number(152, 7), market_cap=number(174, 12, EOK),
            managed=text(160, 1) == "Y", halted=text(161, 1) == "Y",
            liquidating=text(189, 1) == "Y", kind=text(165, 1),
        ))
    return stocks


def preferred_market_cap(stocks: list[Stock], code: str) -> int:
    return sum(s.market_cap or 0 for s in stocks
               if s.code[:5] == code[:5] and s.code != code and not s.code.endswith("0"))
