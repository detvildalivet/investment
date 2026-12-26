# 주식 위험도 점수 모듈 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `score_universe()` 한 번으로 코스피·코스닥 종목의 위험도 점수(0~1000)를 자동 산출하고, 과거 데이터로 배점을 검증한다.

**Architecture:** 수집(dart, prices, rates, nh)은 네트워크를 맡고 SQLite에 캐시한다. 계산(financials, universe, rules, score, calibrate)은 순수 함수다. `pipeline.py`가 둘을 잇는다.

**Tech Stack:** Python 3.12+, uv, requests, sqlite3, pytest

**Spec:** `docs/superpowers/specs/2026-12-26-risk-score-design.md`

## Global Constraints

- 런타임 의존성은 `requests` 하나, 개발 의존성은 `pytest` 하나.
- 키는 `.env`에만 둔다: `DART_API_KEY`, `ECOS_API_KEY`, `NHPLUG_APP_KEY`, `NHPLUG_APP_SECRET`. 실행은 `uv run --env-file .env ...`. 키는 로그·예외 메시지·캐시 키·커밋에 남기지 않는다.
- 주문·계좌 API를 호출하는 코드는 만들지 않는다.
- 캐시는 `data/`(git 제외)에 둔다.
- 결측값은 0이 아니라 `None`이다. 데이터가 없는 종목이 유리해지면 안 된다.
- 단위 테스트는 네트워크를 쓰지 않는다. 실제 API 확인은 각 태스크의 "실데이터 확인" 단계에서 한다.
- API 필드명·코드값이 이 문서와 실제 응답이 다르면, 실제 응답을 `tests/fixtures/`에 저장하고 테스트를 거기에 맞춘 뒤 차이를 보고한다.

## Review Focus

- 금액이 `""`, `"-"`, 괄호 음수, 쉼표 문자열 → `None` 또는 올바른 부호. 0으로 바뀌지 않는다. (Task 4)
- 자본총계가 음수 → 부채비율·ROE가 좋게 계산되지 않고 탈락한다. (Task 6)
- 3월 결산 등 비12월 결산 → 기준일 이후에 접수된 보고서를 쓰지 않는다. (Task 4)
- 수집 중 DART 한도 초과 → 다음 실행에서 이어받고, 미수집 종목은 "평가 불가"다. (Task 2, 9)
- 이자비용 0, 매출 0, 업종 비교 대상 1개 → 0으로 나누지 않는다. (Task 7)

## File Structure

```
src/investment/
  __init__.py    score_universe 공개
  __main__.py    CLI
  models.py      공용 dataclass
  dart.py        OpenDART 호출·캐시
  prices.py      종목 마스터 파싱
  financials.py  DART 응답 → Financials
  universe.py    대상 선정
  rules.py       기준값·탈락·감점
  score.py       기본 점수·S-RIM·최종 점수
  rates.py       ECOS 금리
  pipeline.py    전체 실행
  nh.py          나무증권 시세 (검증 전용)
  outcomes.py    상장폐지·관리종목·급락 라벨
  calibrate.py   배점 조정
tests/           모듈별 test_*.py, fixtures/
```

---

### Task 1: 프로젝트 뼈대와 공용 타입

**Files:** Create `pyproject.toml`(uv), `src/investment/{__init__,models}.py`, `.env.example`, `tests/test_models.py`; Modify `.gitignore`

**Interfaces — Produces** (`models.py`, frozen dataclass):
```python
Stock(code: str, name: str, market: str,          # "KOSPI" | "KOSDAQ"
      prev_close: int | None, market_cap: int | None,  # 원
      managed: bool, halted: bool, liquidating: bool, kind: str)  # kind: 마스터의 venture 코드
YearData(year: int, assets, liabilities, equity, equity_controlling, capital_stock,
      current_assets, current_liabilities, noncurrent_liabilities, retained_earnings,
      receivables, revenue, cogs, operating_income, interest_expense,
      pretax_income_continuing, net_income_controlling, operating_cash_flow)  # 모두 int | None
Financials(corp_code: str, years: list[YearData],       # 연결 우선, 최신이 [0]
      separate_operating_income: list[int | None], revenue_9m: int | None,
      half_equity: int | None, half_capital_stock: int | None,
      audit_opinion: str | None, going_concern: bool,
      rights_issue_dates: list[date], owner_change_dates: list[date],
      treasury_shares: int | None, issued_shares: int | None, filed_on: date | None)
Result(code, name, score: int | None, status: str,      # "scored" | "excluded" | "unavailable"
      reasons: list[str], areas: dict[str, float], as_of: date)
```

