# investment

DART 재무정보와 주가로 국내 주식의 "덜 위험한 정도"를 0~1000점으로 매긴다. 점수가 높을수록 덜 위험하다.
과거 자료 기반의 참고용 점수이며 투자 권유가 아니다.

## 준비

1. `.env.example`을 `.env`로 복사하고 키를 넣는다. `.env`는 git에 올라가지 않는다.
   - `DART_API_KEY`: https://opendart.fss.or.kr
   - `ECOS_API_KEY`: https://ecos.bok.or.kr
2. `uv sync`

## 실행

    uv run --env-file .env python -m investment --top 30

결과는 `data/scores_YYYY-MM-DD.csv`에 저장된다. 첫 실행은 수집 때문에 오래 걸리고,
DART 일일 한도에 걸리면 다음 날 다시 실행해 이어받는다.

## 어떤 시점의 값을 쓰는가

- 손익·현금흐름: 최신 사업보고서(연간).
- 재무상태표(부채비율, 유동비율, 자본잠식, PBR 등): 그 뒤에 나온 최신 분기·반기 보고서.
- 수익률(ROE): 최대 7년, 최근 해일수록 크게 본다. 증자처럼 새로 들어온 돈은 원금만 인정한다.
- 사업보고서를 한 번도 내지 않은 신규 상장사는 "평가 불가"이며, 첫 보고서가 나오면 자동으로 채점한다.

## 배점 검증

`.env`에 `NHPLUG_APP_KEY`, `NHPLUG_APP_SECRET`(https://www.nhplug.com)을 넣고 실행한다.
앱키는 주문 권한이 있으므로 공유하지 않는다. 이 코드는 토큰 발급과 기간별 시세만 호출한다.
DART 일일 한도 때문에 여러 날에 걸쳐 다시 실행해야 한다.

    uv run --env-file .env python -m investment.calibrate

2016~2021 사업연도로 조정하고, 결과를 2년 지켜본 그 이후 연도로 확인한다(확인 연도는 해마다 늘어난다).
보고서는 `data/calibration_report.md`에 저장된다. 기본값은 자동으로 바뀌지 않는다.

## 모듈로 쓰기

```python
from investment import score_universe
results = score_universe()
```

## 테스트

    uv run pytest

사용 설명서: `docs/사용설명서.md`

설계: `docs/superpowers/specs/2026-12-26-risk-score-design.md`
