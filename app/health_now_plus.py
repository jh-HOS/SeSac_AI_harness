"""한 지도로 보는 병원·약국·따릉이 + 구별 혼잡도 — 실행: uv run streamlit run app/health_now_plus.py

- 한 지도에 병원·약국·따릉이 대여소를 함께 그린다.
- 병원을 고르면(지도 클릭 또는 목록) 가까운 약국을 거리순으로, 가까운 따릉이를 함께 강조하고 선으로 잇는다.
  고르지 않은 점은 옅게 보인다.
- 응급실이 있는 병원은 일반 병원보다 크고 진한 빨간색으로 강조한다.
- 서울 실시간 도시데이터(주요 장소 혼잡도)를 구별로 모아 구 바탕색을 4단계로 칠한다(붐빌수록 진한 색).
"""
import json
import os
import math                                   # [추가] 기상청 격자 좌표 변환에 사용
import urllib.parse                           # [추가] 공공데이터포털 요청 주소 만들기
import urllib.request
import xml.etree.ElementTree as ET            # [추가] 공공데이터포털 XML 응답 읽기
from concurrent.futures import ThreadPoolExecutor   # [plus] 혼잡도 장소 여러 곳을 한꺼번에 부르기
from datetime import datetime, timedelta      # [추가] timedelta: 기상청 발표시각 계산
from pathlib import Path

import pandas as pd
import pydeck as pdk                          # [plus] 여러 층(layer)을 한 지도에 겹쳐 그리기 (streamlit에 포함)
import streamlit as st

from hc.seoul import check_result, load_rows, tidy_places, to_hhmm, DAY_NAMES   # [추가] to_hhmm: 운영시간 빈칸 세기

API_HOST = os.environ.get("API_HOST", "http://openapi.seoul.go.kr:8088")
GU_GEOJSON = "https://raw.githubusercontent.com/southkorea/seoul-maps/master/kostat/2013/json/seoul_municipalities_geo_simple.json"


