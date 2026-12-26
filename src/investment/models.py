from dataclasses import dataclass, field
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
