"""기본 점수(업종 내 상대 비교 + S-RIM)에서 위험 신호를 뺀다. 네트워크를 쓰지 않는다."""
from bisect import bisect_left, bisect_right
from dataclasses import asdict, dataclass
from datetime import date
from statistics import fmean, pstdev

from .models import Candidate, Financials, Result, YearData
from .rules import DEFAULT_PENALTIES, MAX_PENALTY, describe_signal, warning_signals

MIN_PEERS = 10
ROE_YEARS = 7


@dataclass(frozen=True)
class Weights:
    safety_z: float = 200
    safety_ratios: float = 200
    profit_f: float = 150
    profit_stability: float = 150
    price_srim: float = 200
    price_multiples: float = 100


def _div(a, b) -> float | None:
    return a / b if a is not None and b is not None and b > 0 else None


def z_score(y: YearData) -> float | None:
    working = None if None in (y.current_assets, y.current_liabilities) \
        else y.current_assets - y.current_liabilities
    parts = (_div(working, y.assets), _div(y.retained_earnings, y.assets),
             _div(y.operating_income, y.assets), _div(y.equity, y.liabilities))
    if None in parts:
        return None
    return sum(c * v for c, v in zip((6.56, 3.26, 6.72, 1.05), parts))


def f_score(f: Financials) -> int:
    if len(f.years) < 2:
        return 0
    y, p = f.years[0], f.years[1]

    def higher(a, b):
        return a is not None and b is not None and a > b

    def margin(v):
        return None if None in (v.revenue, v.cogs) else _div(v.revenue - v.cogs, v.revenue)

    roa, roa_prev = (_div(v.net_income_controlling, v.assets) for v in (y, p))
    checks = (
        higher(roa, 0),
        higher(y.operating_cash_flow, 0),
        higher(roa, roa_prev),
        higher(y.operating_cash_flow, y.net_income_controlling),
        higher(_div(p.noncurrent_liabilities, p.assets), _div(y.noncurrent_liabilities, y.assets)),
        higher(_div(y.current_assets, y.current_liabilities), _div(p.current_assets, p.current_liabilities)),
        bool(y.assets) and not any(d.year == y.year for d in f.rights_issue_dates),
        higher(margin(y), margin(p)),
        higher(_div(y.revenue, y.assets), _div(p.revenue, p.assets)),
    )
    return sum(checks)


def roe_series(f: Financials) -> list[float]:
    """최신부터 최대 7개년 ROE(지배순이익 / 평균 지배자본). 빈 해를 만나면 거기까지."""
    out = []
    for y, prev in zip(f.years[:ROE_YEARS], f.years[1:ROE_YEARS + 1]):
        if None in (y.equity_controlling, prev.equity_controlling):
            break
        value = _div(y.net_income_controlling, (y.equity_controlling + prev.equity_controlling) / 2)
        if value is None:
            break
        out.append(value)
    return out


def roe_expected(roes: list[float]) -> float | None:
    """최근 해일수록 크게: n개년이면 n, n-1, …, 1."""
    if not roes:
        return None
    n = len(roes)
    return sum((n - i) * r for i, r in enumerate(roes)) / (n * (n + 1) / 2)


def new_money(f: Financials) -> int:
    """최근 사업연도 시작 뒤 늘어난 자본 중 이익잉여금으로 설명되지 않는 금액(증자 등).

    아직 1년을 온전히 일해 보지 않아 과거 ROE를 적용할 근거가 없다.
    """
    if len(f.years) < 2:
        return 0
    now, before = f.current, f.years[1]
    if None in (now.equity_controlling, before.equity_controlling):
        return 0
    earned = 0
    if None not in (now.retained_earnings, before.retained_earnings):
        earned = now.retained_earnings - before.retained_earnings
    raised = now.equity_controlling - before.equity_controlling - earned
    return min(max(raised, 0), max(now.equity_controlling, 0))


def srim_value(f: Financials, rate: float, w: float = 0.8) -> float | None:
    roe = roe_expected(roe_series(f))
    if roe is None:
        return None
    book = f.current.equity_controlling
    # 새 돈은 원금만: 초과수익(손실)은 원래 있던 자본에만 붙인다
    return book + (book - new_money(f)) * (roe - rate) * w / (1 + rate - w)


