"""구별 의료서비스 카운트 집계.

입력: exports/day12/places.csv (건강보험심사평가원 병의원·약국 현황)
출력: data/processed/gu_service_counts.csv

컬럼: 구, 전체병원수, 야간응급실, 일요일진료, 소아청소년과, MRI대수
- 전체병원수: 해당 구의 전체 기관 행 수
- 야간응급실/일요일진료/소아청소년과: True 기관 수
- MRI대수: 구 내 MRI 대수 합계

실행: uv run python scripts/build_gu_service_counts.py
"""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "exports" / "day12" / "places.csv"
OUT = ROOT / "data" / "processed" / "gu_service_counts.csv"

BOOL_COLS = ["일요일진료", "야간응급실", "소아청소년과"]


def to_bool(s: pd.Series) -> pd.Series:
    return s.astype(str).str.strip().str.lower().eq("true")


def build() -> pd.DataFrame:
    df = pd.read_csv(SRC, encoding="utf-8-sig", dtype={"구코드": str, "id": str})
    for col in BOOL_COLS:
        df[col] = to_bool(df[col])
    df["MRI대수"] = pd.to_numeric(df["MRI대수"], errors="coerce").fillna(0).astype(int)

    g = df.groupby("구", as_index=False).agg(
        전체병원수=("이름", "size"),
        야간응급실=("야간응급실", "sum"),
        일요일진료=("일요일진료", "sum"),
        소아청소년과=("소아청소년과", "sum"),
        MRI대수=("MRI대수", "sum"),
    )
    for col in ["야간응급실", "일요일진료", "소아청소년과"]:
        g[col] = g[col].astype(int)
    return g.sort_values("전체병원수", ascending=False).reset_index(drop=True)


if __name__ == "__main__":
    result = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(OUT, index=False, encoding="utf-8-sig")
    print(f"saved {OUT} ({len(result)} 구)")
    print(result.to_string(index=False))
