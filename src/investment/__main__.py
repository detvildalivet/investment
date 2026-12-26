"""uv run --env-file .env python -m investment [--top N]"""
import argparse
import csv
import os
import sys
from pathlib import Path

from .dart import DartError
from .pipeline import LIMIT_REASON, is_complete, score_universe
from .rates import RateError

REQUIRED = ("DART_API_KEY", "ECOS_API_KEY")
DATA = Path("data")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="investment", description="국내 주식 위험도 점수(1000점, 높을수록 덜 위험)")
    parser.add_argument("--top", type=int, default=30, help="화면에 출력할 종목 수")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    missing = [k for k in REQUIRED if not os.environ.get(k)]
    if missing:
        print(f".env에 키가 필요합니다: {', '.join(missing)}\n"
              "실행: uv run --env-file .env python -m investment", file=sys.stderr)
        return 2
    try:
        results = score_universe(data_dir=DATA)
    except (DartError, RateError) as e:
        print(f"실행 실패: {e}", file=sys.stderr)
        return 1
    if not results:
        print("대상 종목이 없습니다.", file=sys.stderr)
        return 1

    scored = [r for r in results if r.status == "scored"]
    for i, r in enumerate(scored[:args.top], 1):
        print(f"{i:>4}  {r.score:>4}  {r.code}  {r.name}  {', '.join(r.reasons)}")
    excluded = sum(r.status == "excluded" for r in results)
    print(f"\n채점 {len(scored)} / 탈락 {excluded} / 평가 불가 {len(results) - len(scored) - excluded}")
    if not is_complete(results):
        limit = any(LIMIT_REASON in r.reasons for r in results)
        print("순위가 불완전합니다. 수집하지 못한 종목이 있습니다. "
              + ("DART 일일 한도이니 내일 다시 실행하세요." if limit else "잠시 뒤 다시 실행하세요."))

    DATA.mkdir(exist_ok=True)
    path = DATA / f"scores_{results[0].as_of}.csv"
    areas = sorted({name for r in results for name in r.areas})
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        out = csv.writer(f)
        metrics = sorted({name for r in results for name in r.metrics})
        out.writerow(["code", "name", "score", "status", "reasons", *areas, *metrics,
                      "fiscal_year", "filed_on", "as_of"])
        for r in results:
            out.writerow([r.code, r.name, r.score, r.status, "; ".join(r.reasons),
                          *(r.areas.get(a) for a in areas), *(r.metrics.get(m) for m in metrics),
                          r.fiscal_year, r.filed_on, r.as_of])
    print(f"저장: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