- [ ] **Step 1:** `git switch -c feature/risk-score`, 그다음 `uv init --package --name investment --python 3.12`(기존 README·.gitignore 유지), `uv add requests`, `uv add --dev pytest`. `.gitignore`에 `data/` 추가. `.env.example`에 키 이름 4개만 값 없이 적는다.
- [ ] **Step 2:** 테스트 `test_result_is_immutable`: `Result` 필드 대입이 `FrozenInstanceError`를 낸다. 실패를 확인한다.
- [ ] **Step 3:** `models.py` 작성. `uv run pytest` PASS.
- [ ] **Step 4:** `git check-ignore .env data/x` 가 두 경로를 모두 출력하는지 확인.
- [ ] **Step 5:** 설계·계획 문서를 포함해 커밋 `chore: scaffold project`.

### Task 2: OpenDART 클라이언트

**Files:** Create `src/investment/dart.py`, `tests/test_dart.py`

**Interfaces — Produces:**
```python
class DartError(Exception); class DartLimitError(DartError)
class Dart:
    def __init__(self, api_key: str, db_path: Path, session: requests.Session | None = None)
    def get(self, endpoint: str, **params) -> list[dict] | dict   # endpoint 예: "company"
    def get_pages(self, endpoint: str, **params) -> list[dict]    # total_page까지 (list API)
    def corp_codes(self) -> dict[str, str]                        # stock_code -> corp_code
```
`https://opendart.fss.or.kr/api/{endpoint}.json`. 상태 `000` 정상, `013` 데이터 없음(`[]` 반환, 캐시), `020` `DartLimitError`(캐시 안 함), 그 외 `DartError`. `corpCode.xml`은 zip 안의 XML이다. 캐시 키는 endpoint와 params(`crtfc_key` 제외). `013`은 접수 마감 전 보고서일 수 있으므로 7일 뒤 만료한다. 호출 간 0.1초 대기, timeout 30초.

- [ ] **Step 1:** 가짜 session으로 테스트:
  - `test_second_call_served_from_cache`: 같은 호출 2회, session 호출 1회.
  - `test_limit_raises_and_is_not_cached`: `020` → `DartLimitError`, 다음 호출에서 정상 응답을 받는다.
  - `test_no_data_returns_empty`: `013` → `[]`.
  - `test_key_not_in_cache_or_error`: DB 파일 바이트와 예외 문자열에 키가 없다. `requests` 예외(URL 포함)도 `DartError`로 바꿔 키를 지운다.
- [ ] **Step 2:** 실패 확인 → 구현 → `uv run pytest tests/test_dart.py` PASS.
- [ ] **Step 3 (실데이터 확인, DART 키 필요):** `company`(삼성전자 `00126380`), `fnlttSinglAcntAll`(2025, `11011`, `CFS`), `accnutAdtorNmNdAdtOpinion`, `irdsSttus`, `stockTotqySttus`, `hyslrChgSttus` 응답을 `tests/fixtures/dart_*.json`에 저장. 키가 없는지 확인.
- [ ] **Step 4:** 커밋 `feat: add cached OpenDART client`.

### Task 3: 종목 마스터

**Files:** Create `src/investment/prices.py`, `tests/test_prices.py`

