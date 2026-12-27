"""OpenDART 응답을 Financials로 조립한다. 값이 없으면 0이 아니라 None."""
import re
from datetime import date

from .models import Financials, YearData

ANNUAL, HALF, Q3 = "11011", "11012", "11014"
STATEMENTS = "fnlttSinglAcntAll"
FIRST_YEAR = 2015  # DART 재무제표 API 제공 시작
BS, PL, CF = ("BS",), ("IS", "CIS"), ("CF",)

# 필드: (표, account_id 후보, 계정명 후보). 앞에 있는 후보가 우선.
ACCOUNTS = {
    "assets": (BS, ("ifrs-full_Assets",), ("자산총계",)),
    "liabilities": (BS, ("ifrs-full_Liabilities",), ("부채총계",)),
    "equity": (BS, ("ifrs-full_Equity",), ("자본총계",)),
    "equity_controlling": (BS, ("ifrs-full_EquityAttributableToOwnersOfParent",),
                           ("지배기업의소유주에게귀속되는자본", "지배기업소유주지분")),
    "capital_stock": (BS, ("ifrs-full_IssuedCapital", "dart_IssuedCapitalOfCommonStock",
                           "ifrs-full_IssuedCapitalOrdinaryShares"), ("자본금", "보통주자본금", "자본금,보통주")),
    "current_assets": (BS, ("ifrs-full_CurrentAssets",), ("유동자산",)),
    "current_liabilities": (BS, ("ifrs-full_CurrentLiabilities",), ("유동부채",)),
    "noncurrent_liabilities": (BS, ("ifrs-full_NoncurrentLiabilities",), ("비유동부채",)),
    "retained_earnings": (BS, ("ifrs-full_RetainedEarnings",), ("이익잉여금", "이익잉여금(결손금)", "결손금")),
    "receivables": (BS, ("ifrs-full_CurrentTradeReceivables", "dart_ShortTermTradeReceivable",
                         "ifrs-full_TradeAndOtherCurrentReceivables"), ("매출채권", "매출채권및기타채권")),
    "revenue": (PL, ("ifrs-full_Revenue",), ("매출액", "수익(매출액)", "영업수익")),
    "cogs": (PL, ("ifrs-full_CostOfSales",), ("매출원가",)),
    "operating_income": (PL, ("dart_OperatingIncomeLoss",), ("영업이익", "영업이익(손실)")),
    # 이자비용 계정이 없으면 현금흐름표의 이자 지급액. 금융비용은 환손실이 섞여 마지막에 쓴다
    "interest_expense": (PL + CF, ("ifrs-full_InterestExpense",
                                   "ifrs-full_InterestPaidClassifiedAsOperatingActivities",
                                   "ifrs-full_FinanceCosts"),
                         ("이자비용", "이자의지급", "이자지급", "금융비용", "금융원가")),
    "pretax_income_continuing": (PL, ("ifrs-full_ProfitLossBeforeTax",),
                                 ("법인세비용차감전순이익", "법인세비용차감전순이익(손실)")),
    "net_income_controlling": (PL, ("ifrs-full_ProfitLossAttributableToOwnersOfParent",
                                    "ifrs-full_ProfitLoss"), ("당기순이익", "당기순이익(손실)")),
    "operating_cash_flow": (CF, ("ifrs-full_CashFlowsFromUsedInOperatingActivities",),
                            ("영업활동현금흐름", "영업활동으로인한현금흐름")),
}


def parse_amount(s: str | None) -> int | None:
    text = (s or "").replace(",", "").strip()
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    return int(text) if re.fullmatch(r"-?\d+", text) else None


def _date(s: str | None) -> date | None:
    digits = re.sub(r"\D", "", s or "")
    if len(digits) != 8:
        return None
    try:
        return date(int(digits[:4]), int(digits[4:6]), int(digits[6:]))
    except ValueError:
        return None


def _find(rows: list[dict], field: str) -> dict | None:
    tables, ids, names = ACCOUNTS[field]
    rows = [r for r in rows if r.get("sj_div") in tables]
    for key, wanted in (("account_id", ids), ("account_nm", names)):
        for w in wanted:
            for r in rows:
                if re.sub(r"\s", "", r.get(key) or "") == w:
                    return r
    return None


def _values(rows: list[dict], field: str, column: str = "thstrm_amount") -> int | None:
    r = _find(rows, field)
    return parse_amount(r.get(column)) if r else None


def _year(rows: list[dict], year: int, column: str) -> YearData:
    values = {field: _values(rows, field, column) for field in ACCOUNTS}
    if values["equity_controlling"] is None:  # 별도재무제표에는 지배지분이 없다
        values["equity_controlling"] = values["equity"]
    if values["interest_expense"] is not None:  # 지급액은 음수로 적기도 한다
        values["interest_expense"] = abs(values["interest_expense"])
    return YearData(year=year, **values)


def _going_concern(row: dict) -> bool:
    # emphs_matter는 2019-12 이후, 그 전 공시는 adt_reprt_spcmnt_matter를 쓴다
    texts = (row.get(k) or "" for k in ("emphs_matter", "adt_reprt_spcmnt_matter"))
    return any("계속기업" in t and not re.search(r"해당\s*(사항)?\s*없", t) for t in texts)


