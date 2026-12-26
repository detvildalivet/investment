"""탈락 기준과 위험 신호. 네트워크를 쓰지 않는다.

shortcut: 상장규정 수치는 2026-12-26에 확인한 2차 자료(언론·법무법인 안내) 기준이다.
law.krx.co.kr 상장규정 원문과의 대조는 아직 하지 않았다.
"""
from datetime import date

from .models import Financials

EOK = 100_000_000
# 시장: (적용 시작 사업연도, 매출액 기준) — 최신이 먼저
MIN_REVENUE = {
    "KOSPI": ((2029, 300 * EOK), (2028, 200 * EOK), (2027, 100 * EOK), (0, 50 * EOK)),
    "KOSDAQ": ((2029, 100 * EOK), (2028, 75 * EOK), (2027, 50 * EOK), (0, 30 * EOK)),
}
REVENUE_EXEMPT_CAP = {"KOSPI": 1000 * EOK, "KOSDAQ": 600 * EOK}
CORE = ("equity", "assets", "capital_stock", "revenue", "operating_income", "operating_cash_flow")

DEFAULT_PENALTIES = dict.fromkeys((
    "op_loss_3y", "profit_negative_cfo", "going_concern", "current_ratio_low", "rights_issues",
    "owner_changes", "receivables_up", "cogs_high", "q4_spike"), 50)
MAX_PENALTY = 300


def disqualify(f: Financials, market: str,
               market_cap: int | None = None) -> tuple[str, list[str]] | None:
    if not f.years:
        return "unavailable", ["사업보고서 없음"]
    if f.currency != "KRW":  # 원화 시총·기준과 비교할 수 없다
        return "unavailable", [f"재무제표 통화가 {f.currency}"]
    y = f.years[0]
    reasons = []

    now = f.current
    equity = now.equity_controlling
    if any(v is not None and v <= 0 for v in (equity, now.equity)):
        reasons.append("자본총계가 0 이하")
    elif now.capital_stock and equity is not None and (now.capital_stock - equity) / now.capital_stock >= 0.5:
        reasons.append(f"자본잠식률 {(now.capital_stock - equity) / now.capital_stock:.1%} (50% 이상)")
    if f.half_equity is not None and f.half_equity <= 0:
        reasons.append("반기 완전자본잠식")
    if market == "KOSDAQ":
        big_losses = sum(1 for v in f.years[:3]
                         if v.pretax_income_continuing is not None and v.equity is not None
                         and v.pretax_income_continuing < 0
                         and -v.pretax_income_continuing > 0.5 * v.equity)
        if big_losses >= 2:
            reasons.append("법인세차감전손실이 자기자본 50% 초과인 해가 3년 중 2회 이상")
    exempt = market_cap is not None and market_cap >= REVENUE_EXEMPT_CAP[market]
    threshold = next(v for since, v in MIN_REVENUE[market] if y.year >= since)
    if not exempt and y.revenue is not None and y.revenue < threshold:
        reasons.append(f"매출액 {y.revenue / EOK:,.0f}억 원 ({threshold // EOK}억 원 미만)")
    if f.audit_opinion and not f.audit_opinion.startswith("적정"):
        reasons.append(f"감사의견 {f.audit_opinion}")
    if reasons:
        return "excluded", reasons

    missing = [name for name in CORE if getattr(y, name) is None]
    if f.audit_opinion is None:
        missing.append("audit_opinion")
    if missing:
        return "unavailable", [f"핵심 데이터 없음: {', '.join(missing)}"]
    return None


def describe_signal(signal: str, f: Financials) -> str:
    """감점 사유를 근거 수치와 함께 사람이 읽는 말로."""
    y = f.years[0]
    prev = f.years[1] if len(f.years) > 1 else y

    def eok(v):
        return "?" if v is None else f"{v / EOK:,.0f}억"

    def pct(a, b):
        return "?" if a is None or not b else f"{a / b:.1%}"

    q4 = None if None in (y.revenue, f.revenue_9m) else y.revenue - f.revenue_9m
    avg = None if f.revenue_9m is None else f.revenue_9m / 3
    return {
        "op_loss_3y": f"별도 영업손실 3년 연속 ({', '.join(map(eok, f.separate_operating_income))})",
        "profit_negative_cfo": f"순이익 {eok(y.net_income_controlling)}인데 영업현금흐름 {eok(y.operating_cash_flow)}",
        "going_concern": "감사보고서에 계속기업 불확실성",
        "current_ratio_low": f"유동비율 {pct(f.current.current_assets, f.current.current_liabilities)} (100% 미만)",
        "rights_issues": f"최근 3년 유상증자 2회 이상 ({', '.join(map(str, f.rights_issue_dates))})",
        "owner_changes": f"최근 3년 최대주주 변동 2회 이상 ({', '.join(map(str, f.owner_change_dates))})",
        "receivables_up": f"매출 {eok(prev.revenue)}→{eok(y.revenue)} 감소, 매출채권 {eok(prev.receivables)}→{eok(y.receivables)} 증가",
        "cogs_high": f"매출원가율 {pct(y.cogs, y.revenue)} (95% 이상)",
        "q4_spike": f"4분기 매출 {eok(q4)}, 앞선 분기 평균 {eok(avg)}의 1.5배 이상",
    }.get(signal, signal)


def warning_signals(f: Financials, as_of: date) -> list[str]:
    if not f.years:
        return []
    y = f.years[0]
    prev = f.years[1] if len(f.years) > 1 else None
    since = date(as_of.year - 3, as_of.month, min(as_of.day, 28))
    found = []

    def add(signal: str, condition) -> None:
        if condition:
            found.append(signal)

    def known(*values) -> bool:
        return all(v is not None for v in values)

    sep = f.separate_operating_income[:3]
    add("op_loss_3y", len(sep) == 3 and known(*sep) and all(v < 0 for v in sep))
    add("profit_negative_cfo", known(y.net_income_controlling, y.operating_cash_flow)
        and y.net_income_controlling > 0 and y.operating_cash_flow < 0)
    add("going_concern", f.going_concern)
    now = f.current
    add("current_ratio_low", known(now.current_assets, now.current_liabilities)
        and now.current_assets < now.current_liabilities)
    add("rights_issues", sum(d >= since for d in f.rights_issue_dates) >= 2)
    add("owner_changes", sum(d >= since for d in f.owner_change_dates) >= 2)
    add("receivables_up", prev and known(y.revenue, prev.revenue, y.receivables, prev.receivables)
        and y.revenue < prev.revenue and y.receivables > prev.receivables)
    add("cogs_high", known(y.cogs, y.revenue) and y.revenue > 0 and y.cogs / y.revenue >= 0.95)
    add("q4_spike", known(y.revenue, f.revenue_9m) and f.revenue_9m > 0
        and y.revenue - f.revenue_9m >= 1.5 * f.revenue_9m / 3)
    return found
