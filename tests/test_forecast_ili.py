"""scripts/forecast_ili.py 검증: 누수 없음 · 재현성 · 지표 계산."""

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "data" / "interim" / "d16_flu_sheet_snapshot.csv"

spec = importlib.util.spec_from_file_location("forecast_ili", ROOT / "scripts" / "forecast_ili.py")
fi = importlib.util.module_from_spec(spec)
sys.modules["forecast_ili"] = fi  # dataclass가 모듈을 찾을 수 있도록 등록
spec.loader.exec_module(fi)

pytestmark = pytest.mark.skipif(not SNAPSHOT.exists(), reason="시트 스냅샷 CSV 없음")


@pytest.fixture(scope="module")
def df():
    return fi.load_from_csv(SNAPSHOT)


def test_series_is_weekly_and_sorted(df):
    assert df.index.is_monotonic_increasing
    assert (np.diff(df.index.values).astype("timedelta64[D]").astype(int) == 7).all()
    # 2022-23 절기의 53주가 날짜로 들어 있다
    assert ((df["season"] == "2022-2023") & (df["week"] == 53)).sum() == 1


def test_covid_dummy_only_on_two_seasons(df):
    on = set(df.loc[df["covid"] == 1, "season"])
    assert on == {"2020-2021", "2021-2022"}


@pytest.mark.parametrize("cut", [150, 300, 420])
def test_features_do_not_use_future_values(df, cut):
    """t 이후 값을 아무리 바꿔도 t 이하 행의 특성은 그대로여야 한다."""
    X0 = fi.make_features(df)
    d2 = df.copy()
    rng = np.random.default_rng(0)
    for c in ["ili", "kriss", "lab", "ari", "nedis"]:
        d2.loc[d2.index[cut + 1 :], c] = rng.uniform(0, 5000, len(d2) - cut - 1)
    d2["L"] = np.log1p(d2["ili"])
    X1 = fi.make_features(d2)
    pd.testing.assert_frame_equal(X0.iloc[: cut + 1], X1.iloc[: cut + 1])


@pytest.mark.parametrize("h", [1, 2, 3, 4])
def test_training_rows_targets_never_after_origin(df, h):
    y = fi.make_target(df, h)
    o = 300
    rows = fi.train_rows(o, h, y)
    assert rows.max() + h <= o
    # 학습 목표값은 o 이하 위치의 ILI만으로 계산된다: o 이후를 바꿔도 같은 값
    d2 = df.copy()
    d2.loc[d2.index[o + 1 :], "ili"] = 9999.0
    d2["L"] = np.log1p(d2["ili"])
    y2 = fi.make_target(d2, h)
    np.testing.assert_allclose(y.iloc[rows].to_numpy(), y2.iloc[rows].to_numpy())


def test_sarimax_forecast_uses_only_data_up_to_origin(df):
    """시점 o의 SARIMAX 예측은 o 이후 값을 바꿔도 같다(롤링 함수 자체 확인)."""
    cfg = fi.SarimaxCfg(1, 0, 1, 2)
    origins = fi.origin_positions(df, fi.ROLL_START)[:6]
    a = fi.sarimax_rolling(df, cfg, origins, refit_every=4)
    d2 = df.copy()
    d2.loc[d2.index[origins[-1] + 1 :], "ili"] = 500.0
    d2["L"] = np.log1p(d2["ili"])
    b = fi.sarimax_rolling(d2, cfg, origins, refit_every=4)
    for o in origins:
        np.testing.assert_allclose(np.array(list(a[o].values())), np.array(list(b[o].values())), rtol=1e-8)


def test_lgbm_is_reproducible_with_fixed_seed(df):
    X = fi.make_features(df)
    y = fi.make_target(df, 2)
    rows = fi.train_rows(350, 2, y)
    p1 = fi.lgbm_predict(fi.fit_lgbm_quantiles(X, y, rows), X.iloc[[350]], df["L"].iloc[350])
    p2 = fi.lgbm_predict(fi.fit_lgbm_quantiles(X, y, rows), X.iloc[[350]], df["L"].iloc[350])
    assert p1 == p2
    assert p1[0] <= p1[1] <= p1[2]


def test_seasonal_naive_is_52_weeks_back(df):
    o = 400
    lo, med, hi = fi.snaive_forecast(df, o, 1)
    ref = df.index[o] + pd.Timedelta(weeks=1) - pd.Timedelta(weeks=52)
    assert med == df.at[ref, "ili"]
    assert lo <= med <= hi


def test_wis_matches_hand_calculation():
    # y=10, 중앙값 8, 구간 [6, 9] → IS = 3 + (2/0.2)*(10-9) = 13, WIS = (0.5*2 + 0.1*13)/1.5
    assert fi.wis(10.0, 8.0, 6.0, 9.0) == pytest.approx((1.0 + 1.3) / 1.5)
    # 구간 안이면 IS = 폭
    assert fi.interval_score(7.0, 6.0, 9.0) == pytest.approx(3.0)


def test_online_weights_ignore_unobserved_targets():
    t = pd.Timestamp("2024-01-07")
    rows = []
    for k in range(10):
        tgt = t - pd.Timedelta(weeks=k)
        rows.append(dict(model="sarimax", h=1, target=tgt, y=10.0, med=12.0))  # 오차 2
        rows.append(dict(model="lgbm", h=1, target=tgt, y=10.0, med=11.0))  # 오차 1
    # 미래 대상주의 거대 오차는 무시되어야 한다
    rows.append(dict(model="lgbm", h=1, target=t + pd.Timedelta(weeks=1), y=10.0, med=1000.0))
    ws, wl = fi.online_weights(rows, t, 1)
    assert ws == pytest.approx(1 / 3)
    assert wl == pytest.approx(2 / 3)