def srim_points(market_cap: float, value: float | None) -> float:
    if value is None or value <= 0:
        return 0.0
    return min(1.0, max(0.0, 2 - market_cap / value))


def percentiles(values: dict[str, float | None], higher_is_better: bool) -> dict[str, float]:
    """1.0이 가장 좋다. 값이 없으면 0."""
    known = sorted(v if higher_is_better else -v for v in values.values() if v is not None)
    out = {}
    for key, v in values.items():
        if v is None:
            out[key] = 0.0
            continue
        v = v if higher_is_better else -v
        # 동점은 같은 값, 최고값은 1.0
        out[key] = (bisect_left(known, v) + bisect_right(known, v) + 1) / 2 / len(known)
    return out


def _compare_cap(c: Candidate) -> float | None:
    if c.stock.market_cap is None:
        return None
    cap = c.stock.market_cap + c.preferred_cap
    f = c.fin
    if f.issued_shares and f.treasury_shares is not None:
        cap *= 1 - f.treasury_shares / f.issued_shares
    return cap


def _metrics(c: Candidate) -> dict[str, float | None]:
    y, now = c.fin.years[0], c.fin.current
    roes = roe_series(c.fin)
    coverage = _div(y.operating_income, y.interest_expense)
    if y.interest_expense == 0 and (y.operating_income or 0) > 0:
        coverage = float("inf")
    cap = _compare_cap(c)
    return {
        "z": z_score(now),
        "debt": _div(now.liabilities, now.equity),
        "current": _div(now.current_assets, now.current_liabilities),
        "coverage": coverage,
        "roe_mean": roe_expected(roes),
        "roe_std": pstdev(roes) if len(roes) > 1 else None,
        "cash": _div(y.operating_cash_flow, y.operating_income),
        "pbr": _div(cap, now.equity_controlling),
        "per": _div(cap, y.net_income_controlling),
    }


HIGHER_IS_BETTER = {"z": True, "debt": False, "current": True, "coverage": True, "roe_mean": True,
                    "roe_std": False, "cash": True, "pbr": False, "per": False}


def score(items: list[Candidate], rate: float, as_of: date, weights: Weights = Weights(),
          penalties: dict[str, int] = DEFAULT_PENALTIES) -> list[Result]:
    metrics = {c.stock.code: _metrics(c) for c in items}
    by_sector, by_market = {}, {}
    for c in items:
        by_sector.setdefault(c.sector, []).append(c.stock.code)
        by_market.setdefault(c.stock.market, []).append(c.stock.code)

    cache = {}

    def rank(c: Candidate, name: str) -> float:
        sector = by_sector[c.sector]
        key = ("s", c.sector, name) if len(sector) >= MIN_PEERS else ("m", c.stock.market, name)
        if key not in cache:
            codes = sector if key[0] == "s" else by_market[c.stock.market]
            cache[key] = percentiles({k: metrics[k][name] for k in codes}, HIGHER_IS_BETTER[name])
        return cache[key][c.stock.code]

    results = []
    for c in items:
        areas = {
            "safety_z": rank(c, "z"),
            "safety_ratios": fmean(rank(c, n) for n in ("debt", "current", "coverage")),
            "profit_f": f_score(c.fin) / 9,
            "profit_stability": fmean(rank(c, n) for n in ("roe_mean", "roe_std", "cash")),
            "price_srim": 0.0 if (cap := _compare_cap(c)) is None
            else srim_points(cap, srim_value(c.fin, rate)),
            "price_multiples": fmean(rank(c, n) for n in ("pbr", "per")),
        }
        areas = {name: round(share * asdict(weights)[name], 1) for name, share in areas.items()}
        signals = warning_signals(c.fin, as_of)
        penalty = min(sum(penalties.get(s, 0) for s in signals), MAX_PENALTY)
        total = round(min(1000, max(0, sum(areas.values()) - penalty)))
        results.append(Result(
            c.stock.code, c.stock.name, total, "scored", [describe_signal(s, c.fin) for s in signals],
            areas, as_of, c.fin.years[0].year, c.fin.filed_on,
            {k: round(v, 4) if v is not None and v != float("inf") else v
             for k, v in metrics[c.stock.code].items()}))
    return sorted(results, key=lambda r: (-r.score, r.code))
