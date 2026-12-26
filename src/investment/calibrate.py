"""과거 데이터로 감점 폭과 배점을 검증한다. 기본값은 바꾸지 않고 보고서만 만든다.

uv run --env-file .env python -m investment.calibrate
"""
import os
import sys
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from statistics import fmean

import requests

from .dart import Dart, DartError, DartLimitError, DartUnavailableError
from .financials import load_financials
from .models import Candidate, Financials, Stock
from .nh import NH, NHError
from .outcomes import delistings, is_distress_reason, managed_designations, price_drop
from .prices import download_master, parse_master
from .rates import RateError, bbb_minus_rate
from .rules import DEFAULT_PENALTIES, MAX_PENALTY, disqualify, warning_signals
from .score import Weights, score
from .universe import is_financial, is_fund, sector_of

TRAIN_YEARS = range(2016, 2022)  # 그 뒤 연도는 모두 확인 구간
PRICE_AREAS = ("price_srim", "price_multiples")
OUTCOMES = ("delisted", "managed", "drop", "any")
DATA = Path("data")


def study_years(today: date) -> list[int]:
    """결과를 2년 지켜볼 수 있었던 사업연도까지. 보고서는 이듬해 4월 1일 전에 접수된다고 본다."""
    last = today.year - (3 if today >= date(today.year, 4, 1) else 4)
    return list(range(TRAIN_YEARS[0], last + 1))


@dataclass(frozen=True)
class Row:
    stock: Stock  # market_cap은 당시 값, 과거 주가가 없으면 None
    sector: str
    fin: Financials
    label: dict[str, bool] | None


def auc(scores: list[float], labels: list[bool]) -> float | None:
    """부실 행의 점수가 정상 행보다 높을 확률. 한쪽이 없으면 None."""
    positives = sum(labels)
    negatives = len(labels) - positives
    if not positives or not negatives:
        return None
    ordered = sorted(zip(scores, labels))
    rank_sum, i = 0.0, 0
    while i < len(ordered):
        j = i
        while j < len(ordered) and ordered[j][0] == ordered[i][0]:
            j += 1
        rank_sum += (i + j + 1) / 2 * sum(y for _, y in ordered[i:j])
        i = j
    return (rank_sum - positives * (positives + 1) / 2) / (positives * negatives)


def fit_penalties(signals_per_row: list[list[str]], labels: list[bool]) -> dict[str, int]:
    base = fmean(labels)
    lifts = {}
    for signal in DEFAULT_PENALTIES:
        hit = [y for s, y in zip(signals_per_row, labels) if signal in s]
        lifts[signal] = max(fmean(hit) - base, 0) if hit else 0
    positive = [v for v in lifts.values() if v > 0]
    mean = fmean(positive) if positive else 1
    return {s: min(100, round(50 * v / mean)) for s, v in lifts.items()}


def fit_weights(area_scores: list[dict], labels: list[bool], start: Weights) -> Weights:
    """area_scores는 영역별 0..1 (높을수록 좋음), 값이 없으면 None."""
    power = {}
    for name in asdict(start):
        pairs = [(-a[name], y) for a, y in zip(area_scores, labels) if a[name] is not None]
        value = auc([p for p, _ in pairs], [y for _, y in pairs])
        power[name] = max((value or 0.5) - 0.5, 0)
    total = sum(power.values())
    if not total:
        return start
    return Weights(**{name: 1000 * v / total for name, v in power.items()})


def label(filed_on: date, delisted: list[date], managed: list[date], drop: bool | None,
          today: date) -> dict[str, bool] | None:
    horizon = filed_on + timedelta(days=730)
    got = {
        "delisted": any(filed_on < d <= horizon for d in delisted),
        "managed": any(filed_on < d <= horizon for d in managed),
        "drop": bool(drop),
    }
    got["any"] = any(got.values())
    # 2년이 지났어도 주가를 모르면 급락 여부를 알 수 없으므로 정상으로 치지 않는다
    return got if got["any"] or (horizon <= today and drop is not None) else None


