"""ILI 주간 감시 — 이상탐지 4가지와 합의(경보) 규칙 (Day17).

방법
  1) 유행기준선(threshold): 직전 최대 3개 절기의 비유행 주(값이 그 절기들의 중앙값 이하)로
     평균 + k·표준편차 기준선을 만들고, 이를 넘으면 표시. 첫 절기는 과거가 없어 기준선이 없다.
  2) EARS C1 / C2 / C3 (CDC 계열): 직전 7주 평균·표준편차 대비 표준화 점수.
     C2는 바로 전 1주를 비우는 보호 구간(guard band)을 둔다. C3는 최근 3주 C2의 합.
  3) CUSUM: 절기별 기준선 평균·표준편차로 표준화한 뒤 누적합이 h를 넘으면 표시.
  4) STL 잔차: 52주 계절성·추세를 뺀 잔차가 평균 + 3σ(MAD 기반)를 넘으면 표시.

합의 규칙
  - 방법 중 2개 이상이 같은 주를 표시하면 "경보", 1개면 "주의", 0개면 "정상".

한계
  - 정답(공식 유행 시작일)이 없으므로 "최적"은 증명하지 않는다. 대신 절기별 첫 경보 시점과
    비유행기 오경보 수를 방법끼리 비교해 드러나는 차이만 보고한다.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from statsmodels.tsa.seasonal import STL

ALERT_METHODS = ["threshold", "ears_c1", "ears_c2", "ears_c3", "cusum", "stl"]
EARS_FLOOR_SD = 1.0      # 표준편차가 0에 가까울 때 점수가 폭주하지 않도록 하는 하한
THRESHOLD_K = 2.0        # 유행기준선 = 평균 + k·표준편차
CUSUM_K = 1.0            # 기준 대비 허용 여유(표준편차 단위)
CUSUM_H = 5.0            # 누적합 경보 한계
STL_SIGMA = 3.0          # 잔차 경보 한계(MAD 기반 표준편차 배수)


def load_weekly(path) -> pd.DataFrame:
    """day17_ili_weekly.csv를 읽어 시즌·절기 내 순서가 붙은 표로 만든다."""
    df = pd.read_csv(path)
    df["시작일"] = pd.to_datetime(df["시작일"])
    df["시즌"] = df["절기"].str.extract(r"\((\d{4}-\d{4})")[0]
    df = df.sort_values("시작일").reset_index(drop=True)
    return df


def season_baselines(df: pd.DataFrame, n_prev: int = 3) -> dict[str, tuple[float, float]]:
    """절기별 비유행 기준(평균, 표준편차). 직전 n_prev개 절기의 값 중 중앙값 이하만 쓴다.

    과거 절기가 없는 첫 절기는 기준이 없어 결과에 들어가지 않는다.
    """
    seasons = list(dict.fromkeys(df["시즌"]))
    baselines = {}
    for i, season in enumerate(seasons):
        prev = seasons[max(0, i - n_prev):i]
        if not prev:
            continue
        past = df[df["시즌"].isin(prev)]["ili"]
        non_epi = past[past <= past.median()]
        baselines[season] = (non_epi.mean(), max(non_epi.std(ddof=1), EARS_FLOOR_SD))
    return baselines


def threshold_flags(df: pd.DataFrame, k: float = THRESHOLD_K) -> pd.Series:
    """유행기준선: 절기 기준 평균 + k·표준편차를 넘는 주를 표시한다."""
    flags = pd.Series(False, index=df.index)
    for season, (mu, sd) in season_baselines(df).items():
        mask = df["시즌"] == season
        flags[mask] = df.loc[mask, "ili"] > mu + k * sd
    return flags


def ears_scores(x: pd.Series, base: int = 7, guard: int = 0) -> pd.Series:
    """EARS 표준화 점수. 직전 base주(guard주 제외) 평균·표준편차 대비 (x_t − μ) / σ."""
    values = x.to_numpy(dtype=float)
    out = np.full(len(values), np.nan)
    for t in range(base + guard, len(values)):
        window = values[t - guard - base:t - guard]
        mu = window.mean()
        sd = max(window.std(ddof=1), EARS_FLOOR_SD)
        out[t] = (values[t] - mu) / sd
    return pd.Series(out, index=x.index)


def ears_flags(df: pd.DataFrame) -> dict[str, pd.Series]:
    """EARS C1(보호구간 없음), C2(1주 보호구간), C3(C2 최근 3주 합). 기준값 3."""
    c1 = ears_scores(df["ili"], base=7, guard=0)
    c2 = ears_scores(df["ili"], base=7, guard=1)
    c3 = c2.rolling(3, min_periods=3).sum()
    return {
        "ears_c1": c1 > 3,
        "ears_c2": c2 > 3,
        "ears_c3": c3 > 3 * np.sqrt(3),  # 3주 합의 표준오차(√3)를 반영한 기준
    }


def cusum_flags(df: pd.DataFrame, k: float = CUSUM_K, h: float = CUSUM_H) -> pd.Series:
    """절기 기준 CUSUM. 비유행 기준(평균·표준편차) 대비 누적 편차가 h를 넘으면 표시.

    절기마다 누적합을 0부터 다시 시작한다. 기준이 없는 첫 절기는 표시하지 않는다.
    """
    flags = pd.Series(False, index=df.index)
    for season, (mu, sd) in season_baselines(df).items():
        s = 0.0
        for idx, value in df.loc[df["시즌"] == season, "ili"].items():
            s = max(0.0, s + (value - mu) / sd - k)
            flags[idx] = s > h
    return flags


def stl_flags(df: pd.DataFrame, period: int = 52) -> pd.Series:
    """주 단위 STL 잔차 경보. 주 간격이 빈 곳은 선형 보간 후 분해한다."""
    s = df.set_index("시작일")["ili"].asfreq("7D").interpolate()
    resid = STL(s, period=period, robust=True).fit().resid
    med = resid.median()
    mad_sd = 1.4826 * (resid - med).abs().median()
    flags_weekly = resid > med + STL_SIGMA * mad_sd
    # 원래 관측 주(df의 행)에 맞춰 되돌린다. 보간으로 생긴 빈 주는 제외된다.
    aligned = flags_weekly.reindex(df["시작일"]).fillna(False).to_numpy()
    return pd.Series(aligned, index=df.index)


def run_all(df: pd.DataFrame) -> pd.DataFrame:
    """네 가지 방법을 돌려 방법별 경보 열과 합의 등급을 붙인 표를 돌려준다."""
    out = df.copy()
    out["threshold"] = threshold_flags(df)
    for name, flags in ears_flags(df).items():
        out[name] = flags.fillna(False).astype(bool)
    out["cusum"] = cusum_flags(df)
    out["stl"] = stl_flags(df)

    out["n_flags"] = out[ALERT_METHODS].sum(axis=1)
    out["level"] = np.select(
        [out["n_flags"] >= 2, out["n_flags"] == 1],
        ["경보", "주의"],
        default="정상",
    )
    return out


def season_onsets(out: pd.DataFrame) -> pd.DataFrame:
    """절기별·방법별 첫 경보 날짜. 방법끼리 얼마나 일찍 잡는지 비교할 때 쓴다."""
    rows = []
    for season, sub in out.groupby("시즌", sort=False):
        row = {"시즌": season}
        for m in ALERT_METHODS:
            hit = sub.loc[sub[m], "시작일"]
            row[m] = hit.min().date() if len(hit) else None
        rows.append(row)
    return pd.DataFrame(rows)


def false_alarm_weeks(out: pd.DataFrame, low_ili: float = 5.0) -> pd.Series:
    """ILI가 낮은(비유행으로 볼 만한) 주에 울린 방법별 경보 수."""
    quiet = out[out["ili"] <= low_ili]
    return quiet[ALERT_METHODS].sum().rename("비유행주_경보수")