def _owner_changes(rows: list[dict], as_of: date) -> list[date]:
    """최대주주 이름이 바뀐 날만."""
    found, holder = [], None
    dated = sorted(((d, (r.get("mxmm_shrholdr_nm") or "").strip()) for r in rows
                    if (d := _date(r.get("change_on"))) and d <= as_of), key=lambda x: x[0])
    for day, name in dated:
        if not name or name != holder:
            found.append(day)
        holder = name
    return sorted(set(found))


def _opinions(rows: list[dict]) -> list[str]:
    return [o for r in rows if (o := (r.get("adt_opinion") or "").strip()) not in ("", "-")]


def _later_audit(dart, corp_code: str, year: int) -> list[dict]:
    """사업보고서의 당기 의견이 비어 있으면 다음 해 보고서의 '전기' 행에서 읽는다.

    의견 자체는 사업보고서 접수 때 공개된 사실이라 검증에서도 미래 정보로 보지 않는다.
    """
    for report in (Q3, HALF, "11013", ANNUAL):
        rows = dart.get("accnutAdtorNmNdAdtOpinion", corp_code=corp_code,
                        bsns_year=year + 1, reprt_code=report)
        previous = [r for r in rows if "전기" in (b := r.get("bsns_year") or "") and "전전" not in b]
        if _opinions(previous):
            return previous
    return []


def load_financials(dart, corp_code: str, as_of: date) -> Financials:
    def statements(year, report, fs):
        rows = dart.get(STATEMENTS, corp_code=corp_code, bsns_year=year, reprt_code=report, fs_div=fs)
        filed = _date(rows[0]["rcept_no"][:8]) if rows else None
        return rows if filed and filed <= as_of else []

    def consolidated(year, report):
        rows = statements(year, report, "CFS")
        return (rows, "CFS") if rows else (statements(year, report, "OFS"), "OFS")

    # 비12월 결산은 사업연도가 as_of의 해일 수 있다
    for year in (as_of.year, as_of.year - 1, as_of.year - 2):
        if year < FIRST_YEAR:
            return Financials(corp_code=corp_code, years=[])
        rows, fs = consolidated(year, ANNUAL)
        if rows:
            break
    else:
        return Financials(corp_code=corp_code, years=[])

    columns = ("thstrm_amount", "frmtrm_amount", "bfefrmtrm_amount")
    years = [_year(rows, year - i, c) for i, c in enumerate(columns)]
    older = statements(year - 2, ANNUAL, fs) if year - 2 >= FIRST_YEAR else []
    if older:
        years.append(_year(older, year - 3, "frmtrm_amount"))
        years.append(_year(older, year - 4, "bfefrmtrm_amount"))
        # 장기 ROE용. 보고서 하나에 3개년이 있어 한 번만 더 부르면 8개 연말이 된다
        oldest = statements(year - 5, ANNUAL, fs) if year - 5 >= FIRST_YEAR else []
        if oldest:
            years += [_year(oldest, year - 5 - i, c) for i, c in enumerate(columns)]

    separate = rows if fs == "OFS" else statements(year, ANNUAL, "OFS")
    q3 = statements(year, Q3, fs)
    half = statements(year + 1, HALF, fs)
    interim = statements(year + 1, Q3, fs) or half or statements(year + 1, "11013", fs)

    def side(endpoint):
        return dart.get(endpoint, corp_code=corp_code, bsns_year=year, reprt_code=ANNUAL)

    audit = side("accnutAdtorNmNdAdtOpinion")
    current = [r for r in audit if "당기" in (r.get("bsns_year") or "")] or audit[:1]
    if not _opinions(current):
        current = _later_audit(dart, corp_code, year) or current
    opinions = _opinions(current)
    bad = [o for o in opinions if not o.startswith("적정")]
    shares = next((r for r in side("stockTotqySttus") if (r.get("se") or "").strip() == "합계"), {})
    issued = parse_amount(shares.get("istc_totqy"))
    half_year = _year(half, year + 1, "thstrm_amount") if half else None

    return Financials(
        corp_code=corp_code,
        years=years,
        separate_operating_income=[_values(separate, "operating_income", c) for c in columns],
        revenue_9m=_values(q3, "revenue", "thstrm_add_amount"),
        half_equity=half_year.equity_controlling if half_year else None,
        half_capital_stock=half_year.capital_stock if half_year else None,
        audit_opinion=(bad or opinions or [None])[0],
        going_concern=any(map(_going_concern, current)),
        rights_issue_dates=sorted({d for r in side("irdsSttus")
                                   if "유상증자" in (r.get("isu_dcrs_stle") or "")
                                   and (d := _date(r.get("isu_dcrs_de"))) and d <= as_of}),
        owner_change_dates=_owner_changes(side("hyslrChgSttus"), as_of),
        issued_shares=issued,
        treasury_shares=(parse_amount(shares.get("tesstk_co")) or 0) if issued else None,
        filed_on=_date(rows[0]["rcept_no"][:8]),
        currency=rows[0].get("currency") or "KRW",
        latest=_year(interim, year + 1, "thstrm_amount") if interim else None,
    )
