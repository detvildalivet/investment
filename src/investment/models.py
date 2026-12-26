from dataclasses import dataclass, field, replace
from datetime import date


@dataclass(frozen=True)
class Stock:
    code: str
    name: str
    market: str  # "KOSPI" | "KOSDAQ"
    prev_close: int | None
    market_cap: int | None  # 원
    managed: bool
    halted: bool
    liquidating: bool
    kind: str  # 마스터의 venture 코드


@dataclass(frozen=True)
class YearData:
    year: int
    assets: int | None = None
    liabilities: int | None = None
    equity: int | None = None
    equity_controlling: int | None = None
    capital_stock: int | None = None
    current_assets: int | None = None
    current_liabilities: int | None = None
    noncurrent_liabilities: int | None = None
    retained_earnings: int | None = None
    receivables: int | None = None
    revenue: int | None = None
    cogs: int | None = None
    operating_income: int | None = None
    interest_expense: int | None = None
    pretax_income_continuing: int | None = None
    net_income_controlling: int | None = None
    operating_cash_flow: int | None = None


BALANCE = ("assets", "liabilities", "equity", "equity_controlling", "capital_stock", "current_assets",
           "current_liabilities", "noncurrent_liabilities", "retained_earnings", "receivables")


@dataclass(frozen=True)
class Financials:
    corp_code: str
    years: list[YearData]  # 연결 우선, [0]이 최신
    separate_operating_income: list[int | None] = field(default_factory=list)
    revenue_9m: int | None = None
    half_equity: int | None = None
    half_capital_stock: int | None = None
    audit_opinion: str | None = None
    going_concern: bool = False
    rights_issue_dates: list[date] = field(default_factory=list)
    owner_change_dates: list[date] = field(default_factory=list)
    treasury_shares: int | None = None
    issued_shares: int | None = None
    filed_on: date | None = None
    currency: str = "KRW"
    latest: YearData | None = None  # 연간 보고서 뒤에 나온 분기·반기 보고서

    @property
    def current(self) -> YearData:
        """최신 재무상태표를 반영한 값. 손익·현금흐름은 연간 그대로다."""
        y = self.years[0]
        # 일부만 새 값이면 시점이 섞이므로 통째로 연간 값을 쓴다
        if not self.latest or any(getattr(y, k) is not None and getattr(self.latest, k) is None
                                  for k in BALANCE):
            return y
        return replace(y, **{k: getattr(self.latest, k) for k in BALANCE})


@dataclass(frozen=True)
class Result:
    code: str
    name: str
    score: int | None
    status: str  # "scored" | "excluded" | "unavailable"
    reasons: list[str]
    areas: dict[str, float]
    as_of: date
    fiscal_year: int | None = None
    filed_on: date | None = None
    metrics: dict[str, float | None] = field(default_factory=dict)  # 점수의 근거 수치


@dataclass(frozen=True)
class Candidate:
    stock: Stock
    sector: str
    fin: Financials
    preferred_cap: int
