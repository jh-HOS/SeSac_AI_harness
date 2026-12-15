"""지금 우리 동네 건강 알리미 — 실행: uv run streamlit run app/health_now.py"""
import json
import os
import math                                   # [추가] 기상청 격자 좌표 변환에 사용
import urllib.parse                           # [추가] 공공데이터포털 요청 주소 만들기
import urllib.request
import xml.etree.ElementTree as ET            # [추가] 공공데이터포털 XML 응답 읽기
from datetime import datetime, timedelta      # [추가] timedelta: 기상청 발표시각 계산
from pathlib import Path

import pandas as pd
import streamlit as st

from hc.seoul import check_result, load_rows, tidy_places, to_hhmm, DAY_NAMES   # [추가] to_hhmm: 운영시간 빈칸 세기

API_HOST = os.environ.get("API_HOST", "http://openapi.seoul.go.kr:8088")

    
def seoul_key() -> str:
    for line in Path(".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("SEOUL_KEY="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError(".env에 SEOUL_KEY가 없습니다")


def get_json(path: str) -> dict:
    """서울 API를 불러 JSON으로 돌려준다. path 예: 'RealtimeCityAir/1/25/'"""
    url = f"{API_HOST}/{seoul_key()}/json/{path}"
    with urllib.request.urlopen(url, timeout=20) as r:
        text = r.read().decode("utf-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError:              # 오류는 JSON이 아니라 XML로 올 때가 있다
        return {"RESULT": text[:200]}


@st.cache_data(ttl=600)                      # 10분 동안은 다시 부르지 않음(호출 아끼기)
def live_air() -> pd.DataFrame:
    body = get_json("RealtimeCityAir/1/25/")
    check_result(body, "RealtimeCityAir")
    return pd.DataFrame(body["RealtimeCityAir"]["row"])


@st.cache_data
def places(service: str) -> pd.DataFrame:
    return load_rows(service)


# ══════════════════════════════════════════════════════════════════
# [추가] service.md 확장 API 공통 도우미 (공공데이터포털 data.go.kr)
#   - .env에 DATA_GO_KEY=<인증키> 를 넣으면 확장 기능이 켜진다.
#   - 키가 없거나 호출이 실패해도 앱은 멈추지 않고 기본 기능만 보여 준다.
# ══════════════════════════════════════════════════════════════════
def env_key(name: str) -> str | None:
    """[추가] .env에서 원하는 키를 읽는다. 없으면 None (seoul_key와 달리 멈추지 않음)."""
    env = Path(".env")
    if not env.exists():
        return None
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip() or None
    return None


def data_go(url: str, params: dict) -> list[dict]:
    """[추가] 공공데이터포털 API를 불러 <item> 목록을 dict 리스트로 돌려준다(XML 기준)."""
    key = env_key("DATA_GO_KEY")
    if not key:
        raise RuntimeError(".env에 DATA_GO_KEY가 없습니다")
    # 인코딩된 키(%가 들어 있음)는 그대로, 디코딩된 키는 인코딩해서 보낸다
    query = f"serviceKey={urllib.parse.quote(key, safe='%')}&" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(f"{url}?{query}", timeout=20) as r:
        root = ET.fromstring(r.read())
    code = root.findtext(".//resultCode")
    if code not in (None, "00", "0000"):
        raise RuntimeError(f"응답 오류 {code}: {root.findtext('.//resultMsg')}")
    return [{child.tag: child.text for child in item} for item in root.iter("item")]


# [추가] 서비스 1 확장 — 공휴일 정보 API (한국천문연구원 특일 정보)
@st.cache_data(ttl=86400)                     # 하루 한 번이면 충분
def holidays_of_month(year: int, month: int) -> set[str]:
    items = data_go(
        "http://apis.data.go.kr/B090041/openapi/service/SpcdeInfoService/getRestDeInfo",
        {"solYear": year, "solMonth": f"{month:02d}", "numOfRows": 50},
    )
    return {str(i.get("locdate")) for i in items if i.get("isHoliday") == "Y"}


# [추가] 서비스 2 확장 — 기상청 단기예보: 위경도 → 기상청 격자(nx, ny) 변환 (기상청 공식 LCC 공식)
def to_kma_grid(lat: float, lon: float) -> tuple[int, int]:
    re_, grid, slat1, slat2, olon, olat, xo, yo = 6371.00877, 5.0, 30.0, 60.0, 126.0, 38.0, 43, 136
    d = math.pi / 180.0
    re_ /= grid
    sn = math.log(math.cos(slat1 * d) / math.cos(slat2 * d)) / math.log(
        math.tan(math.pi * 0.25 + slat2 * d * 0.5) / math.tan(math.pi * 0.25 + slat1 * d * 0.5))
    sf = math.tan(math.pi * 0.25 + slat1 * d * 0.5) ** sn * math.cos(slat1 * d) / sn
    ro = re_ * sf / math.tan(math.pi * 0.25 + olat * d * 0.5) ** sn
    ra = re_ * sf / math.tan(math.pi * 0.25 + lat * d * 0.5) ** sn
    theta = lon * d - olon * d
    theta = (theta + math.pi) % (2 * math.pi) - math.pi
    theta *= sn
    return int(ra * math.sin(theta) + xo + 0.5), int(ro - ra * math.cos(theta) + yo + 0.5)


def kma_base(t: datetime) -> tuple[str, str]:
    """[추가] 단기예보 발표시각(02·05·08·11·14·17·20·23시, 발표 약 10분 뒤 제공) 중 가장 최근 것."""
    t = t - timedelta(minutes=15)
    hours = [h for h in (2, 5, 8, 11, 14, 17, 20, 23) if h <= t.hour]
    if not hours:                             # 새벽 2시 이전이면 전날 23시 발표분
        t -= timedelta(days=1)
        hours = [23]
    return f"{t:%Y%m%d}", f"{hours[-1]:02d}00"


@st.cache_data(ttl=1800)
def kma_forecast(nx: int, ny: int, base_date: str, base_time: str) -> pd.DataFrame:
    """[추가] 앞으로 시간별 기온(TMP)·강수확률(POP) 표."""
    url = "http://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getVilageFcst"
    items = data_go(url, {"pageNo": 1, "numOfRows": 300, "dataType": "XML",
                          "base_date": base_date, "base_time": base_time, "nx": nx, "ny": ny})
    df = pd.DataFrame(items)
    df = df[df["category"].isin(["TMP", "POP"])]
    wide = df.pivot_table(index=["fcstDate", "fcstTime"], columns="category", values="fcstValue", aggfunc="first")
    wide = wide.reset_index().head(12)
    wide["시각"] = wide["fcstDate"].str[4:6] + "/" + wide["fcstDate"].str[6:] + " " + wide["fcstTime"].str[:2] + "시"
    return wide.rename(columns={"TMP": "기온(℃)", "POP": "강수확률(%)"})[["시각", "기온(℃)", "강수확률(%)"]]


# [추가] 서비스 3 확장 — 국립중앙의료원 응급실 실시간 가용병상
@st.cache_data(ttl=300)                       # 실시간 정보라 5분만 보관
def er_beds(gu: str) -> pd.DataFrame:
    items = data_go(
        "http://apis.data.go.kr/B552657/ErmctInfoInqireService/getEmrrmRlTmUsefulSckbdInfoInqire",
        {"STAGE1": "서울특별시", "STAGE2": gu, "pageNo": 1, "numOfRows": 100},
    )
    df = pd.DataFrame(items)
    if df.empty:
        return df
    keep = {"dutyName": "병원", "hvec": "응급실 가용병상", "dutyTel3": "응급실 전화", "hvidate": "갱신시각"}
    return df[[c for c in keep if c in df.columns]].rename(columns=keep)


# [추가] 서비스 2 — 초미세먼지(PM2.5) 등급 (환경부 기준, ㎍/㎥)
def pm25_grade(value) -> tuple[str, str]:
    """PM2.5 값 → (등급, 신호등). 값이 없으면 점검중."""
    v = pd.to_numeric(value, errors="coerce")
    if pd.isna(v):
        return "점검중", "⚪"
    if v <= 15:
        return "좋음", "🟢"
    if v <= 35:
        return "보통", "🟡"
    if v <= 75:
        return "나쁨", "🟠"
    return "매우나쁨", "🔴"


def distance_m(lat1, lon1, lat2, lon2):
    """[추가] 서울 근처에서 쓰는 간단 거리(m) — 확장 A 따릉이와 같은 근사식."""
    return (((lat1 - lat2) * 111000) ** 2 + ((lon1 - lon2) * 88000) ** 2) ** 0.5


st.set_page_config(page_title="우리 동네 건강 알리미", page_icon="🏥")
st.title("🏥 지금 우리 동네 건강 알리미")

now = datetime.now()
day = st.sidebar.selectbox("요일", list(DAY_NAMES), index=now.isoweekday() - 1, format_func=DAY_NAMES.get)
hhmm = st.sidebar.slider("시각", 0, 23, now.hour) * 100

# ── [추가] 서비스 1: 공휴일이면 공휴일 운영시간(DUTYTIME8)으로 계산 ─────────
#   공휴일 API(DATA_GO_KEY 필요)로 먼저 판단하고, 사이드바에서 직접 바꿀 수도 있다.
holiday_note = "공휴일 API 키 없음 → 직접 선택"
api_holiday = False
try:
    api_holiday = f"{now:%Y%m%d}" in holidays_of_month(now.year, now.month)
    holiday_note = "공휴일 API로 확인"
except Exception as e:                        # 키가 없거나 호출 실패 → 수동 선택으로 대체
    holiday_note = f"공휴일 API 사용 불가({type(e).__name__}) → 직접 선택"
is_holiday = st.sidebar.checkbox("오늘은 공휴일", value=api_holiday, help=holiday_note)
st.sidebar.caption(holiday_note)
if is_holiday:
    day = 8                                   # 8 = 공휴일 운영시간 칸(DUTYTIME8S/C)

pharm_raw = places("TbPharmacyOperateInfo")
gu_list = sorted(pharm_raw["DUTYADDR"].str.split().str[1].dropna().unique())
gu = st.selectbox("어느 구인가요?", gu_list, index=gu_list.index("영등포구") if "영등포구" in gu_list else 0)
st.caption(f"기준: {now:%Y-%m-%d %H:%M}{' (공휴일)' if is_holiday else ''} · 출처: 서울 열린데이터광장(실시간 대기환경 · 약국 운영시간 · 병의원 정보)")

# [추가] service.md "화면에서 바로 보여 줄 숫자 1개" 세 가지를 맨 위에 모아 보여 줄 자리.
#        숫자는 아래 ①②③을 계산한 뒤 채운다(Streamlit은 자리를 먼저 잡아 둘 수 있음).
headline = st.container(border=True)

# ① 실시간 대기질 (지금 API를 부른다)
air = live_air()
mine = air[air["MSRSTN_NM"] == gu]
st.subheader("① 지금 공기")
# [추가] 서비스 2(외출 신호등)·서비스 1이 함께 쓰도록 약국 계산을 ① 앞으로 옮김(원래 ②에 있던 두 줄)
pharm = tidy_places(pharm_raw, day, hhmm)
open_now = pharm[(pharm["구"] == gu) & pharm["지금영업"]].dropna(subset=["위도", "경도"])
pm25_label, pm25_light = "점검중", "⚪"       # [추가] 맨 위 요약에 쓸 기본값
if mine.empty:
    st.warning(f"{gu} 측정값이 지금 응답에 없습니다(점검 중일 수 있음).")
else:
    row = mine.iloc[0]
    c1, c2, c3 = st.columns(3)
    c1.metric("미세먼지 PM10", f"{row['PM']} ㎍/㎥" if pd.notna(row["PM"]) else "점검중")
    c2.metric("초미세먼지 PM2.5", f"{row['FPM']} ㎍/㎥" if pd.notna(row["FPM"]) else "점검중")
    c3.metric("통합대기등급", row["CAI_GRD"])
    if pd.notna(row["FPM"]) and row["FPM"] > 35:
        st.error("초미세먼지 '나쁨' — 외출 때 보건용 마스크(KF80 이상)를 권합니다. 아래 지금 문 연 약국에서 살 수 있어요.")

    # ── [추가] 서비스 2: 외출 신호등 (PM2.5 등급 → 신호등 + 행동 안내) ─────────
    pm25_label, pm25_light = pm25_grade(row["FPM"])
    advice = {
        "좋음": "외출하기 좋아요.",
        "보통": "민감한 아이는 오래 뛰어노는 것만 줄여 주세요.",
        "나쁨": "마스크를 챙기고 바깥 활동을 줄이세요. 천식·비염 약을 미리 확인하세요.",
        "매우나쁨": "외출을 미루세요. 꼭 나가야 하면 KF94 마스크를 쓰세요.",
        "점검중": "측정기 점검 중이라 지금 판단할 수 없어요.",
    }[pm25_label]
    st.markdown(f"### {pm25_light} 외출 신호등: **{pm25_label}**\n{advice}")
    # [추가] 나빠지면 근처 영업 약국 안내 (service.md: TbPharmacyOperateInfo 연동)
    if pm25_label in ("나쁨", "매우나쁨"):
        st.info(f"마스크·상비약이 필요하면 {gu}에 지금 문 연 약국 **{len(open_now)}곳**이 있어요. 아래 ②에서 확인하세요.")

# [추가] 서비스 2 확장: 기상청 단기예보 (DATA_GO_KEY 필요) — 구 약국들의 평균 좌표를 구 중심으로 사용
with st.expander("🌤️ 앞으로 12시간 날씨 (기상청 단기예보)"):
    gu_pts = pharm[pharm["구"] == gu].dropna(subset=["위도", "경도"])
    try:
        nx, ny = to_kma_grid(gu_pts["위도"].mean(), gu_pts["경도"].mean())
        base_date, base_time = kma_base(now)
        fc_kma = kma_forecast(nx, ny, base_date, base_time)
        st.dataframe(fc_kma, hide_index=True)
        st.caption(f"격자 ({nx}, {ny}) · 발표 {base_date} {base_time}")
    except Exception as e:
        st.caption(f"예보를 불러오지 못했습니다: {e}")
# [추가] 서비스 2 한계 (service.md)
st.caption("⚠️ 측정값은 1시간 단위라 지금보다 늦을 수 있고, 구마다 측정소가 하나뿐이라 동네별 차이는 모릅니다. "
           "예보가 아닌 현재값입니다.")

    # ② 지금 문 연 약국 (오늘 받아 둔 원본으로 계산)
st.subheader("② 지금 문 연 약국")
# (pharm, open_now 계산은 ① 위로 옮김 — [추가] 참고)
st.write(f"{gu} 약국 {int((pharm['구'] == gu).sum())}곳 중 **지금 영업 {len(open_now)}곳**")
if len(open_now):
    st.map(open_now.rename(columns={"위도": "lat", "경도": "lon"}), size=30)
    st.dataframe(open_now[["이름", "주소", "전화", "영업시간"]], hide_index=True)
# ── [추가] 서비스 1 한계를 숫자로 보여 주기 (service.md "틀릴 수 있는 경우") ─────
no_gu = int(pharm["구"].isna().sum())                                    # 주소에서 구를 못 찾은 약국
mine_ph = pharm_raw[pharm["구"] == gu]
no_hours = int(sum(to_hhmm(s) is None or to_hhmm(c) is None             # 오늘(또는 공휴일) 운영시간이 빈 약국
                   for s, c in zip(mine_ph[f"DUTYTIME{day}S"], mine_ph[f"DUTYTIME{day}C"])))
st.caption(f"⚠️ 등록된 운영시간 기준이라 임시휴업·단축영업은 반영되지 않습니다. "
           f"{gu}에서 {'공휴일' if day == 8 else '오늘'} 운영시간이 비어 있는 약국 {no_hours}곳, "
           f"서울 전체에서 주소로 구를 못 찾아 빠진 약국 {no_gu}곳.")

    # ③ 응급실 운영 병원
st.subheader("③ 응급실 운영 병원")
hosp_raw = places("TbHospitalInfo")
# [추가] 서비스 3 한계 보완: 옆 구 응급실이 더 가까울 수 있어 서울 전체 보기 선택지 제공
show_all_er = st.checkbox("옆 구 포함 서울 전체 응급실 보기", value=False)
er_all = hosp_raw[hosp_raw["DUTYERYN"].astype(str) == "1"]
er = er_all[er_all["DUTYADDR"].str.split().str[1] == gu]
er_shown = er_all if show_all_er else er      # [추가] 표·지도에 보여 줄 범위
st.dataframe(er_shown[["DUTYNAME", "DUTYDIVNAM", "DUTYADDR", "DUTYTEL1"]]
             .rename(columns={"DUTYNAME": "병원", "DUTYDIVNAM": "종별", "DUTYADDR": "주소", "DUTYTEL1": "전화"}),
             hide_index=True)

# ── [추가] 서비스 3: 밤 응급실 지도 ─────────────────────────────
er_map = pd.DataFrame({
    "병원": er_shown["DUTYNAME"],
    "lat": pd.to_numeric(er_shown["WGS84LAT"], errors="coerce"),
    "lon": pd.to_numeric(er_shown["WGS84LON"], errors="coerce"),
}).dropna(subset=["lat", "lon"])
if len(er_map):
    st.map(er_map, size=60, color="#e5484d")  # 빨간 점 = 응급실

    # [추가] 퇴원 후 약 받을 곳: 고른 응급실에서 가까운 '지금 영업' 약국 (서울 전체 약국 중)
    target_er = st.selectbox("어느 응급실 근처 약국?", er_map["병원"])
    e = er_map[er_map["병원"] == target_er].iloc[0]
    open_all = pharm[pharm["지금영업"]].dropna(subset=["위도", "경도"]).copy()
    open_all["거리m"] = distance_m(open_all["위도"], open_all["경도"], e["lat"], e["lon"]).round(0)
    st.dataframe(open_all.nsmallest(5, "거리m")[["이름", "주소", "전화", "영업시간", "거리m"]], hide_index=True)

# [추가] 서비스 3 확장: 국립중앙의료원 응급실 실시간 가용병상 (DATA_GO_KEY 필요)
with st.expander("🛏️ 지금 응급실 빈 병상 (국립중앙의료원 실시간)"):
    try:
        beds = er_beds(gu)
        if len(beds):
            st.dataframe(beds, hide_index=True)
        else:
            st.caption("이 구의 실시간 정보가 없습니다.")
    except Exception as e:
        st.caption(f"실시간 병상을 불러오지 못했습니다: {e}")

st.caption("⚠️ 등록된 운영시간 기준입니다. 방문 전 전화로 확인하세요. 응급 상황은 119.")
# [추가] 서비스 3 한계 (service.md)
st.caption("⚠️ '응급실 운영' 여부만 알 수 있고 지금 병상이 비었는지는 모릅니다(실시간 병상은 위 확장 참고). "
           "구 경계로 세기 때문에 옆 구의 더 가까운 응급실은 '서울 전체 보기'로 확인하세요. **위급하면 119가 먼저입니다.**")

# ── [추가] 맨 위 요약: service.md의 '숫자 1개' 세 가지를 채운다 ─────────────
with headline:
    h1, h2, h3 = st.columns(3)
    h1.metric("💊 지금 연 약국", f"{len(open_now)}곳", help="서비스 1 · 우리 구에서 지금 영업 중인 약국 수")
    h2.metric("😷 초미세먼지 등급", f"{pm25_light} {pm25_label}", help="서비스 2 · 우리 구 지금 PM2.5 등급")
    h3.metric("🚑 응급실 운영 병원", f"{len(er)}곳", help="서비스 3 · 우리 구 응급실 운영 병원 수")

# ── 확장 A: 따릉이 ─────────────────────────────
@st.cache_data(ttl=300)
def live_bikes() -> pd.DataFrame:
    rows = []
    for start in range(1, 5001, 1000):                 # 1000건씩, 빈 쪽이 나오면 멈춤
        body = get_json(f"bikeList/{start}/{start + 999}/")
        if "rentBikeStatus" not in body:
            break
        rows += body["rentBikeStatus"]["row"]
    df = pd.DataFrame(rows)
    df["lat"] = pd.to_numeric(df["stationLatitude"])
    df["lon"] = pd.to_numeric(df["stationLongitude"])
    df["자전거"] = pd.to_numeric(df["parkingBikeTotCnt"])
    return df

st.subheader("④ 약국 근처 따릉이")
if len(open_now):
    target = st.selectbox("어느 약국 근처?", open_now["이름"])
    p = open_now[open_now["이름"] == target].iloc[0]
    bikes = live_bikes()
    bikes["거리m"] = (((bikes["lat"] - p["위도"]) * 111000) ** 2 + ((bikes["lon"] - p["경도"]) * 88000) ** 2) ** 0.5
    near = bikes.nsmallest(5, "거리m")[["stationName", "자전거", "거리m"]].round({"거리m": 0})
    st.dataframe(near, hide_index=True)
    
    # ── 확장 B: 혼잡도 ─────────────────────────────
import urllib.parse
st.subheader("⑤ 가볼 곳 혼잡도")
place = st.text_input("장소 이름(서울 주요 장소 120곳 중)", "여의도")
city = get_json(f"citydata/1/5/{urllib.parse.quote(place)}")
if "CITYDATA" in city:
    live = city["CITYDATA"]["LIVE_PPLTN_STTS"][0]
    st.metric(f"{live['AREA_NM']} 지금", live["AREA_CONGEST_LVL"], f"{live['AREA_PPLTN_MIN']}~{live['AREA_PPLTN_MAX']}명", delta_color="off")
    fc = pd.DataFrame(live["FCST_PPLTN"])
    fc["예상인구"] = pd.to_numeric(fc["FCST_PPLTN_MAX"])
    st.line_chart(fc, x="FCST_TIME", y="예상인구")
else:
    st.warning(f"장소를 찾지 못했습니다: {city.get('RESULT')}")