**Interfaces — Produces:** `parse_master(data: bytes) -> list[Stock]`, `download_master(cache_dir: Path) -> bytes` (하루 1회), `preferred_market_cap(stocks: list[Stock], code: str) -> int`
`parse_master`는 우선주·ETF를 포함한 전 행을 돌려준다. 우선주 시총은 코드 앞 5자리가 같고 끝자리가 `0`이 아닌 행의 합이다.

출처 `https://www.nhplug.com/instruments/m_new_stock.mst`, 구조 정의 `.h` 동일 경로. CP949, 레코드 237바이트.
바이트 offset/길이: code 0/6, market 6/1(`1` KOSPI, `4` KOSDAQ, 그 외 제외), name 7/41(앞의 `*`·`#` 제거), venture 165/1(`Stock.kind`), under 160/1, stop 161/1, prdy_avls 174/12(억 원 → 원), sltr 189/1. prev_close는 152/7. 구현 전에 `.h`의 offset과 다시 대조한다.
`kind` 값 `6 8 9 A`는 **코스피에서만** 리츠·ETF·선박·인프라다(코스닥 `A`는 우량기업).

- [ ] **Step 1:** 테스트 (레코드를 바이트로 조립하는 헬퍼 사용):
  - `test_parses_korean_name_and_market_cap`: `"*삼성전자"`, avls `000010657765` → name `"삼성전자"`, market_cap `1_065_776_500_000_000`.
  - `test_flags`: under `Y`, stop `Y`, sltr `Y` → 각 bool True.
  - `test_truncated_file_raises`: 길이가 237의 배수가 아니면 `ValueError`.
  - `test_preferred_market_cap`: `005930` 시총 조회 시 `005935` 행을 합산.
- [ ] **Step 2:** 실패 확인 → 구현 → PASS.
- [ ] **Step 3 (실데이터 확인):** 내려받아 삼성전자 종가·시총을 공개 시세와 대조하고, 파일 갱신 시각(Last-Modified)을 기록.
- [ ] **Step 4:** 커밋 `feat: parse NH stock master`.

### Task 4: 재무 데이터 조립

**Files:** Create `src/investment/financials.py`, `tests/test_financials.py`

**Interfaces — Consumes:** `Dart.get`, `models.Financials`. **Produces:** `parse_amount(s: str | None) -> int | None`, `load_financials(dart: Dart, corp_code: str, as_of: date) -> Financials`

- 연간(`11011`) Y와 Y−2 보고서를 읽어 4개 연도를 만든다. Y는 `as_of` 이전에 접수된 최신 사업연도다. 접수일은 `rcept_no` 앞 8자리.
- `fs_div`: `CFS`, 비어 있으면 `OFS`. 별도 영업이익은 항상 `OFS`.
- 계정은 `account_id`(`ifrs-full_Assets`, `dart_OperatingIncomeLoss` 등)로 찾고, `-표준계정코드 미사용-`이면 `account_nm`(공백 제거)의 별칭 목록으로 찾는다. 매핑은 이 파일의 상수 하나.
- `revenue_9m`: 사업연도 Y의 `11014` 보고서 `thstrm_add_amount`.
- `half_*`: Y 결산 이후 접수된 `11012`가 있으면 채운다.
- `rights_issue_dates`: `irdsSttus`의 발행형태에 `유상증자` 포함. `owner_change_dates`: `hyslrChgSttus`. 둘 다 최근 3년.
- `going_concern`: 감사의견 강조사항에 `계속기업` 포함.

- [ ] **Step 1:** 테스트:
  - `test_parse_amount`: `"1,234"`→1234, `"(1,234)"`→-1234, `"-1234"`→-1234, `""`·`"-"`·`None`→`None`, `"0"`→0.
  - `test_cfs_falls_back_to_ofs`
  - `test_account_name_fallback`
  - `test_missing_account_is_none`
  - `test_report_filed_after_as_of_is_ignored`: 3월 결산 회사, `as_of`가 접수일 전이면 직전 연도 보고서를 쓴다.
