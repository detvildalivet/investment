"""검증용 부실 결과: 상장폐지, 관리종목 지정, 주가 급락."""
import html
import re
from datetime import date, timedelta

KIND_URL = "https://kind.krx.co.kr/investwarn/delcompany.do"
MARKET_TYPES = {"1": "KOSPI", "2": "KOSDAQ"}
NOT_DISTRESS = ("합병", "신청", "이전상장", "유가증권시장 상장", "존립기간", "존속기간",
                "완전자회사", "예비심사", "지정자문인")


def is_distress_reason(reason: str) -> bool:
    if "파산" in reason or "감사의견" in reason:
        return True
    if "해산" in reason:  # 파산이 아닌 해산은 대개 스팩·리츠 청산
        return False
    return not any(word in reason for word in NOT_DISTRESS)


def parse_delistings(data: bytes, market: str) -> list[tuple[str, date, str, str]]:
    """KIND의 'xls'는 EUC-KR HTML 표다."""
    text = data.decode("cp949", "replace")
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S):
        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        if len(cells) < 5 or "스팩" in cells[1] or "기업인수목적" in cells[1]:
            continue
        out.append((cells[2], date.fromisoformat(cells[3]), cells[4], market))
    if "<td" not in text:
        raise ValueError("KIND 응답에 상장폐지 표가 없음")
    return out


def delistings(session, start: date, end: date) -> list[tuple[str, date, str, str]]:
    out = []
    for market_type, market in MARKET_TYPES.items():
        r = session.post(KIND_URL, timeout=60, headers={"User-Agent": "Mozilla/5.0"}, data={
            "method": "searchDelCompanySub", "forward": "delcompany_down", "currentPageSize": "5000",
            "pageIndex": "1", "orderMode": "2", "orderStat": "D", "searchMode": "",
            "fromDate": str(start), "toDate": str(end), "marketType": market_type})
        r.raise_for_status()
        out += parse_delistings(r.content, market)
    return out


def managed_designations(dart, start: date, end: date) -> list[tuple[str, date]]:
    """거래소 공시(pblntf_ty=I)에서 관리종목 지정만. 회사 미지정 검색은 3개월까지라 분기로 나눈다."""
    out = []
    first = date(start.year, (start.month - 1) // 3 * 3 + 1, 1)
    while first <= end:
        year, month = (first.year + 1, 1) if first.month == 10 else (first.year, first.month + 3)
        following = date(year, month, 1)
        rows = dart.get_pages("list", bgn_de=f"{max(first, start):%Y%m%d}",
                              end_de=f"{min(following - timedelta(1), end):%Y%m%d}", pblntf_ty="I")
        for r in rows:
            name = re.sub(r"\s", "", r.get("report_nm") or "")
            code = (r.get("stock_code") or "").strip()
            if code and "관리종목지정" in name and not any(w in name for w in ("해제", "해소", "우려", "미진행")):
                d = r["rcept_dt"]
                out.append((code, date(int(d[:4]), int(d[4:6]), int(d[6:]))))
        first = following
    return out


def price_drop(prices: list[tuple[date, float]], filed_on: date) -> bool | None:
    """접수 다음 거래일 종가 대비 2년 안에 50% 이상 하락했는가. 판단할 수 없으면 None."""
    horizon = filed_on + timedelta(days=730)
    after = [(d, p) for d, p in prices if d > filed_on]
    if not after or after[0][0] > filed_on + timedelta(days=30):
        return None
    base = after[0][1]
    if any(p <= base * 0.5 for d, p in after[1:] if d <= horizon):
        return True
    return False if after[-1][0] >= horizon - timedelta(days=14) else None
