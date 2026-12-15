"""우리 동네 병원 찾기 — 실행: uv run streamlit run app/hospital_finder.py"""
import pandas as pd
import streamlit as st

st.set_page_config(page_title="우리 동네 병원 찾기", page_icon="🏥")
st.title("🏥 우리 동네 병원 찾기")


@st.cache_data
def load() -> pd.DataFrame:
    return pd.read_csv("exports/day12/places.csv")


places = load()
gu_list = sorted(places["구"].dropna().unique())
gu = st.selectbox("어느 구인가요?", gu_list, index=gu_list.index("영등포구") if "영등포구" in gu_list else 0)
st.caption("출처: 건강보험심사평가원 「전국 병의원 및 약국 현황」(공공데이터포털, 2026-09-30 기준) · 등록 정보이므로 방문 전 전화 확인")

c1, c2, c3 = st.columns(3)
need_sun = c1.checkbox("일요일 진료")
need_er = c2.checkbox("야간 응급실")
need_peds = c3.checkbox("소아청소년과")
kinds = st.multiselect("종별", sorted(places["종별"].unique()), default=[])

view = places[places["구"] == gu]
if need_sun:
    view = view[view["일요일진료"]]
if need_er:
    view = view[view["야간응급실"]]
if need_peds:
    view = view[view["소아청소년과"]]
if kinds:
    view = view[view["종별"].isin(kinds)]

m1, m2, m3 = st.columns(3)
m1.metric(f"{gu} 전체 기관", f"{int((places['구'] == gu).sum()):,}곳")
m2.metric("조건에 맞는 기관", f"{len(view):,}곳")
m3.metric("그중 MRI 보유", f"{int((view['MRI대수'] > 0).sum())}곳")

pts = view.dropna(subset=["위도", "경도"]).rename(columns={"위도": "lat", "경도": "lon"})
if len(pts):
    st.map(pts, size=25)
st.dataframe(view[["이름", "종별", "주소", "전화"]], hide_index=True)

# ── 확장 A: 실시간 API로 지금 건수 확인 ─────────────────────────
import os
from pathlib import Path

import requests


def data_key() -> str | None:
    env = Path(".env")
    if not env.exists():
        return None
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.startswith("DATA_GO_KR_KEY="):
            return line.split("=", 1)[1].strip()
    return None


st.subheader("🌐 지금 API로 다시 세기")
key = data_key()
if not key:
    st.info(".env에 DATA_GO_KR_KEY가 없어 건너뜁니다(3교시 참고).")
elif st.button("API로 지금 건수 확인"):
    host = os.environ.get("HIRA_HOST", "https://apis.data.go.kr")
    row = places[places["구"] == gu].iloc[0]
    r = requests.get(f"{host}/B551182/hospInfoServicev2/getHospBasisList", timeout=20, params={
        "serviceKey": key, "pageNo": 1, "numOfRows": 1, "_type": "json",
        "sidoCd": str(row["시도코드"]), "sgguCd": str(row["구코드"])})
    if r.status_code != 200 or not r.text.lstrip().startswith("{"):
        st.error(f"API 오류 HTTP {r.status_code}: {r.text[:150]}")
    else:
        now_total = r.json()["response"]["body"]["totalCount"]
        file_total = int((places["구"] == gu).sum())
        st.metric(f"{gu} 지금(API)", f"{now_total:,}곳", f"{now_total - file_total:+,} (파일 2026-09-30 대비)")
        
# ── 확장 B: 고른 병원 근처 약국 ──────────────────────────────
from pathlib import Path

st.subheader("💊 이 병원 근처 약국")


@st.cache_data
def pharmacies() -> pd.DataFrame:
    folder = sorted(Path("data/interim/hira").iterdir())[-1]
    df = pd.read_csv(folder / "pharmacies.csv", dtype=str)
    df["lat"] = pd.to_numeric(df["좌표(Y)"], errors="coerce")
    df["lon"] = pd.to_numeric(df["좌표(X)"], errors="coerce")
    return df


if len(pts):
    target = st.selectbox("어느 병원 근처?", pts["이름"].head(200))
    p = pts[pts["이름"] == target].iloc[0]
    ph = pharmacies()
    ph["거리m"] = (((ph["lat"] - p["lat"]) * 111000) ** 2 + ((ph["lon"] - p["lon"]) * 88000) ** 2) ** 0.5
    st.dataframe(ph.nsmallest(5, "거리m")[["요양기관명", "주소", "전화번호", "거리m"]].round({"거리m": 0}), hide_index=True)