- [ ] **Step 2:** 실패 확인 → 구현 → PASS.
- [ ] **Step 3 (실데이터 확인):** 삼성전자와 비12월 결산 회사 1곳의 자산·매출·영업이익·영업현금흐름을 DART 원문과 대조.
- [ ] **Step 4:** 커밋 `feat: assemble financials from DART`.

### Task 5: 대상 선정

**Files:** Create `src/investment/universe.py`, `tests/test_universe.py`

**Interfaces — Produces:** `is_candidate(stock: Stock, min_cap: int = 100_000_000_000) -> bool`, `is_financial(induty_code: str) -> bool`, `sector_of(induty_code: str) -> str`

- 보통주는 코드 끝 `0`. 이름에 `스팩` 포함, 코스피 종목의 `kind`가 `6 8 9 A`, managed·halted·liquidating, 시총 `None` 또는 미만은 제외.
- 금융: KSIC 앞 2자리 `64 65 66`. 단 `64992`(지주회사)는 금융이 아니다.
- 업종: KSIC 앞 2자리. (마스터 업종코드는 상장폐지 종목에 없어 검증과 실행의 기준을 맞추려고 KSIC를 쓴다.)

- [ ] **Step 1:** 테스트: 경계값 `100_000_000_000` 포함, 1원 미만 제외, 우선주·스팩·관리종목 제외, `64992` False, `64110` True, `sector_of("264")=="26"`.
- [ ] **Step 2:** 실패 확인 → 구현 → PASS → 커밋 `feat: select scoring universe`.

### Task 6: 탈락과 감점 규칙

**Files:** Create `src/investment/rules.py`, `tests/test_rules.py`

**Interfaces — Produces:**
```python
def disqualify(f: Financials, market: str) -> tuple[str, list[str]] | None  # ("excluded"|"unavailable", 사유)
def warning_signals(f: Financials, as_of: date) -> list[str]                # 신호 ID
DEFAULT_PENALTIES: dict[str, int]                                           # 신호 ID -> 50
MAX_PENALTY = 300
```
신호 ID: `op_loss_3y`, `profit_negative_cfo`, `going_concern`, `current_ratio_low`, `rights_issues`, `owner_changes`, `receivables_up`, `cogs_high`, `q4_spike`.

탈락(설계 6.1):
- 자본잠식률 `(capital_stock − equity_controlling) / capital_stock >= 0.5`. 반기 완전자본잠식(`half_equity <= 0`) 포함.
- KOSDAQ: `-pretax_income_continuing > 0.5 * equity` 가 최근 3년 중 2회 이상.
- 매출 기준(원): KOSPI 2026년 사업연도까지 50억, 2027년부터 100억. KOSDAQ 30억, 2027년부터 50억.
- 감사의견이 `적정`/`적정의견`이 아님.
- 핵심 결측(`equity`, `assets`, `capital_stock`, `revenue`, `operating_income`, `operating_cash_flow`, `audit_opinion`) → `unavailable`.

감점 경계: 별도 영업손실 3년 연속 / `net_income > 0 and cfo < 0` / 유동비율 `< 1.0` / 3년 유상증자 `>= 2` / 최대주주 변동 `>= 2` / 매출 감소이면서 매출채권 증가 / `cogs/revenue >= 0.95` / `revenue − revenue_9m >= 1.5 * revenue_9m / 3`.

- [ ] **Step 1:** 탈락·신호마다 경계값 양쪽 테스트 (예: `test_capital_impairment_at_50_percent_excluded`, `..._49_percent_ok`). 추가:
  - `test_negative_equity_excluded`
  - `test_missing_core_value_is_unavailable`
  - `test_none_values_raise_no_signal_error`: 선택 항목이 `None`이어도 예외 없이 해당 신호만 건너뛴다.
- [ ] **Step 2:** 실패 확인 → 구현 → PASS.
- [ ] **Step 3:** KRX 상장규정(law.krx.co.kr) 원문과 매출·자본잠식·손실 기준, 시총에 따른 매출 요건 면제를 대조하고 출처 URL과 확인일을 주석에 적는다. 다르면 값을 고치고 사용자에게 보고한다.
- [ ] **Step 4:** 커밋 `feat: add exclusion and warning rules`.

