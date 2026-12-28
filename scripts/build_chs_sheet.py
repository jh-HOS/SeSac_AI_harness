"""2025 지역사회건강조사 부록표 → 대시보드 데이터 시트(appsscripts_test)의 D19_CHS_* 탭 (Day19)

  uv run python scripts/build_chs_sheet.py            # CSV 3개만 만든다 (data/processed/chs_2025_*.csv)
  uv run python scripts/build_chs_sheet.py --upload   # CSV + 시트 탭 3개를 새로 쓴다

탭 (모두 _catalog 에 넣지 않는다: 대시보드 CHS 섹션이 따로, 필요할 때 읽는다)
  D19_CHS_지표   46행: 번호·영역·지표·정의·분자·분모·단위·비고·방향·시군구자료
  D19_CHS_시도   지표 × 17개 시도 × 집단(N·전체(조율)·표준화·성·연령): 값2008~값2025, SE2008~SE2025, 2025 95% CI
  D19_CHS_시군구 지표 40개 × 281줄(시군구 258 + 합계 17 + 통합 전 4 + 이관 전 군위군 등):
                 조율·표준화율 2008~2025, 2025 N·SE·변동계수 표시

원본 수치는 바꾸지 않는다(칸을 나누고 쉼표만 뺌). 인증은 scripts/forecast_ili.py 와 같은 gspread OAuth.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from hc.chs import load_all  # noqa: E402

SHEET_ID = "1p-lPDLVTPq9aN1-9P5pUZvwFVzv3AtDSfH-HMy449Iw"
OUT = Path("data/processed")
YEARS = list(range(2008, 2026))
SOURCE = "질병관리청 「2025 지역건강통계 한눈에 보기」 부록(2026-02-25 공개, 공공누리 출처표시)"


def wide_sido(sido: pd.DataFrame) -> pd.DataFrame:
    v = sido.pivot_table(index=["no", "sido", "group"], columns="year", values="value", aggfunc="first")
    s = sido.pivot_table(index=["no", "sido", "group"], columns="year", values="se", aggfunc="first")
    ci = sido[sido["year"] == max(YEARS)].set_index(["no", "sido", "group"])[["ci_lo", "ci_hi"]]
    v = v.reindex(columns=YEARS)
    s = s.reindex(columns=YEARS)
    v.columns = [f"값{y}" for y in YEARS]
    s.columns = [f"SE{y}" for y in YEARS]
    out = v.join(s).join(ci.rename(columns={"ci_lo": "CI하한2025", "ci_hi": "CI상한2025"}))
    # 원래 표 순서(시도 → N·전체·표준화·남·여·연령)를 지킨다
    order = sido[["no", "sido", "group"]].drop_duplicates().reset_index(drop=True)
    out = order.merge(out.reset_index(), on=["no", "sido", "group"], how="left")
    return out.rename(columns={"no": "지표번호", "sido": "시도", "group": "집단"})


def wide_sgg(sgg: pd.DataFrame) -> pd.DataFrame:
    idx = ["no", "key", "sido", "sgg", "level"]
    c = sgg.pivot_table(index=idx, columns="year", values="crude", aggfunc="first").reindex(columns=YEARS)
    s = sgg.pivot_table(index=idx, columns="year", values="std", aggfunc="first").reindex(columns=YEARS)
    c.columns = [f"조율{y}" for y in YEARS]
    s.columns = [f"표준화{y}" for y in YEARS]
    last = sgg[sgg["year"] == max(YEARS)].set_index(idx)[["n", "crude_se", "std_se", "cv"]]
    last.columns = ["N2025", "조율SE2025", "표준화SE2025", "변동계수2025"]
    out = c.join(s).join(last).reset_index()
    order = sgg[["no", "key", "order"]].drop_duplicates()
    out = out.merge(order, on=["no", "key"]).sort_values(["no", "order"]).drop(columns="order")
    return out.rename(columns={"no": "지표번호", "key": "키", "sido": "시도", "sgg": "시군구", "level": "구분"})


def meta_table(meta: pd.DataFrame) -> pd.DataFrame:
    m = meta.rename(columns={"no": "번호", "domain": "영역", "name": "지표", "direction": "방향", "sgg": "시군구자료",
                             "file": "파일", "sheet": "원본시트"})
    for c in ("정의", "분자", "분모", "단위", "비고"):
        if c not in m:
            m[c] = ""
    m["출처"] = SOURCE
    return m[["번호", "영역", "지표", "정의", "분자", "분모", "단위", "비고", "방향", "시군구자료", "파일", "원본시트", "출처"]]


def to_values(df: pd.DataFrame) -> list[list]:
    """시트에 쓸 2차원 목록. NaN·None 은 빈 칸, 정수처럼 보이는 실수는 정수로."""
    rows = [list(df.columns)]
    for r in df.itertuples(index=False):
        row = []
        for v in r:
            if v is None or (isinstance(v, float) and pd.isna(v)):
                row.append("")
            elif isinstance(v, float) and v.is_integer() and abs(v) > 999:
                row.append(int(v))
            else:
                row.append(v.item() if hasattr(v, "item") else v)
        rows.append(row)
    return rows


def upload(tables: dict[str, pd.DataFrame]) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from forecast_ili import gspread_client  # 같은 OAuth 토큰

    sh = gspread_client().open_by_key(SHEET_ID)
    have = {w.title: w for w in sh.worksheets()}
    for name, df in tables.items():
        values = to_values(df)
        rows, cols = len(values), len(values[0])
        if name in have:
            ws = have[name]
            ws.clear()
            ws.resize(rows=rows, cols=cols)
        else:
            ws = sh.add_worksheet(title=name, rows=rows, cols=cols)
        step = 2500
        for i in range(0, rows, step):
            ws.update(values[i:i + step], f"A{i + 1}", value_input_option="RAW")
        ws.freeze(rows=1)
        print(f"  {name}: {rows - 1}행 × {cols}열 씀")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upload", action="store_true", help="시트 탭까지 쓴다")
    a = ap.parse_args()
    meta, sido, sgg = load_all()
    tables = {"D19_CHS_지표": meta_table(meta), "D19_CHS_시도": wide_sido(sido), "D19_CHS_시군구": wide_sgg(sgg)}
    OUT.mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        p = OUT / f"chs_2025_{name.split('_')[-1]}.csv"
        df.to_csv(p, index=False, encoding="utf-8-sig")
        print(f"{p}  {df.shape}")
    if a.upload:
        upload(tables)


if __name__ == "__main__":
    main()
