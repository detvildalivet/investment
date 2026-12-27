"""수집과 계산을 잇는다."""
import os
from datetime import date
from pathlib import Path

from .dart import Dart, DartError, DartLimitError
from .financials import FIRST_YEAR, load_financials
from .models import Candidate, Result, Stock
from .prices import download_master, parse_master, preferred_market_cap
from .rates import bbb_minus_rate
from .rules import disqualify
from .score import score
from .universe import HOLDING_COMPANY, is_candidate, is_financial, sector_of

LIMIT_REASON = "DART 일일 한도"
FAILED_PREFIX = "수집 실패"
NEW_LISTING = "신규 상장: 첫 사업보고서 전"


def is_complete(results: list[Result]) -> bool:
    """False면 일부 종목을 수집하지 못해 업종 내 비교가 불완전하다. 매매 판단에 쓰지 말 것."""
    return not any(reason == LIMIT_REASON or reason.startswith(FAILED_PREFIX)
                   for r in results for reason in r.reasons)


def score_universe(as_of: date | None = None, data_dir: Path = Path("data")) -> list[Result]:
    """점수순 결과. DART_API_KEY 환경변수가 필요하다(ECOS_API_KEY는 선택).

    shortcut: 종목과 시총은 항상 최신 마스터 파일 기준이다. 과거 시점 평가는 calibrate가 맡는다.
    """
    as_of = as_of or date.today()
    data_dir = Path(data_dir)
    dart = Dart(os.environ["DART_API_KEY"], data_dir / "dart.db")
    stocks = parse_master(download_master(data_dir))
    return run(dart, stocks, bbb_minus_rate(os.environ.get("ECOS_API_KEY"), as_of), as_of)


def run(dart, stocks: list[Stock], rate: float, as_of: date) -> list[Result]:
    corp_codes = dart.corp_codes()
    items, others, limited = [], [], False

    def skip(stock, status, reasons):
        others.append(Result(stock.code, stock.name, None, status, reasons, {}, as_of))

    for stock in sorted(filter(is_candidate, stocks), key=lambda s: s.code):
        if limited:
            skip(stock, "unavailable", [LIMIT_REASON])
            continue
        corp = corp_codes.get(stock.code)
        if not corp:
            skip(stock, "unavailable", ["DART 고유번호 없음"])
            continue
        try:
            induty = (dart.get("company", corp_code=corp) or {}).get("induty_code") or ""
            if is_financial(induty):
                continue
            fin = load_financials(dart, corp, as_of)
            # 상장 전 연도는 감사보고서뿐이라 재무 API에 없다
            new_listing = not fin.years and not dart.get_pages(
                "list", corp_code=corp, bgn_de=f"{FIRST_YEAR}0101", end_de=f"{as_of:%Y%m%d}",
                pblntf_detail_ty="A001")
        except DartLimitError:
            limited = True
            skip(stock, "unavailable", [LIMIT_REASON])
            continue
        except (DartError, KeyError, ValueError) as e:
            skip(stock, "unavailable", [f"{FAILED_PREFIX}: {e}"])
            continue
        latest = fin.years[0] if fin.years else None
        # 금융지주는 지주회사 업종코드지만 재무제표에 매출액·유동자산이 없다
        if induty == HOLDING_COMPANY and latest and latest.revenue is None and latest.current_assets is None:
            continue
        verdict = disqualify(fin, stock.market, stock.market_cap)
        if new_listing:
            skip(stock, "unavailable", [NEW_LISTING])
        elif verdict:
            skip(stock, *verdict)
        elif not induty:
            skip(stock, "unavailable", ["업종코드 없음"])
        else:
            items.append(Candidate(stock, sector_of(induty), fin,
                                   preferred_market_cap(stocks, stock.code)))
    return score(items, rate, as_of) + others
