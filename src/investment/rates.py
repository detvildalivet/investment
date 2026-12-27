"""한국은행 ECOS 회사채 BBB- 금리. ECOS에는 3년물만 있다(817Y002, 2026-12-26 확인)."""
from datetime import date, timedelta

import requests

URL = "https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/10/817Y002/D/{start}/{end}/010320000"


class RateError(Exception):
    pass


def bbb_minus_rate(api_key: str | None, as_of: date, session=None) -> float:
    # 키가 없으면 ECOS 공개 sample 키. 10행까지라 12일(영업일 10일 이하)만 조회해 최신 값이 잘리지 않게 한다
    url = URL.format(key=api_key or "sample", start=f"{as_of - timedelta(days=12):%Y%m%d}",
                     end=f"{as_of:%Y%m%d}")
    try:
        r = (session or requests).get(url, timeout=30)
        r.raise_for_status()
        data = r.json()
    except (requests.RequestException, ValueError) as e:
        # URL에 키가 있어 원본 예외를 연결하지 않는다
        raise RateError(f"ECOS 조회 실패: {type(e).__name__}") from None
    found = data.get("StatisticSearch", {}).get("row", [])
    if not found:
        raise RateError(f"ECOS 금리 데이터 없음: {data.get('RESULT', {}).get('CODE')}")
    return float(max(found, key=lambda x: x["TIME"])["DATA_VALUE"]) / 100