# ══════════════════════════════════════════════════════════════════
# 데이터 불러오기 (health_now.py와 같은 방식)
# ══════════════════════════════════════════════════════════════════
def seoul_key() -> str:
    for line in Path(".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("SEOUL_KEY="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError(".env에 SEOUL_KEY가 없습니다")


def get_json(path: str) -> dict:
    """서울 API를 불러 JSON으로 돌려준다. path 예: 'bikeList/1/1000/'"""
    url = f"{API_HOST}/{seoul_key()}/json/{path}"
    with urllib.request.urlopen(url, timeout=20) as r:
        text = r.read().decode("utf-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError:              # 오류는 JSON이 아니라 XML로 올 때가 있다
        return {"RESULT": text[:200]}


@st.cache_data
def places(service: str) -> pd.DataFrame:
    return load_rows(service)


@st.cache_data(ttl=300)
def live_bikes() -> pd.DataFrame:
    """따릉이 대여소 실시간 현황(1000건씩, 빈 쪽이 나오면 멈춤)."""
    rows = []
    for start in range(1, 5001, 1000):
        body = get_json(f"bikeList/{start}/{start + 999}/")
        if "rentBikeStatus" not in body:
            break
        rows += body["rentBikeStatus"]["row"]
    df = pd.DataFrame(rows)
    return pd.DataFrame({
        "이름": df["stationName"],
        "위도": pd.to_numeric(df["stationLatitude"], errors="coerce"),
        "경도": pd.to_numeric(df["stationLongitude"], errors="coerce"),
        "자전거": pd.to_numeric(df["parkingBikeTotCnt"], errors="coerce").fillna(0).astype(int),
    }).dropna(subset=["위도", "경도"])


def distance_m(lat1, lon1, lat2, lon2):
    """서울 근처에서 쓰는 간단 거리(m) — health_now.py와 같은 근사식."""
    return (((lat1 - lat2) * 111000) ** 2 + ((lon1 - lon2) * 88000) ** 2) ** 0.5


# ══════════════════════════════════════════════════════════════════
# 구별 혼잡도 — 서울 실시간 도시데이터(citydata_ppltn)의 주요 장소를 구로 묶는다
#   장소 → 구 대응은 장소 위치를 보고 직접 정한 것(경계에 걸친 곳은 중심이 있는 구로).
#   서울 밖(서울대공원)·여러 구에 걸친 곳(안양천)은 뺐다. 장소가 없는 구(노원·중랑)는 '정보 없음'.
# ══════════════════════════════════════════════════════════════════
POI_GU = {
    "강남구": [1, 14, 34, 37, 42, 59, 71, 80],
    "강동구": [11, 16, 50],
    "강북구": [26, 36, 96],
    "강서구": [27, 32, 61, 85],
    "관악구": [31, 39],
    "광진구": [15, 21, 87, 93, 102, 104],
    "구로구": [19, 20, 38, 86],
    "금천구": [13],
    "도봉구": [70, 79],
    "동대문구": [49, 56, 81],
    "동작구": [29, 51, 63, 92, 123],
    "마포구": [7, 53, 55, 73, 84, 90, 94, 103, 106],
    "서대문구": [40, 122, 124, 128],
    "서초구": [17, 18, 41, 95, 98, 111, 112],
    "성동구": [25, 45, 68, 101, 107],
    "성북구": [35],
    "송파구": [5, 48, 58, 109, 110, 118, 119, 120, 121, 127],
    "양천구": [44, 117],
    "영등포구": [23, 72, 74, 105, 126],
    "용산구": [4, 30, 46, 47, 76, 77, 82, 89, 108],
    "은평구": [43],
    "종로구": [6, 8, 9, 10, 12, 24, 54, 60, 66, 67, 78, 88, 116, 129],
    "중구": [2, 3, 33, 52, 64, 83, 91, 114, 115, 130],
}
CONGEST_SCORE = {"여유": 1, "보통": 2, "약간 붐빔": 3, "붐빔": 4}
# 등급별 바탕색 (RGBA) — 붐빌수록 연노랑 → 주황 → 진빨강, 정보 없음은 회색
GRADE_COLOR = {
    "여유": [255, 237, 160, 70],
    "보통": [254, 178, 76, 95],
    "약간 붐빔": [240, 59, 32, 115],
    "붐빔": [165, 0, 38, 140],
    "정보 없음": [180, 180, 180, 40],
}


def one_place(code: str) -> dict | None:
    """장소 한 곳의 지금 혼잡도. 실패하면 None(전체가 멈추지 않게)."""
    try:
        body = get_json(f"citydata_ppltn/1/5/{code}")
        row = body["SeoulRtd.citydata_ppltn"][0]
        return {"장소": row["AREA_NM"], "혼잡도": row["AREA_CONGEST_LVL"],
                "인구": f"{int(row['AREA_PPLTN_MIN']):,}~{int(row['AREA_PPLTN_MAX']):,}명", "기준": row["PPLTN_TIME"]}
    except Exception:
        return None


@st.cache_data(ttl=600)                      # 10분 동안은 다시 부르지 않음(장소 100곳 넘게 부르므로)
def gu_congestion() -> tuple[pd.DataFrame, pd.DataFrame]:
    """(장소별 표, 구별 표). 구 등급 = 그 구 장소들 점수(여유1~붐빔4) 평균을 반올림."""
    jobs = [(gu, f"POI{n:03d}") for gu, nums in POI_GU.items() for n in nums]
    with ThreadPoolExecutor(max_workers=16) as ex:
        results = list(ex.map(lambda j: one_place(j[1]), jobs))
    spots = pd.DataFrame([{"구": gu, **r} for (gu, _), r in zip(jobs, results) if r])
    if spots.empty:
        return spots, pd.DataFrame(columns=["구", "장소수", "점수", "등급"])
    spots["점수"] = spots["혼잡도"].map(CONGEST_SCORE)
    by_gu = spots.groupby("구").agg(장소수=("장소", "size"), 점수=("점수", "mean")).reset_index()
    names = {v: k for k, v in CONGEST_SCORE.items()}
    by_gu["등급"] = by_gu["점수"].round().astype(int).clip(1, 4).map(names)
    by_gu["점수"] = by_gu["점수"].round(2)
    return spots, by_gu


@st.cache_data(ttl=86400)
def gu_shapes() -> dict | None:
    """서울 25개 구 경계(GeoJSON). 못 받으면 None → 구 중심 큰 원으로 대신 칠한다."""
    try:
        with urllib.request.urlopen(GU_GEOJSON, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


# ══════════════════════════════════════════════════════════════════
# 화면
# ══════════════════════════════════════════════════════════════════
st.set_page_config(page_title="병원·약국·따릉이 한 지도", page_icon="🗺️", layout="wide")
st.title("🗺️ 병원·약국·따릉이 한 지도")

now = datetime.now()
day = st.sidebar.selectbox("요일", list(DAY_NAMES), index=now.isoweekday() - 1, format_func=DAY_NAMES.get)
hhmm = st.sidebar.slider("시각", 0, 23, now.hour) * 100
open_only = st.sidebar.checkbox("지금 영업 중인 약국만", value=True)
er_only = st.sidebar.checkbox("응급실 있는 병원만 목록에", value=False)
k_pharm = st.sidebar.slider("강조할 가까운 약국 수", 1, 10, 5)
k_bike = st.sidebar.slider("강조할 가까운 따릉이 수", 1, 10, 3)
show_congest = st.sidebar.checkbox("구별 혼잡도 바탕색", value=True)

# ── 약국·병원 원본 → 공통 표 ─────────────────────────────
pharm_raw = places("TbPharmacyOperateInfo")
hosp_raw = places("TbHospitalInfo")
pharm = tidy_places(pharm_raw, day, hhmm).dropna(subset=["위도", "경도"])
hosp = tidy_places(hosp_raw, day, hhmm)
hosp["종별"] = hosp_raw["DUTYDIVNAM"]
hosp["응급실"] = hosp_raw["DUTYERYN"].astype(str) == "1"
hosp = hosp.dropna(subset=["위도", "경도"])

gu_list = sorted(pharm["구"].dropna().unique())
gu = st.selectbox("어느 구인가요?", gu_list, index=gu_list.index("영등포구") if "영등포구" in gu_list else 0)

hosp_gu = hosp[hosp["구"] == gu]
if er_only:
    hosp_gu = hosp_gu[hosp_gu["응급실"]]
hosp_gu = hosp_gu.sort_values(["응급실", "이름"], ascending=[False, True]).reset_index(drop=True)
pharm_gu = pharm[pharm["구"] == gu]
if open_only:
    pharm_gu = pharm_gu[pharm_gu["지금영업"]]

# ── 병원 고르기: 목록 또는 지도 클릭(같은 값을 공유) ─────────────
NONE = "(병원을 고르세요)"
options = [NONE] + [f"{'🚑 ' if er else ''}{name}" for name, er in zip(hosp_gu["이름"], hosp_gu["응급실"])]
if st.session_state.get("hosp_pick") not in options:
    st.session_state["hosp_pick"] = NONE


def on_map_click():
    """지도에서 병원 점을 누르면 목록 값도 그 병원으로 바꾼다."""
    picked = st.session_state["map"].selection.objects
    for layer in ("hosp", "er"):
        if picked.get(layer):
            obj = picked[layer][0]
            label = f"{'🚑 ' if obj['응급실'] else ''}{obj['이름']}"
            if label in options:
                st.session_state["hosp_pick"] = label
            return


pick = st.selectbox("병원 선택 (지도에서 병원 점을 눌러도 됩니다)", options, key="hosp_pick")
sel = None
if pick != NONE:
    sel = hosp_gu.iloc[options.index(pick) - 1]

# ── 거리 계산 & 강조 대상 정하기 ─────────────────────────────
FADE = 45                                     # 고르지 않은 점의 투명도(0~255)
try:
    bikes_all = live_bikes()
    bike_note = None
except Exception as e:                        # 따릉이 API가 안 돼도 나머지는 보여 준다
    bikes_all = pd.DataFrame(columns=["이름", "위도", "경도", "자전거"])
    bike_note = f"따릉이 정보를 불러오지 못했습니다: {e}"

if sel is not None:
    center_lat, center_lon = sel["위도"], sel["경도"]
    # 약국은 구 경계를 넘어도 가까우면 보여 준다(서울 전체에서 거리순)
    ph_pool = pharm[pharm["지금영업"]] if open_only else pharm
    ph = ph_pool.assign(거리m=distance_m(ph_pool["위도"], ph_pool["경도"], center_lat, center_lon).round(0))
    near_ph = ph.nsmallest(k_pharm, "거리m").assign(순위=lambda d: range(1, len(d) + 1))
    bk = bikes_all.assign(거리m=distance_m(bikes_all["위도"], bikes_all["경도"], center_lat, center_lon).round(0))
    near_bk = bk.nsmallest(k_bike, "거리m").assign(순위=lambda d: range(1, len(d) + 1))
    # 배경 점: 선택 병원 주변 2km 안의 약국·따릉이 (옅게)
    bg_ph = ph[(ph["거리m"] <= 2000) & ~ph.index.isin(near_ph.index)]
    bg_bk = bk[(bk["거리m"] <= 2000) & ~bk.index.isin(near_bk.index)]
    zoom = 14.5
else:
    center_lat, center_lon = hosp_gu["위도"].mean() if len(hosp_gu) else 37.5665, hosp_gu["경도"].mean() if len(hosp_gu) else 126.978
    near_ph = near_bk = pd.DataFrame(columns=["이름", "위도", "경도", "거리m", "순위"])
    bg_ph = pharm_gu
    lat_min, lat_max = pharm_gu["위도"].min(), pharm_gu["위도"].max()
    lon_min, lon_max = pharm_gu["경도"].min(), pharm_gu["경도"].max()
    bg_bk = bikes_all[bikes_all["위도"].between(lat_min, lat_max) & bikes_all["경도"].between(lon_min, lon_max)]
    zoom = 12.5

dim = sel is not None                         # 병원을 고르면 나머지는 옅게
gen_h = hosp_gu[~hosp_gu["응급실"]]
er_h = hosp_gu[hosp_gu["응급실"]]
if sel is not None:                           # 선택 병원은 따로 그린다
    gen_h = gen_h[gen_h["이름"] != sel["이름"]]
    er_h = er_h[er_h["이름"] != sel["이름"]]


def rows(df: pd.DataFrame, kind: str, extra=None) -> list[dict]:
    """pydeck에 넘길 점 목록(툴팁 문구 포함)."""
    out = []
    for r in df.itertuples(index=False):
        d = r._asdict()
        tip = f"<b>{kind}</b> {d['이름']}"
        if "영업시간" in d and d.get("영업시간"):
            tip += f"<br/>영업 {d['영업시간']}"
        if "전화" in d and d.get("전화"):
            tip += f"<br/>☎ {d['전화']}"
        if "자전거" in d:
            tip += f"<br/>자전거 {d['자전거']}대"
        if "거리m" in d and pd.notna(d.get("거리m")):
            tip += f"<br/>선택 병원에서 {int(d['거리m'])}m"
        item = {"이름": d["이름"], "lon": float(d["경도"]), "lat": float(d["위도"]), "tip": tip,
                "응급실": bool(d.get("응급실", False))}
        if "순위" in d:
            item["순위"] = str(d["순위"])
        out.append(item)
    return out


layers = []

# ① 구별 혼잡도 바탕색
spots, by_gu = (pd.DataFrame(), pd.DataFrame(columns=["구", "장소수", "점수", "등급"]))
if show_congest:
    try:
        spots, by_gu = gu_congestion()
    except Exception as e:
        st.sidebar.caption(f"혼잡도를 불러오지 못했습니다: {e}")
    grade_of = dict(zip(by_gu["구"], by_gu["등급"]))
    score_of = dict(zip(by_gu["구"], by_gu["점수"]))
    shapes = gu_shapes()
    if shapes:
        for f in shapes["features"]:
            name = f["properties"]["name"]
            g = grade_of.get(name, "정보 없음")
            f["properties"].update(
                fill=GRADE_COLOR[g], line=[120, 120, 120, 200] if name != gu else [30, 30, 30, 255],
                width=60 if name != gu else 160,
                tip=f"<b>{name}</b><br/>혼잡도 {g}" + (f" (평균 {score_of[name]})" if name in score_of else ""))
        layers.append(pdk.Layer(
            "GeoJsonLayer", shapes, id="gu", pickable=True, stroked=True, filled=True,
            get_fill_color="properties.fill", get_line_color="properties.line", get_line_width="properties.width",
        ))
    else:                                     # 경계 파일을 못 받으면 구 중심(약국 평균 좌표)에 큰 원
        centers = pharm.groupby("구")[["위도", "경도"]].mean().reset_index()
        circ = [{"lon": r.경도, "lat": r.위도, "fill": GRADE_COLOR[grade_of.get(r.구, "정보 없음")],
                 "tip": f"<b>{r.구}</b><br/>혼잡도 {grade_of.get(r.구, '정보 없음')}"} for r in centers.itertuples()]
        layers.append(pdk.Layer("ScatterplotLayer", circ, id="gu", pickable=True,
                                get_position="[lon, lat]", get_fill_color="fill", get_radius=2200))

# ② 옅은 배경 점: 약국(초록)·따릉이(파랑)
ph_alpha, bk_alpha = (FADE, FADE) if dim else (170, 150)
layers.append(pdk.Layer("ScatterplotLayer", rows(bg_ph, "💊 약국"), id="pharm", pickable=True,
                        get_position="[lon, lat]", get_fill_color=[46, 160, 67, ph_alpha],
                        get_radius=25, radius_min_pixels=3))
layers.append(pdk.Layer("ScatterplotLayer", rows(bg_bk, "🚲 따릉이"), id="bike", pickable=True,
                        get_position="[lon, lat]", get_fill_color=[37, 99, 235, bk_alpha],
                        get_radius=20, radius_min_pixels=2))

# ③ 병원: 일반(보라, 작게) / 응급실(빨강, 크게 + 테두리) — 선택 후엔 옅게
layers.append(pdk.Layer("ScatterplotLayer", rows(gen_h, "🏥 병원"), id="hosp", pickable=True,
                        get_position="[lon, lat]", get_fill_color=[124, 58, 237, FADE if dim else 150],
                        get_radius=25, radius_min_pixels=3))
layers.append(pdk.Layer("ScatterplotLayer", rows(er_h, "🚑 응급실 병원"), id="er", pickable=True,
                        stroked=True, get_position="[lon, lat]",
                        get_fill_color=[220, 38, 38, 110 if dim else 230],
                        get_line_color=[255, 255, 255, 255], line_width_min_pixels=2,
                        get_radius=90, radius_min_pixels=8))

# ④ 선택 병원 → 가까운 약국·따릉이 연결선 + 강조 점 + 순위 숫자
if sel is not None:
    src = [float(center_lon), float(center_lat)]
    links = [{"from": src, "to": [r.경도, r.위도], "color": [20, 100, 40, 255]} for r in near_ph.itertuples()]
    links += [{"from": src, "to": [r.경도, r.위도], "color": [20, 55, 160, 255]} for r in near_bk.itertuples()]
    layers.append(pdk.Layer("LineLayer", links, id="links", get_source_position="from",
                            get_target_position="to", get_color="color", get_width=3))
    layers.append(pdk.Layer("ScatterplotLayer", rows(near_ph, "💊 가까운 약국"), id="near_pharm", pickable=True,
                            stroked=True, get_position="[lon, lat]", get_fill_color=[20, 100, 40, 255],
                            get_line_color=[255, 255, 255, 255], line_width_min_pixels=1,
                            get_radius=25, radius_min_pixels=8))
    layers.append(pdk.Layer("ScatterplotLayer", rows(near_bk, "🚲 가까운 따릉이"), id="near_bike", pickable=True,
                            stroked=True, get_position="[lon, lat]", get_fill_color=[20, 55, 160, 255],
                            get_line_color=[255, 255, 255, 255], line_width_min_pixels=1,
                            get_radius=22, radius_min_pixels=7))
    layers.append(pdk.Layer("TextLayer", rows(near_ph, "약국") + rows(near_bk, "따릉이"), id="rank",
                            get_position="[lon, lat]", get_text="순위", get_size=11,
                            get_color=[255, 255, 255, 255], font_weight=700))
    sel_color = [160, 0, 20, 255] if sel["응급실"] else [80, 20, 160, 255]
    layers.append(pdk.Layer("ScatterplotLayer", rows(sel.to_frame().T, "⭐ 선택 병원"), id="selected",
                            pickable=True, stroked=True, get_position="[lon, lat]", get_fill_color=sel_color,
                            get_line_color=[250, 204, 21, 255], line_width_min_pixels=3,
                            get_radius=40, radius_min_pixels=9))

deck = pdk.Deck(
    map_style=None,                           # Streamlit 테마(밝게/어둡게)에 맞춘 기본 지도
    initial_view_state=pdk.ViewState(latitude=float(center_lat), longitude=float(center_lon), zoom=zoom),
    layers=layers,
    tooltip={"html": "{tip}", "style": {"fontSize": "12px"}},
)

map_col, side_col = st.columns([3, 1])
with map_col:
    st.pydeck_chart(deck, height=620, key="map", on_select=on_map_click, selection_mode="single-object")
    st.caption("🔴 큰 빨간 점 = 응급실 있는 병원 · 🟣 보라 = 일반 병원 · 🟢 약국 · 🔵 따릉이 · "
               "숫자 = 선택 병원에서 가까운 순위 · 바탕색 = 구별 혼잡도")
    if bike_note:
        st.caption(bike_note)

with side_col:
    st.markdown("**구 바탕색 (혼잡도)**")
    for g, c in GRADE_COLOR.items():
        rgba = f"rgba({c[0]},{c[1]},{c[2]},{min(1, c[3] / 255 + 0.35):.2f})"
        st.markdown(f"<span style='display:inline-block;width:14px;height:14px;background:{rgba};"
                    f"border:1px solid #888;margin-right:6px'></span>{g}", unsafe_allow_html=True)
    if len(by_gu):
        mine = by_gu[by_gu["구"] == gu]
        st.metric(f"{gu} 혼잡도", mine["등급"].iloc[0] if len(mine) else "정보 없음",
                  f"주요 장소 {int(mine['장소수'].iloc[0])}곳 평균" if len(mine) else None, delta_color="off")
    st.metric(f"{gu} 병원", f"{len(hosp_gu)}곳", f"응급실 {int(hosp_gu['응급실'].sum())}곳", delta_color="off")
    st.metric(f"{gu} 약국", f"{len(pharm_gu)}곳", "지금 영업" if open_only else "전체", delta_color="off")

# ── 선택 병원 주변 표 ─────────────────────────────
if sel is not None:
    st.subheader(f"{'🚑 ' if sel['응급실'] else '🏥 '}{sel['이름']} 주변")
    st.caption(f"{sel['종별']} · {sel['주소']} · ☎ {sel['전화']}")
    c1, c2 = st.columns(2)
    with c1:
        st.markdown(f"**💊 가까운 약국 (거리순{', 지금 영업' if open_only else ''})**")
        st.dataframe(near_ph[["순위", "이름", "거리m", "영업시간", "전화", "주소"]], hide_index=True)
    with c2:
        st.markdown("**🚲 가까운 따릉이**")
        st.dataframe(near_bk[["순위", "이름", "거리m", "자전거"]], hide_index=True)

if show_congest and len(spots):
    with st.expander("📊 구별 혼잡도 자세히"):
        st.dataframe(by_gu.sort_values("점수", ascending=False), hide_index=True)
        st.dataframe(spots[spots["구"] == gu][["장소", "혼잡도", "인구", "기준"]], hide_index=True)

st.caption("⚠️ 거리는 직선 근사값입니다. 운영시간은 등록 기준이라 임시휴업은 반영되지 않습니다. "
           "구 혼잡도는 서울시 주요 장소(약 110곳)만 묶은 값이라 구 전체를 대표하지 않으며, 노원·중랑구는 장소가 없어 '정보 없음'입니다. "
           "**위급하면 119가 먼저입니다.**")
