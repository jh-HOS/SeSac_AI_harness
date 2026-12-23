"""ILI 1~4주 예측: SARIMAX(동적 조화 회귀) · LightGBM(분위 직접 예측) · 앙상블.

입력: appsscripts_test 스프레드시트의 D16_독감감시 시트(실제 질병관리청 표본감시 값).
출력: 같은 스프레드시트의 D17_예측 · D17_예측검증 · D17_예측이력 · D17_예측메타 시트,
      그리고 reports/tables/day17_forecast_*.csv 사본.

실행 예:
  uv run python scripts/forecast_ili.py                       # 시트 읽기 → 학습·검증 → 시트 쓰기
  uv run python scripts/forecast_ili.py --no-write            # 시트에 쓰지 않고 CSV만
  uv run python scripts/forecast_ili.py --input-csv data/interim/d16_flu_sheet_snapshot.csv --no-write

인증(OAuth 데스크톱):
  GCP 콘솔에서 'OAuth 클라이언트 ID(데스크톱 앱)'를 만들고 JSON을 내려받아
  HC_GSHEETS_CLIENT 환경변수에 경로를 넣는다(기본 ~/.config/gspread/credentials.json).
  처음 한 번 브라우저 로그인 후 토큰이 HC_GSHEETS_TOKEN(기본 ~/.config/gspread/authorized_user.json)에 저장된다.
  두 파일 모두 저장소 밖에 두며 커밋하지 않는다.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
import time
import warnings
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

SHEET_ID = "1BdDc54Kplm3M3XCytWwzTxFxjdwbRhToXf9gBHpWqoo"
INPUT_SHEET = "D16_독감감시"
OUT_FORECAST = "D17_예측"
OUT_VALID = "D17_예측검증"
OUT_HISTORY = "D17_예측이력"
OUT_META = "D17_예측메타"

KST = timezone(timedelta(hours=9))
SEED = 42
HORIZONS = (1, 2, 3, 4)
QUANTILES = (0.1, 0.5, 0.9)
ALPHA = 0.2  # 80% 예측구간
PERIOD = 365.25 / 7  # 주 단위 연주기
COVID_SEASONS = ("2020-2021", "2021-2022")
ROLL_START = "2022-08-28"  # 2022-23 절기 첫 주(36주) 시작일 — 롤링 검증의 첫 예측 시점
TUNE_END = "2023-08-27"  # 2022-23 절기 마지막 주 — SARIMAX 차수 최종 선택 구간의 끝
HOLDOUT_START = "2023-09-03"  # 2023-24 절기 첫 주 — 선택에 쓰지 않은 구간
MIN_ERR_FOR_WEIGHT = 8
HISTORY_BACKTEST_ORIGINS = 52

COLS = {
    "절기": "season",
    "주": "week",
    "순서": "order",
    "시작일": "date",
    "유행기준": "threshold",
    "ILI": "ili",
    "KRISS검출률": "kriss",
    "LAB검출률": "lab",
    "ARI인플루엔자": "ari",
    "SARI인플루엔자": "sari",
    "NEDIS응급실": "nedis",
}
MODEL_KO = {"sarimax": "SARIMAX", "lgbm": "LightGBM", "ens": "앙상블", "naive": "단순기준", "snaive": "계절단순기준"}

LGB_PARAMS = dict(
    objective="quantile",
    num_leaves=7,
    max_depth=3,
    learning_rate=0.05,
    min_data_in_leaf=15,
    bagging_fraction=0.8,
    bagging_freq=1,
    feature_fraction=0.8,
    lambda_l2=1.0,
    seed=SEED,
    deterministic=True,
    force_col_wise=True,
    num_threads=1,
    verbose=-1,
)
LGB_MAX_TREES = 400  # 상한. 실제 트리 수는 시간 순서 검증 조기 종료로 정한다.
LGB_VALID_WEEKS = 52
LGB_EARLY_STOP = 30
LGB_MIN_TREES = 20


# ───────────────────────────── 데이터 ─────────────────────────────
def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype("string").str.replace(",", "", regex=False).str.strip(), errors="coerce").astype("float64")


def tidy(raw: pd.DataFrame) -> pd.DataFrame:
    """시트 원본 → 시작일 기준 연속 주간 시계열. 값은 만들지 않고, 빠진 주는 NaN으로 둔다."""
    missing = [k for k in COLS if k not in raw.columns]
    if missing:
        raise ValueError(f"{INPUT_SHEET} 시트에 필요한 열이 없습니다: {missing}")
    df = raw[list(COLS)].rename(columns=COLS).copy()
    df["date"] = pd.to_datetime(df["date"].astype("string").str.strip(), errors="coerce")
    df = df.dropna(subset=["date"])
    for c in ["week", "order", "threshold", "ili", "kriss", "lab", "ari", "sari", "nedis"]:
        df[c] = _num(df[c])
    df["season"] = df["season"].astype("string").str.strip()
    df = df.sort_values("date").drop_duplicates("date", keep="last").set_index("date")
    full = pd.date_range(df.index.min(), df.index.max(), freq="7D")
    if len(full) != len(df) or not full.equals(df.index):
        # 요일이 어긋난 행이 있으면 그대로 두고 경고한다(값을 옮기거나 만들지 않는다)
        off = df.index.difference(full)
        if len(off):
            warnings.warn(f"7일 간격에서 벗어난 시작일 {len(off)}개: {list(off[:3])}")
        df = df.reindex(full.union(df.index))
    df.index.name = "date"
    # 아직 집계 중인 꼬리 주(ILI 결측)는 학습·예측 시점에서 제외
    last_obs = df["ili"].last_valid_index()
    df = df.loc[:last_obs].copy()
    df["covid"] = df["season"].isin(COVID_SEASONS).astype(float)
    df["L"] = np.log1p(df["ili"])
    return df


def load_from_csv(path: str | Path) -> pd.DataFrame:
    return tidy(pd.read_csv(path, dtype=str, encoding="utf-8"))


def gspread_client():
    import gspread

    client = os.environ.get("HC_GSHEETS_CLIENT", str(Path.home() / ".config" / "gspread" / "credentials.json"))
    token = os.environ.get("HC_GSHEETS_TOKEN", str(Path.home() / ".config" / "gspread" / "authorized_user.json"))
    if not Path(client).exists() and not Path(token).exists():
        raise SystemExit(
            "OAuth 클라이언트 파일이 없습니다. GCP에서 'OAuth 클라이언트 ID(데스크톱 앱)' JSON을 내려받아 "
            f"{client} 에 두거나 HC_GSHEETS_CLIENT 환경변수로 경로를 지정하세요. "
            "시트에 쓰지 않으려면 --no-write --input-csv 를 쓰세요."
        )
    return gspread.oauth(credentials_filename=client, authorized_user_filename=token)


def load_from_sheet(gc, sheet_id: str) -> pd.DataFrame:
    ws = gc.open_by_key(sheet_id).worksheet(INPUT_SHEET)
    values = ws.get_all_values()
    raw = pd.DataFrame(values[1:], columns=values[0])
    return tidy(raw)


# ───────────────────────────── 특성(LightGBM) ─────────────────────────────
SIGNALS = ("L", "kriss", "lab", "ari_l", "nedis_l")


def make_features(df: pd.DataFrame) -> pd.DataFrame:
    """행 t의 특성은 t 이하의 값만 쓴다(shift 양수만 사용). 대상주 값은 넣지 않는다."""
    x = pd.DataFrame(index=df.index)
    base = pd.DataFrame(
        {
            "L": df["L"],
            "kriss": df["kriss"],
            "lab": df["lab"],
            "ari_l": np.log1p(df["ari"]),
            "nedis_l": np.log1p(df["nedis"]),
        },
        index=df.index,
    )
    for s in SIGNALS:
        for lag in range(4):
            x[f"{s}_lag{lag}"] = base[s].shift(lag)
        x[f"{s}_d1"] = base[s] - base[s].shift(1)
    doy = df.index.day_of_year.to_numpy()
    x["season_sin"] = np.sin(2 * np.pi * doy / 365.25)
    x["season_cos"] = np.cos(2 * np.pi * doy / 365.25)
    x["covid"] = df["covid"]
    return x


def make_target(df: pd.DataFrame, h: int) -> pd.Series:
    """h주 뒤 log1p(ILI)와 현재 log1p(ILI)의 차이. 학습용으로만 쓰며 특성에는 들어가지 않는다."""
    return df["L"].shift(-h) - df["L"]


def train_rows(n_upto: int, h: int, y: pd.Series) -> np.ndarray:
    """예측 시점 위치 o(=n_upto)에서 쓸 수 있는 학습 행: 대상주(i+h)가 o 이하이고 목표값이 관측된 행."""
    idx = np.arange(0, n_upto - h + 1)
    return idx[~np.isnan(y.to_numpy()[idx])]


# ───────────────────────────── 모델 ─────────────────────────────
def fourier(dates: pd.DatetimeIndex, t0: pd.Timestamp, K: int) -> pd.DataFrame:
    t = ((dates - t0).days / 7.0).to_numpy()
    cols = {}
    for k in range(1, K + 1):
        cols[f"s{k}"] = np.sin(2 * np.pi * k * t / PERIOD)
        cols[f"c{k}"] = np.cos(2 * np.pi * k * t / PERIOD)
    return pd.DataFrame(cols, index=dates)


def sarimax_exog(dates: pd.DatetimeIndex, t0: pd.Timestamp, K: int, covid: np.ndarray) -> pd.DataFrame:
    ex = fourier(dates, t0, K)
    ex["covid"] = covid
    return ex


@dataclass
class SarimaxCfg:
    p: int
    d: int
    q: int
    K: int

    def label(self) -> str:
        return f"ARIMA({self.p},{self.d},{self.q}) + 푸리에 K={self.K}"


def fit_sarimax(y: pd.Series, exog: pd.DataFrame, cfg: SarimaxCfg, start_params=None):
    from statsmodels.tsa.statespace.sarimax import SARIMAX

    mod = SARIMAX(
        y.to_numpy(),
        exog=exog.to_numpy(),
        order=(cfg.p, cfg.d, cfg.q),
        trend="c" if cfg.d == 0 else "n",
        enforce_stationarity=True,
        enforce_invertibility=True,
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return mod.fit(disp=False, maxiter=200, start_params=start_params)


def sarimax_forecast(res, future_exog: pd.DataFrame) -> dict[int, tuple[float, float, float]]:
    fc = res.get_forecast(steps=len(future_exog), exog=future_exog.to_numpy())
    mean = np.asarray(fc.predicted_mean)
    ci = np.asarray(fc.conf_int(alpha=ALPHA))
    out = {}
    for i, h in enumerate(range(1, len(future_exog) + 1)):
        lo, med, hi = np.expm1([ci[i, 0], mean[i], ci[i, 1]])
        out[h] = (max(0.0, lo), max(0.0, med), max(0.0, hi))
    return out


def fit_lgbm_quantiles(X: pd.DataFrame, y: pd.Series, rows: np.ndarray) -> dict[float, object]:
    """분위별 모델. 마지막 52주를 시간 순서 검증셋으로 조기 종료 → 그 트리 수로 전체 재학습."""
    import lightgbm as lgb

    models = {}
    Xtr, ytr = X.iloc[rows], y.iloc[rows]
    n_val = min(LGB_VALID_WEEKS, max(10, len(rows) // 5))
    fit_part, val_part = slice(0, len(rows) - n_val), slice(len(rows) - n_val, len(rows))
    for q in QUANTILES:
        params = {**LGB_PARAMS, "alpha": q, "metric": "quantile"}
        dtr = lgb.Dataset(Xtr.iloc[fit_part], ytr.iloc[fit_part], free_raw_data=False)
        dva = lgb.Dataset(Xtr.iloc[val_part], ytr.iloc[val_part], reference=dtr, free_raw_data=False)
        probe = lgb.train(
            params, dtr, num_boost_round=LGB_MAX_TREES, valid_sets=[dva],
            callbacks=[lgb.early_stopping(LGB_EARLY_STOP, verbose=False)],
        )
        best = max(LGB_MIN_TREES, int(probe.best_iteration or LGB_MAX_TREES))
        final = lgb.train(params, lgb.Dataset(Xtr, ytr), num_boost_round=best)
        final.n_trees_ = best
        models[q] = final
    return models


def lgbm_predict(models: dict[float, object], x_row: pd.DataFrame, L_now: float) -> tuple[float, float, float]:
    qs = sorted(float(models[q].predict(x_row)[0]) for q in QUANTILES)  # 분위 교차 방지
    lo, med, hi = np.expm1(L_now + np.array(qs))
    return max(0.0, lo), max(0.0, med), max(0.0, hi)


def naive_forecast(df: pd.DataFrame, o: int, h: int) -> tuple[float, float, float]:
    """이번 주 값 유지. 구간은 o 이전의 h주 로그 변화량 분포(10·90분위)."""
    L = df["L"].to_numpy()[: o + 1]
    ch = L[h:] - L[:-h]
    ch = ch[~np.isnan(ch)]
    y0 = df["ili"].iloc[o]
    lo, hi = np.quantile(ch, [ALPHA / 2, 1 - ALPHA / 2])
    return max(0.0, np.expm1(L[o] + lo)), y0, max(0.0, np.expm1(L[o] + hi))


def snaive_forecast(df: pd.DataFrame, o: int, h: int) -> tuple[float, float, float] | None:
    """작년 같은 주(대상주 − 52주=364일)의 값. 구간은 o 이전 '올해 − 작년' 로그 차이 분포."""
    target = df.index[o] + pd.Timedelta(weeks=h)
    ref = target - pd.Timedelta(weeks=52)
    if ref not in df.index or np.isnan(df.at[ref, "ili"]):
        return None
    L = df["L"].iloc[: o + 1]
    diff = (L - L.shift(52)).dropna().to_numpy()
    lo, hi = np.quantile(diff, [ALPHA / 2, 1 - ALPHA / 2])
    Lr = df.at[ref, "L"]
    return max(0.0, np.expm1(Lr + lo)), df.at[ref, "ili"], max(0.0, np.expm1(Lr + hi))


# ───────────────────────────── 지표 ─────────────────────────────
def interval_score(y, lo, hi, alpha=ALPHA):
    return (hi - lo) + (2 / alpha) * np.maximum(0, lo - y) + (2 / alpha) * np.maximum(0, y - hi)


def wis(y, med, lo, hi, alpha=ALPHA):
    """WIS(중앙값 + 80% 구간 1개): (0.5·|y−m| + α/2·IS_α) / (K+0.5), K=1."""
    return (0.5 * np.abs(y - med) + (alpha / 2) * interval_score(y, lo, hi, alpha)) / 1.5


def summarize(bt: pd.DataFrame, period_label: str) -> pd.DataFrame:
    rows = []
    for (m, h), g in bt.groupby(["model", "h"], sort=False):
        g = g.dropna(subset=["y"])
        e = (g["y"] - g["med"]).abs()
        epi = g["epi"].astype(bool)
        rows.append(
            dict(
                model=m,
                h=h,
                period=period_label,
                n=len(g),
                mae=e.mean(),
                wis=wis(g["y"], g["med"], g["lo"], g["hi"]).mean(),
                cover=((g["y"] >= g["lo"]) & (g["y"] <= g["hi"])).mean(),
                mae_epi=e[epi].mean() if epi.any() else np.nan,
                mae_non=e[~epi].mean() if (~epi).any() else np.nan,
                n_epi=int(epi.sum()),
            )
        )
    out = pd.DataFrame(rows)
    base = out[out.model == "naive"].set_index("h")["mae"]
    sbase = out[out.model == "snaive"].set_index("h")["mae"]
    out["naive_mae"] = out["h"].map(base)
    out["snaive_mae"] = out["h"].map(sbase)
    return out


# ───────────────────────────── 롤링 검증 ─────────────────────────────
@dataclass
class Run:
    df: pd.DataFrame
    cfg: SarimaxCfg | None = None
    aic_table: list = field(default_factory=list)
    tune_table: list = field(default_factory=list)
    bt: pd.DataFrame | None = None
    lgb_trees: dict = field(default_factory=dict)
    timings: dict = field(default_factory=dict)


def origin_positions(df: pd.DataFrame, start: str, end: str | None = None) -> list[int]:
    idx = df.index
    pos = [i for i, d in enumerate(idx) if d >= pd.Timestamp(start) and (end is None or d <= pd.Timestamp(end))]
    return [i for i in pos if not np.isnan(df["ili"].iloc[i])]


def sarimax_rolling(df: pd.DataFrame, cfg: SarimaxCfg, origins: list[int], refit_every: int) -> dict:
    """각 시점 o에서 o까지의 자료만으로 예측. refit_every주마다 모수 재추정, 그 사이에는
    모수 고정 상태로 새 관측만 칼만 필터에 추가(append, refit=False)."""
    t0 = df.index[0]
    ex_all = sarimax_exog(df.index, t0, cfg.K, df["covid"].to_numpy())
    out, res, last_fit, params = {}, None, None, None
    for k, o in enumerate(origins):
        if res is None or (o - last_fit) >= refit_every:
            res = fit_sarimax(df["L"].iloc[: o + 1], ex_all.iloc[: o + 1], cfg, start_params=params)
            params, last_fit, upto = res.params, o, o
        else:
            new = df["L"].iloc[upto + 1 : o + 1]
            res = res.append(new.to_numpy(), exog=ex_all.iloc[upto + 1 : o + 1].to_numpy(), refit=False)
            upto = o
        fut_dates = pd.DatetimeIndex([df.index[o] + pd.Timedelta(weeks=h) for h in HORIZONS])
        fut = sarimax_exog(fut_dates, t0, cfg.K, np.zeros(len(fut_dates)))
        out[o] = sarimax_forecast(res, fut)
    return out


def select_sarimax(df: pd.DataFrame, run: Run, refit_every: int, shortlist: int = 4) -> SarimaxCfg:
    """1) 롤링 시작 이전 자료로 AIC 비교 → 상위 후보, 2) 2022-23 절기 롤링 MAE로 최종 선택."""
    o0 = origin_positions(df, ROLL_START)[0]
    y0 = df["L"].iloc[:o0]
    t0 = df.index[0]
    cands = []
    for p, d, q, K in itertools.product(range(0, 4), (0, 1), range(0, 3), range(1, 5)):
        if p == 0 and q == 0:
            continue
        cfg = SarimaxCfg(p, d, q, K)
        try:
            ex = sarimax_exog(df.index[:o0], t0, K, df["covid"].to_numpy()[:o0])
            r = fit_sarimax(y0, ex, cfg)
            cands.append((float(r.aic), cfg))
        except Exception as exc:  # 수렴 실패 후보는 제외
            warnings.warn(f"{cfg.label()} 적합 실패: {exc}")
    cands.sort(key=lambda t: t[0])
    run.aic_table = [(c.label(), a) for a, c in cands[:10]]
    tune = origin_positions(df, ROLL_START, TUNE_END)
    best = None
    for aic, cfg in cands[:shortlist]:
        fc = sarimax_rolling(df, cfg, tune, refit_every)
        errs = []
        for o, d in fc.items():
            for h, (lo, med, hi) in d.items():
                t = o + h
                if t < len(df) and not np.isnan(df["ili"].iloc[t]):
                    errs.append(abs(df["ili"].iloc[t] - med))
        mae = float(np.mean(errs))
        run.tune_table.append((cfg.label(), aic, mae))
        if best is None or mae < best[0]:
            best = (mae, cfg)
    return best[1]


def online_weights(bt_rows: list[dict], origin_date: pd.Timestamp, h: int) -> tuple[float, float]:
    """origin_date 이전에 '대상주가 이미 관측된' 과거 예측의 MAE 역수 가중치(SARIMAX, LightGBM)."""
    errs = {"sarimax": [], "lgbm": []}
    for r in bt_rows:
        if r["h"] == h and r["model"] in errs and r["target"] <= origin_date and not np.isnan(r["y"]):
            errs[r["model"]].append(abs(r["y"] - r["med"]))
    if min(len(errs["sarimax"]), len(errs["lgbm"])) < MIN_ERR_FOR_WEIGHT:
        return 0.5, 0.5
    inv = {m: 1.0 / max(1e-6, float(np.mean(v))) for m, v in errs.items()}
    s = inv["sarimax"] + inv["lgbm"]
    return inv["sarimax"] / s, inv["lgbm"] / s


def combine(a: tuple, b: tuple, wa: float, wb: float) -> tuple[float, float, float]:
    """분위 평균(같은 가중치로 하한·중앙·상한을 각각 가중 평균)."""
    return tuple(wa * x + wb * y for x, y in zip(a, b))


def backtest(df: pd.DataFrame, run: Run, refit_every: int, lgb_refit_every: int, log=print) -> pd.DataFrame:
    X = make_features(df)
    ys = {h: make_target(df, h) for h in HORIZONS}
    origins = origin_positions(df, ROLL_START)
    # 마지막 시점(실시간 예측)까지 포함해도 되지만 대상주가 없으므로 검증에는 관측된 것만 남는다
    t = time.time()
    sar = sarimax_rolling(df, run.cfg, origins, refit_every)
    run.timings["sarimax_rolling_s"] = round(time.time() - t, 1)
    log(f"  SARIMAX 롤링 {len(origins)}시점 {run.timings['sarimax_rolling_s']}s")

    t = time.time()
    lgb_fc: dict[int, dict[int, tuple]] = {o: {} for o in origins}
    trees = {h: [] for h in HORIZONS}
    for h in HORIZONS:
        models, fitted_at = None, None
        for o in origins:
            if models is None or (o - fitted_at) >= lgb_refit_every:
                rows = train_rows(o, h, ys[h])
                models, fitted_at = fit_lgbm_quantiles(X, ys[h], rows), o
                trees[h].append(models[0.5].n_trees_)
            lgb_fc[o][h] = lgbm_predict(models, X.iloc[[o]], df["L"].iloc[o])
    run.timings["lgbm_rolling_s"] = round(time.time() - t, 1)
    run.lgb_trees = {h: int(np.median(v)) for h, v in trees.items()}
    log(f"  LightGBM 롤링 {run.timings['lgbm_rolling_s']}s")

    rows: list[dict] = []
    for o in origins:
        od = df.index[o]
        for h in HORIZONS:
            tdate = od + pd.Timedelta(weeks=h)
            y = df.at[tdate, "ili"] if tdate in df.index else np.nan
            thr = df.at[tdate, "threshold"] if tdate in df.index else np.nan
            base = dict(origin=od, h=h, target=tdate, y=y, epi=bool(y > thr) if not np.isnan(y) else False)
            s = sar[o][h]
            g = lgb_fc[o][h]
            ws, wl = online_weights(rows, od, h)
            e = combine(s, g, ws, wl)
            nv = naive_forecast(df, o, h)
            sn = snaive_forecast(df, o, h)
            for m, v in (("sarimax", s), ("lgbm", g), ("ens", e), ("naive", nv), ("snaive", sn)):
                if v is None:
                    continue
                rows.append(dict(base, model=m, lo=v[0], med=v[1], hi=v[2], w_sarimax=ws if m == "ens" else np.nan))
    return pd.DataFrame(rows)


def final_forecast(df: pd.DataFrame, run: Run, bt: pd.DataFrame) -> pd.DataFrame:
    o = len(df) - 1
    od = df.index[o]
    t0 = df.index[0]
    ex = sarimax_exog(df.index, t0, run.cfg.K, df["covid"].to_numpy())
    res = fit_sarimax(df["L"], ex, run.cfg)
    fut_dates = pd.DatetimeIndex([od + pd.Timedelta(weeks=h) for h in HORIZONS])
    sar = sarimax_forecast(res, sarimax_exog(fut_dates, t0, run.cfg.K, np.zeros(len(HORIZONS))))
    X = make_features(df)
    hist = bt.to_dict("records")
    rows = []
    run.final_weights = {}
    run.final_trees = {}
    for h in HORIZONS:
        y = make_target(df, h)
        models = fit_lgbm_quantiles(X, y, train_rows(o, h, y))
        run.final_trees[h] = models[0.5].n_trees_
        g = lgbm_predict(models, X.iloc[[o]], df["L"].iloc[o])
        ws, wl = online_weights(hist, od, h)
        run.final_weights[h] = (ws, wl)
        e = combine(sar[h], g, ws, wl)
        for m, v in (("sarimax", sar[h]), ("lgbm", g), ("ens", e)):
            rows.append(dict(origin=od, h=h, target=fut_dates[h - 1], model=m, lo=v[0], med=v[1], hi=v[2]))
    run.final_sarimax_params = {k: float(v) for k, v in zip(res.model.param_names, res.params)}
    return pd.DataFrame(rows)


# ───────────────────────────── 시트 행 만들기 ─────────────────────────────
def r1(x):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), 2)


def forecast_rows(df, fc, created):
    o = df.index[-1]
    season, week = df.at[o, "season"], df.at[o, "week"]
    head = ["예측기준일", "기준절기", "기준주", "모델", "h", "대상주시작일", "예측값", "하한", "상한", "생성시각"]
    body = [
        [o.strftime("%Y-%m-%d"), str(season), int(week), MODEL_KO[r.model], int(r.h), r.target.strftime("%Y-%m-%d"),
         r1(r.med), r1(r.lo), r1(r.hi), created]
        for r in fc.itertuples()
    ]
    return head, body


def validation_rows(summ):
    head = ["모델", "h", "검증기간", "예측수", "MAE", "WIS", "구간적중률", "유행기MAE", "비유행기MAE", "유행기예측수",
            "기준모델MAE", "계절기준MAE", "기준대비"]
    body = []
    for r in summ.itertuples():
        verdict = ""
        if r.model in ("sarimax", "lgbm", "ens"):
            verdict = "기준보다 나쁨" if r.mae > r.naive_mae else "기준보다 나음"
        body.append([MODEL_KO[r.model], int(r.h), r.period, int(r.n), r1(r.mae), r1(r.wis), r1(r.cover),
                     r1(r.mae_epi), r1(r.mae_non), int(r.n_epi), r1(r.naive_mae), r1(r.snaive_mae), verdict])
    return head, body


HIST_HEAD = ["구분", "예측기준일", "모델", "h", "대상주시작일", "예측값", "하한", "상한", "실측", "생성시각"]


def history_rows(df, bt, fc, created, previous: list[list] | None):
    """백테스트(최근 52개 시점)는 매번 새로 쓰고, 실운영 예측은 이전 기록을 보존하며 실측만 채운다."""
    keep_origins = sorted(bt["origin"].unique())[-HISTORY_BACKTEST_ORIGINS:]
    rows = []
    for r in bt[bt.origin.isin(keep_origins) & bt.model.isin(["sarimax", "lgbm", "ens", "naive"])].itertuples():
        rows.append(["백테스트", r.origin.strftime("%Y-%m-%d"), MODEL_KO[r.model], int(r.h), r.target.strftime("%Y-%m-%d"),
                     r1(r.med), r1(r.lo), r1(r.hi), r1(r.y), created])
    live = {}
    for p in previous or []:
        if p and p[0] == "실운영":
            live[(p[1], p[2], str(p[3]))] = list(p) + [""] * (len(HIST_HEAD) - len(p))
    for r in fc.itertuples():
        key = (r.origin.strftime("%Y-%m-%d"), MODEL_KO[r.model], str(int(r.h)))
        live[key] = ["실운영", key[0], key[1], int(r.h), r.target.strftime("%Y-%m-%d"), r1(r.med), r1(r.lo), r1(r.hi), None, created]
    for v in live.values():  # 실측 채우기
        td = pd.Timestamp(v[4])
        v[8] = r1(df.at[td, "ili"]) if td in df.index else (v[8] if v[8] not in ("", None) else None)
    rows += sorted(live.values(), key=lambda v: (v[1], v[2], int(v[3])))
    return HIST_HEAD, rows


def meta_rows(df, run, created, source):
    o = df.index[-1]
    lgb_txt = (f"num_leaves={LGB_PARAMS['num_leaves']}, max_depth={LGB_PARAMS['max_depth']}, "
               f"learning_rate={LGB_PARAMS['learning_rate']}, 트리 수 상한 {LGB_MAX_TREES} → "
               f"조기 종료(마지막 {LGB_VALID_WEEKS}주 시간 순서 검증, patience {LGB_EARLY_STOP}), "
               f"min_data_in_leaf={LGB_PARAMS['min_data_in_leaf']}, bagging=0.8, feature_fraction=0.8, lambda_l2=1.0, seed={SEED}")
    w = "; ".join(f"h{h}: SARIMAX {a:.2f} / LightGBM {b:.2f}" for h, (a, b) in run.final_weights.items())
    trees = "; ".join(f"h{h}: {n}" for h, n in run.final_trees.items())
    items = [
        ("생성시각", created),
        ("입력", f"{source} · {INPUT_SHEET}"),
        ("자료범위", f"{df.index[0]:%Y-%m-%d} ~ {o:%Y-%m-%d} ({int(df['ili'].notna().sum())}주, 결측 주는 학습 제외)"),
        ("마지막학습일", f"{o:%Y-%m-%d} ({df.at[o, 'season']} {int(df.at[o, 'week'])}주, 최신 주는 잠정치일 수 있음)"),
        ("SARIMAX", f"log1p(ILI) = 푸리에(주기 365.25/7, K={run.cfg.K}쌍) + 코로나 더미 + {run.cfg.label().split(' +')[0]} 오차, s=52 계절 차수 없음"),
        ("SARIMAX선택", "롤링 시작 전 자료로 AIC 상위 4개 → 2022-23 절기 롤링 MAE 최소"),
        ("LightGBM", f"h=1~4별 직접 예측, 분위 0.1/0.5/0.9, 목표=h주 뒤 log1p(ILI) − 현재 log1p(ILI); {lgb_txt}"),
        ("LightGBM트리수", trees),
        ("특성", "ILI·KRISS검출률·LAB검출률·ARI인플루엔자·NEDIS응급실의 lag0~3, 1주 변화량, 주차 sin/cos, 코로나 더미(예측 시점 이후 값 미사용)"),
        ("앙상블", f"중앙값·하한·상한을 각각 h별 가중 평균(분위 평균). 가중치=예측 시점 이전 롤링 MAE의 역수. {w}"),
        ("검증", f"{ROLL_START}부터 매주 예측 시점 이동(확장 창). SARIMAX는 4주마다 모수 재추정, 사이 주는 모수 고정 후 관측만 추가. LightGBM은 4주마다 재학습"),
        ("코로나", "2020-21·2021-22 절기 = 1인 더미(SARIMAX 외생변수, LightGBM 특성). 미래 주는 0"),
        ("WIS", "중앙값 + 80% 구간 1개로 계산: (0.5·|y−중앙값| + 0.1·구간점수) / 1.5"),
        ("기준모델", "단순기준=이번 주 값 유지, 계절단순기준=52주 전 값. 구간은 과거 로그 변화량 10·90분위"),
    ]
    return ["항목", "값"], [[k, v] for k, v in items]


# ───────────────────────────── 시트 쓰기 ─────────────────────────────
def write_sheet(sh, title, head, body):
    try:
        ws = sh.worksheet(title)
    except Exception:
        ws = sh.add_worksheet(title=title, rows=max(100, len(body) + 10), cols=max(10, len(head)))
    ws.clear()
    vals = [head] + [["" if v is None else v for v in row] for row in body]
    if ws.row_count < len(vals):
        ws.add_rows(len(vals) - ws.row_count)
    ws.update(vals, range_name="A1", value_input_option="RAW")
    ws.freeze(rows=1)


def read_previous_history(sh):
    try:
        return sh.worksheet(OUT_HISTORY).get_all_values()[1:]
    except Exception:
        return []


# ───────────────────────────── main ─────────────────────────────
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sheet-id", default=SHEET_ID)
    ap.add_argument("--input-csv", help="시트 대신 이 CSV(시트와 같은 열)를 입력으로 사용")
    ap.add_argument("--no-write", action="store_true", help="시트에 쓰지 않고 CSV만 저장")
    ap.add_argument("--out-dir", default="reports/tables")
    ap.add_argument("--refit-every", type=int, default=4, help="롤링 검증에서 모수 재추정 간격(주)")
    ap.add_argument("--previous-history-csv", help="--no-write일 때 이전 이력(실운영 행 보존용)")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    np.random.seed(SEED)
    t_all = time.time()

    gc = sh = None
    if a.input_csv:
        df, source = load_from_csv(a.input_csv), f"CSV {a.input_csv}"
    else:
        gc = gspread_client()
        df, source = load_from_sheet(gc, a.sheet_id), f"시트 {a.sheet_id}"
    if not a.no_write:
        gc = gc or gspread_client()
        sh = gc.open_by_key(a.sheet_id)
    print(f"입력 {len(df)}주: {df.index[0]:%Y-%m-%d} ~ {df.index[-1]:%Y-%m-%d} (ILI 결측 {int(df['ili'].isna().sum())}주)")

    run = Run(df=df)
    t = time.time()
    run.cfg = select_sarimax(df, run, a.refit_every)
    run.timings["sarimax_select_s"] = round(time.time() - t, 1)
    print(f"SARIMAX 선택: {run.cfg.label()} ({run.timings['sarimax_select_s']}s)")
    for lab, aic, mae in run.tune_table:
        print(f"  후보 {lab}: AIC {aic:.1f}, 2022-23 롤링 MAE {mae:.2f}")

    bt = backtest(df, run, a.refit_every, a.refit_every)
    fc = final_forecast(df, run, bt)
    summ = pd.concat(
        [summarize(bt, "2022-23절기~현재"),
         summarize(bt[bt.origin >= pd.Timestamp(HOLDOUT_START)], "2023-24절기~현재")],
        ignore_index=True,
    )
    created = datetime.now(KST).strftime("%Y-%m-%d %H:%M")

    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tables = {
        OUT_FORECAST: forecast_rows(df, fc, created),
        OUT_VALID: validation_rows(summ),
        OUT_META: meta_rows(df, run, created, source),
    }
    prev = read_previous_history(sh) if sh is not None else None
    if prev is None and a.previous_history_csv and Path(a.previous_history_csv).exists():
        prev = pd.read_csv(a.previous_history_csv, dtype=str).fillna("").values.tolist()
    tables[OUT_HISTORY] = history_rows(df, bt, fc, created, prev)
    names = {OUT_FORECAST: "forecast", OUT_VALID: "validation", OUT_HISTORY: "history", OUT_META: "meta"}
    for title, (head, body) in tables.items():
        pd.DataFrame(body, columns=head).to_csv(out / f"day17_forecast_{names[title]}.csv", index=False, encoding="utf-8-sig")
    bt.to_csv(out / "day17_forecast_backtest_full.csv", index=False, encoding="utf-8-sig")
    (out / "day17_forecast_selection.json").write_text(
        json.dumps({"aic_top10": run.aic_table, "tune": run.tune_table, "chosen": run.cfg.label(),
                    "sarimax_params": run.final_sarimax_params, "timings": run.timings}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if sh is not None:
        for title, (head, body) in tables.items():
            write_sheet(sh, title, head, body)
        print(f"시트 쓰기 완료: {', '.join(tables)}")
    else:
        print(f"시트 쓰기 생략(--no-write). CSV: {out}/day17_forecast_*.csv")

    show = summ[summ.period == "2022-23절기~현재"]
    print("\n검증(전체 구간) MAE / WIS / 80%적중률")
    for r in show.itertuples():
        print(f"  {MODEL_KO[r.model]:<8} h{r.h}  MAE {r.mae:6.2f}  WIS {r.wis:6.2f}  적중 {r.cover:4.0%}  n={r.n}")
    print(f"\n총 소요 {time.time() - t_all:.0f}s")


if __name__ == "__main__":
    main()