def company_rows(dart, code: str, name: str, market: str, corp: str, years) -> list[Row]:
    """사업연도별 한 행. 각 행은 그 보고서 접수일에 알 수 있던 정보만 담는다."""
    induty = (dart.get("company", corp_code=corp) or {}).get("induty_code") or ""
    if not induty or is_financial(induty):
        return []
    rows, seen = [], set()
    for year in years:
        latest = load_financials(dart, corp, date(year + 1, 12, 31))
        if not latest.years or latest.years[0].year in seen:
            continue
        fin = load_financials(dart, corp, latest.filed_on)
        if not fin.years or fin.years[0].year not in years:
            continue
        seen.add(fin.years[0].year)
        stock = Stock(code, name, market, None, None, False, False, False, "0")
        rows.append(Row(stock, sector_of(induty), fin, None))
    return rows


def evaluate(rows: list[Row], rates: dict[int, float], weights: Weights,
             penalties: dict[str, int]) -> list[dict]:
    """행마다 {total, areas(0..1), signals}. 사업연도 안에서 업종 상대 비교를 한다."""
    by_year = {}
    for i, r in enumerate(rows):
        by_year.setdefault(r.fin.years[0].year, []).append(i)
    out = [None] * len(rows)
    for year, indexes in by_year.items():
        as_of = date(year + 1, 4, 1)
        items = [Candidate(replace(rows[i].stock, code=str(i)), rows[i].sector, rows[i].fin, 0)
                 for i in indexes]
        unit = Weights(**dict.fromkeys(asdict(weights), 1000))
        for result in score(items, rates[year], as_of, unit, {}):
            i = int(result.code)
            areas = {name: value / 1000 for name, value in result.areas.items()}
            if rows[i].stock.market_cap is None:
                areas |= dict.fromkeys(PRICE_AREAS)
            out[i] = {"areas": areas, "signals": warning_signals(rows[i].fin, as_of)}
        # 주가가 없는 행(상장폐지)은 가격 영역에 그 해 평균을 줘서 불리하지 않게 한다
        neutral = {}
        for name in PRICE_AREAS:
            known = [out[i]["areas"][name] for i in indexes if out[i]["areas"][name] is not None]
            neutral[name] = fmean(known) if known else 0
        for i in indexes:
            areas = out[i]["areas"]
            base = sum((neutral[n] if v is None else v) * asdict(weights)[n] for n, v in areas.items())
            penalty = min(sum(penalties.get(s, 0) for s in out[i]["signals"]), MAX_PENALTY)
            out[i]["total"] = min(1000, max(0, base - penalty))
    return out


def _total_auc(rows, rates, weights, penalties, outcome="any") -> float | None:
    scored = evaluate(rows, rates, weights, penalties)
    return auc([-s["total"] for s in scored], [r.label[outcome] for r in rows])


