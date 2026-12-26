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

## 모듈로 쓰기

```python
from investment import score_universe
results = score_universe()
```

## 테스트

    uv run pytest

설계: `docs/superpowers/specs/2026-12-26-risk-score-design.md`
