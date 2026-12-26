"""채점 대상 선정."""
from .models import Stock

MIN_MARKET_CAP = 100_000_000_000
# 코스피에서만 리츠, ETF, 선박투자, 인프라. 코스닥의 같은 코드는 외국기업, 우량기업 등이다
EXCLUDED_KINDS = {"6", "8", "9", "A"}
HOLDING_COMPANY = "64992"


def is_fund(stock: Stock) -> bool:
    return stock.market == "KOSPI" and stock.kind in EXCLUDED_KINDS


def is_candidate(stock: Stock, min_cap: int = MIN_MARKET_CAP) -> bool:
    return (stock.code.endswith("0") and "스팩" not in stock.name
            and not is_fund(stock)
            and not (stock.managed or stock.halted or stock.liquidating)
            and stock.market_cap is not None and stock.market_cap >= min_cap)


def is_financial(induty_code: str) -> bool:
    return induty_code[:2] in ("64", "65", "66") and induty_code != HOLDING_COMPANY


def sector_of(induty_code: str) -> str:
    return induty_code[:2]