### Task 7: 점수 계산

**Files:** Create `src/investment/score.py`, `tests/test_score.py`

**Interfaces — Produces:**
```python
Weights(safety_z=200, safety_ratios=200, profit_f=150, profit_stability=150,
        price_srim=200, price_multiples=100)
def z_score(y: YearData) -> float | None
def f_score(f: Financials) -> int                       # 0..9, 판정 불가 항목은 0
def srim_value(f: Financials, rate: float, w: float = 0.8) -> float | None
def srim_points(market_cap: int, value: float | None) -> float   # 0..1
def percentiles(values: dict[str, float | None], higher_is_better: bool) -> dict[str, float]  # 0..1, None -> 0
def score(items: list[Candidate], rate: float, as_of: date, weights: Weights = Weights(),
          penalties: dict[str, int] = DEFAULT_PENALTIES) -> list[Result]
```
`Candidate(stock: Stock, sector: str, fin: Financials, preferred_cap: int)`를 `models.py`에 추가.

- `Z'' = 6.56*(유동자산−유동부채)/총자산 + 3.26*이익잉여금/총자산 + 6.72*영업이익/총자산 + 1.05*자본/부채`
- F-score 9항목: ROA>0, CFO>0, ROA 증가, CFO>순이익, 비유동부채/평균자산 감소, 유동비율 증가, 당해 유상증자 없음, 매출총이익률 증가, 자산회전율 증가.
- ROE = 지배순이익 / 평균 지배자본, 3개년. 순증 또는 순감이면 최근값, 아니면 `(3*r0 + 2*r1 + r2)/6`.
- `초과이익 = B*(ROE−rate)`, `가치 = B + 초과이익*w/(1+rate−w)`.
- 비교 시총 = `(market_cap + preferred_cap) * (1 − treasury/issued)`.
- `srim_points`: `cap <= value` → 1, `cap >= 2*value` → 0, 사이 선형, `value <= 0` 또는 `None` → 0.
- 안전성 비율: 부채비율(낮을수록), 유동비율, 이자보상배율(이자비용 0이고 영업이익>0이면 최상). 안정성: ROE 평균, ROE 표준편차(낮을수록), CFO/영업이익(영업이익<=0이면 None). 배수: PBR, PER(적자면 None). 각 영역은 항목 백분위 평균 × 배점.
- 비교군: 같은 `sector`가 10개 이상이면 업종, 아니면 전체 중 같은 시장.
- 최종 = `round(clamp(합 − min(감점합, 300), 0, 1000))`, 점수 내림차순.

- [ ] **Step 1:** 테스트:
  - `test_z_score`: 운전자본 0.2, 이익잉여금 0.3, 영업이익 0.1(총자산 대비), 자본/부채 1.0 → `4.012`.
  - `test_srim_value`: B=1000, ROE=0.15, rate=0.10 → `1000 + 50*0.8/0.30 = 1133.33`.
  - `test_srim_points`: cap/value 0.5→1, 1→1, 1.5→0.5, 2→0, value 음수→0.
  - `test_roe_trend_uses_latest`, `test_roe_mixed_uses_weighted`
  - `test_percentiles_none_is_worst`, `test_single_member_group`
  - `test_zero_interest_and_zero_revenue_do_not_divide_by_zero`
  - `test_penalty_capped_at_300`, `test_score_within_0_1000`
- [ ] **Step 2:** 실패 확인 → 구현 → PASS → 커밋 `feat: compute 1000-point risk score`.

### Task 8: 할인율

**Files:** Create `src/investment/rates.py`, `tests/test_rates.py`

**Interfaces — Produces:** `bbb_minus_rate(api_key: str, as_of: date, session=None) -> float` (소수, 예 `0.1059`)