def _deciles(rows, rates, weights, penalties) -> list[dict]:
    scored = evaluate(rows, rates, weights, penalties)
    ordered = sorted(range(len(rows)), key=lambda i: scored[i]["total"])
    out = []
    for d in range(10):
        part = ordered[len(ordered) * d // 10:len(ordered) * (d + 1) // 10]
        if part:
            out.append({o: fmean(rows[i].label[o] for i in part) for o in OUTCOMES} | {
                "n": len(part), "low": scored[part[0]]["total"], "high": scored[part[-1]]["total"]})
    return out


def calibrate(rows: list[Row], rates: dict[int, float]) -> dict:
    train = [r for r in rows if r.fin.years[0].year in TRAIN_YEARS]
    valid = [r for r in rows if r.fin.years[0].year > TRAIN_YEARS[-1]]
    start = Weights()
    scored = evaluate(train, rates, start, DEFAULT_PENALTIES)
    labels = [r.label["any"] for r in train]
    penalties = fit_penalties([s["signals"] for s in scored], labels)
    weights = fit_weights([s["areas"] for s in scored], labels, start)
    before = _total_auc(valid, rates, start, DEFAULT_PENALTIES)
    after = _total_auc(valid, rates, weights, penalties)
    adopted = before is not None and after is not None and after >= before

    chosen = (weights, penalties) if adopted else (start, dict(DEFAULT_PENALTIES))
    return {
        "adopted": adopted, "weights": chosen[0], "penalties": chosen[1],
        "fitted_weights": weights, "fitted_penalties": penalties,
        "valid_auc_before": before, "valid_auc_after": after,
        "deciles_before": _deciles(valid, rates, start, DEFAULT_PENALTIES),
        "deciles_after": _deciles(valid, rates, weights, penalties),
        "rows": len(rows), "train": len(train), "valid": len(valid),
        "no_price": sum(r.stock.market_cap is None for r in rows),
        "rates_by_outcome": {o: fmean(r.label[o] for r in rows) for o in OUTCOMES},
        "auc_by_outcome": {o: _total_auc(valid, rates, *chosen, outcome=o) for o in OUTCOMES},
    }


def report(result: dict, notes: dict[str, int] | None = None) -> str:
    def fmt(v):
        return "-" if v is None else f"{v:.3f}"

    lines = [
        "# 점수 검증 보고서", "",
        f"- 행: {result['rows']} (학습 {result['train']}, 확인 {result['valid']})",
        f"- 과거 주가가 없는 행: {result['no_price']}",
        *(f"- {k}: {v}" for k, v in (notes or {}).items()),
        f"- 확인 기간 AUC: 시작값 {fmt(result['valid_auc_before'])} → 조정값 {fmt(result['valid_auc_after'])}",
        f"- 결론: {'조정값 채택 가능' if result['adopted'] else '시작값 유지'}",
        "", "## 결과 종류별", "", "| 결과 | 발생률 | 확인 기간 AUC |", "|---|---|---|",
        *(f"| {o} | {result['rates_by_outcome'][o]:.1%} | {fmt(result['auc_by_outcome'][o])} |"
          for o in OUTCOMES),
        *(line for title, key in (("시작값", "deciles_before"), ("조정값", "deciles_after"))
          for line in (
              "", f"## 확인 기간 10분위: {title} (1이 가장 낮은 점수)", "",
              "| 분위 | 점수 | 행 | " + " | ".join(OUTCOMES) + " |", "|---" * 7 + "|",
              *(f"| {i} | {d['low']:.0f}~{d['high']:.0f} | {d['n']} | "
                + " | ".join(f"{d[o]:.1%}" for o in OUTCOMES) + " |"
                for i, d in enumerate(result[key], 1)))),
        "", "## 값", "", "| 항목 | 시작 | 조정 |", "|---|---|---|",
        *(f"| {k} | {v:.0f} | {asdict(result['fitted_weights'])[k]:.0f} |"
          for k, v in asdict(Weights()).items()),
        *(f"| {k} | {v} | {result['fitted_penalties'][k]} |" for k, v in DEFAULT_PENALTIES.items()),
        "", "## 한계", "",
        "- 가격 영역은 상장이 유지된 종목의 주가로만 검증했다(생존 종목 편향).",
        "- 정정 공시가 있으면 DART는 정정본을 주므로 일부 행에 접수 이후 정보가 섞일 수 있다.",
        "- 과거 시가총액은 접수 다음 거래일 보정 종가 × 현재 보통주 상장주식 수인 근사값이다(우선주 제외). "
        "그 뒤 유상증자를 한 회사는 과거 시총이 실제보다 크게 잡힌다.",
    ]
    return "\n".join(lines) + "\n"


def collect(dart: Dart, nh: NH, today: date) -> tuple[list[Row], dict[str, int]]:
    """전 종목의 과거 행을 모은다. 응답은 캐시되므로 중단 후 다시 실행하면 이어간다."""
    years = study_years(today)
    gone = delistings(requests.Session(), date(years[0], 1, 1), today)
    master = parse_master(download_master(DATA))
    companies = {s.code: (s.name, s.market) for s in master
                 if s.code.endswith("0") and not is_fund(s) and "스팩" not in s.name}
    # NH 종가는 오늘 기준 보정값이라 주식 수도 오늘 것(마스터 시총 / 전일 종가, 보통주)을 써야 한다
    listed_shares = {s.code: s.market_cap / s.prev_close for s in master if s.market_cap and s.prev_close}
    listed = set(companies)
    delisted_at = {}
    for code, day, reason, market in gone:
        companies.setdefault(code, (code, market))
        if is_distress_reason(reason):
            delisted_at.setdefault(code, []).append(day)
    managed_at = {}
    for code, day in managed_designations(dart, date(years[0] + 1, 1, 1), today):
        managed_at.setdefault(code, []).append(day)

    # 지금도 상장돼 있으면(이전 상장 등) 주가를 받는다
    delisted_codes = {g[0] for g in gone} - listed
    corp_codes = dart.corp_codes()
    rows, notes = [], dict.fromkeys(("DART 고유번호 없음", "수집 실패 종목", "탈락 또는 평가 불가 행",
                                     "결과를 알 수 없는 행", "주가 조회 실패",
                                     "보고서가 없거나 정정 접수로 빠진 사업연도"), 0)
    unavailable = 0
    price_failures = 0
    for n, (code, (name, market)) in enumerate(sorted(companies.items()), 1):
        if n % 100 == 0:
            print(f"{n}/{len(companies)}", file=sys.stderr)
        if code not in corp_codes:
            notes["DART 고유번호 없음"] += 1
            continue
        try:
            history = company_rows(dart, code, name, market, corp_codes[code], years)
        except DartLimitError:
            raise
        except DartUnavailableError:
            unavailable += 1
            continue
        except (DartError, KeyError, ValueError):
            notes["수집 실패 종목"] += 1
            continue
        notes["보고서가 없거나 정정 접수로 빠진 사업연도"] += len(years) - len(history)
        shares = listed_shares.get(code)
        for r in history:
            if disqualify(r.fin, market):
                notes["탈락 또는 평가 불가 행"] += 1
                continue
            filed, drop, cap = r.fin.filed_on, None, None
            if code not in delisted_codes:
                try:
                    prices = nh.daily_prices(code, filed + timedelta(1),
                                             min(today, filed + timedelta(730)))
                    price_failures = 0
                except NHError:
                    prices = []
                    notes["주가 조회 실패"] += 1
                    price_failures += 1
                    if price_failures >= 20:  # 키 오류 등은 조용히 넘기지 않는다
                        raise
                drop = price_drop(prices, filed)
                if prices and shares:
                    cap = int(prices[0][1] * shares)
            got = label(filed, delisted_at.get(code, []), managed_at.get(code, []), drop, today)
            if got is None:
                notes["결과를 알 수 없는 행"] += 1
                continue
            rows.append(replace(r, stock=replace(r.stock, market_cap=cap), label=got))
    if unavailable:
        raise DartUnavailableError(f"{unavailable}개 회사를 일시 장애로 수집하지 못했습니다. 다시 실행하세요")
    return rows, notes


def main() -> int:
    keys = ("DART_API_KEY", "ECOS_API_KEY", "NHPLUG_APP_KEY", "NHPLUG_APP_SECRET")
    missing = [k for k in keys if not os.environ.get(k)]
    if missing:
        print(f".env에 키가 필요합니다: {', '.join(missing)}", file=sys.stderr)
        return 2
    today = date.today()
    dart = Dart(os.environ["DART_API_KEY"], DATA / "dart.db")
    nh = NH(os.environ["NHPLUG_APP_KEY"], os.environ["NHPLUG_APP_SECRET"], DATA / "nh.db")
    try:
        rates = {y: bbb_minus_rate(os.environ["ECOS_API_KEY"], date(y + 1, 4, 1))
                 for y in study_years(today)}
        rows, notes = collect(dart, nh, today)
    except DartLimitError:
        print("DART 일일 한도에 걸렸습니다. 내일 다시 실행하면 이어서 수집합니다.", file=sys.stderr)
        return 1
    except (DartError, NHError, RateError, requests.RequestException, ValueError) as e:
        print(f"실행 실패: {e}", file=sys.stderr)
        return 1
    result = calibrate(rows, rates)
    path = DATA / "calibration_report.md"
    path.write_text(report(result, notes), encoding="utf-8")
    print(f"저장: {path}. 기본값은 바뀌지 않았습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