ECOS `StatisticSearch`, 통계표 `817Y002`, 주기 `D`, `as_of` 이전 14일 중 최신값. 항목코드는 `StatisticItemList/817Y002`에서 회사채 BBB- 항목을 확인해 상수로 넣는다(3년물 예상 코드 `010320000`). 5년물 항목이 있으면 5년물.

- [ ] **Step 1:** 테스트: `test_uses_latest_and_converts_percent`(`"10.59"`→0.1059), `test_no_rows_raises`, `test_key_not_in_error`.
- [ ] **Step 2:** 실패 확인 → 구현 → PASS.
- [ ] **Step 3 (실데이터 확인, ECOS 키 필요):** 항목 목록을 조회해 코드를 확정. 커밋 `feat: fetch BBB- yield from ECOS`.

### Task 9: 전체 실행과 CLI

**Files:** Create `src/investment/{pipeline,__main__}.py`, `tests/test_pipeline.py`; Modify `__init__.py`, `README.md`

**Interfaces — Produces:** `score_universe(as_of: date | None = None, data_dir: Path = Path("data")) -> list[Result]`. CLI `python -m investment [--top N]`: 순위표 출력, `data/scores_YYYY-MM-DD.csv`(utf-8-sig).

금융 판정은 `company`의 `induty_code`. 종목 하나의 `DartError`는 그 종목만 `unavailable`. `DartLimitError`는 수집을 멈추고, 미수집 종목을 `unavailable`(사유 `DART 일일 한도`)로 두며 CLI가 "내일 다시 실행" 안내를 출력한다. 수집 완료 비율이 100%가 아니면 순위가 불완전하다고 표시한다. 키가 없으면 어떤 키가 필요한지 알리고 종료 코드 2.

- [ ] **Step 1:** 가짜 dart·prices·rates로 테스트: `test_end_to_end_orders_by_score`, `test_one_company_error_does_not_stop_run`, `test_limit_marks_rest_unavailable`, `test_financial_company_skipped`, `test_missing_key_exits_2`.
- [ ] **Step 2:** 실패 확인 → 구현 → PASS. README에 키 발급과 실행 방법.
- [ ] **Step 3 (실데이터 확인):** `uv run --env-file .env python -m investment --top 20`. 상위·하위 5개의 사유를 확인하고, 현재 관리종목 몇 곳에 `disqualify`를 직접 적용해 결과를 기록. DART 호출 수와 `unavailable` 비율을 보고.
- [ ] **Step 4:** 커밋 `feat: run full scoring pipeline`.

### Task 10: 나무증권 시세 (검증 전용)

**Files:** Create `src/investment/nh.py`, `tests/test_nh.py`

**Interfaces — Produces:** `class NH(app_key, app_secret, db_path, session=None)`, `daily_prices(code: str, start: date, end: date) -> list[tuple[date, float]]` (보정 종가, 오름차순)

- 호스트 `https://api.nhplug.com:8443`. 허용 경로 상수 `ALLOWED = {"/oauth2/token", "/krstock/quote/v1/period"}`, 모든 요청은 이 검사를 지난다.
- 토큰 24시간 파일 캐시(`data/`), 401에서만 재발급. 규격은 https://www.nhplug.com/llms.txt 와 `openapi-docs/krstock/llms-full.txt`.
- 연속조회(`cts`)를 따라가고, 같은 `cts`가 오면 중단. 유량 제한은 문서값 이하.
- 분할·병합·감자 보정: `flng_cls_code`, `prtt_rate`.

- [ ] **Step 1:** 테스트: `test_disallowed_path_raises_before_request`(주문 경로, session 호출 0회), `test_token_cached`, `test_split_adjusted`(1:5 분할 전후 수익률이 -80%가 아니다), `test_secret_not_in_error`.
- [ ] **Step 2:** 실패 확인 → 구현 → PASS.
- [ ] **Step 3 (실데이터 확인, 앱키 필요):** 2018년 삼성전자 액면분할 구간을 받아 응답이 이미 보정값인지 확인하고, 이중 보정을 막는다. 2016년까지 조회되는지 확인. 응답을 fixture로 저장(토큰 제외). 커밋 `feat: add read-only NH price client`.

### Task 11: 부실 결과 라벨

**Files:** Create `src/investment/outcomes.py`, `tests/test_outcomes.py`

**Interfaces — Produces:**
```python
def delistings(path_or_session) -> list[tuple[str, date, str, str]]  # 코드, 폐지일, 사유, 시장
def is_distress_reason(reason: str) -> bool
def managed_designations(dart: Dart, start: date, end: date) -> list[tuple[str, date]]
def price_drop(prices, filed_on: date) -> bool | None
```
- 상장폐지: KIND 상장폐지현황(`kind.krx.co.kr/investwarn/delcompany.do`). 자동 요청을 먼저 시도하고, 안 되면 `data/delisted.xls`(EUC-KR HTML 표)를 읽는다. 후자는 사용자에게 알린다.
- 부실 사유 제외어: `합병`, `자진`, `이전상장`, `유가증권시장 상장`, `존립기간`.
- 관리종목: `list` API `pblntf_ty=I`, 3개월 단위, 전 페이지, `report_nm`에 `관리종목지정` 포함(`해제` 제외).
- 급락: 접수 다음 거래일 종가 대비 2년 내 최저 종가 `<= 50%`. 2년이 지나지 않았고 아직 급락이 없으면 `None`.

- [ ] **Step 1:** 테스트: 사유 분류(`감사의견 거절` True, `피흡수합병` False), `price_drop` 정확히 50% → True, 관측 기간 부족 → `None`, 가격 없음 → `None`, 해제 공시 제외.
- [ ] **Step 2:** 실패 확인 → 구현 → PASS.
- [ ] **Step 3 (실데이터 확인):** 연도별 라벨 건수를 출력해 KIND 화면과 대조. 커밋 `feat: build distress labels`.

### Task 12: 과거 데이터 검증

**Files:** Create `src/investment/calibrate.py`, `tests/test_calibrate.py`; Modify `rules.py`, `score.py`

**Interfaces — Produces:** `auc(scores: list[float], labels: list[bool]) -> float`, `fit_penalties(signals_per_row, labels) -> dict[str, int]`, `fit_weights(area_scores, labels, start: Weights) -> Weights`, CLI `python -m investment.calibrate`

- 표본: 금융 제외 전 상장 종목 + 상장폐지 종목. 사업연도 2016~2023, 각 행은 접수일 기준 `load_financials`. 상장폐지 종목의 시장 구분은 `delistings`에서 얻는다. 당시 시총은 접수 다음 거래일 종가 × 발행주식수다.
- `lift = 신호 있는 행의 발생률 − 전체 발생률`. `penalty = min(100, round(50 * max(lift,0) / 양수 lift 평균))`.
- 영역 배점: 영역별 `max(AUC−0.5, 0)` 비례, 합 1000. 모두 0이면 시작값.
- 학습 2016~2021, 확인 2022~2023. 확인 기간 AUC가 시작값보다 낮으면 시작값 유지.
- 가격 영역은 과거 주가가 있는 행(상장 유지 종목)만으로 계산하고, 보고서에 "생존 종목 편향"을 명시한다.
- 출력: `data/calibration_report.md`(결과 종류별 발생률, 점수 10분위별 발생률, 조정 전후 AUC, 2년 관측이 안 끝난 행 수).
- `DartLimitError`면 저장 후 종료, 재실행 시 이어간다.

- [ ] **Step 1:** 테스트: `auc` 완전 분리 1.0 / 동점 0.5, lift 없는 신호 감점 0, 배점 합 1000, 확인 AUC 악화 시 시작값.
- [ ] **Step 2:** 실패 확인 → 구현 → PASS.
- [ ] **Step 3 (실데이터 확인):** 실행(며칠 걸릴 수 있음). 보고서를 사용자에게 보여 주고, **승인받은 뒤에만** `rules.py`·`score.py` 기본값을 바꾼다.
- [ ] **Step 4:** 커밋 `feat: calibrate weights on historical data`.
