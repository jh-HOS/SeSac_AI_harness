"""구별 의료서비스 벽돌깨기 — 실행: uv run streamlit run app/gu_brick_breaker.py

입력: data/processed/gu_service_counts.csv (scripts/build_gu_service_counts.py 산출물)
규칙
- 구마다 5개 카테고리(전체병원수, 야간응급실, 일요일진료, 소아청소년과, MRI대수) 벽돌 1개씩
- 벽돌의 타격 수 = 그 카테고리에서 구의 전국 순위 (1등=1타, 25등=25타)
- 이동 속도와 1타 시간은 고정 → 타격 수가 많은 벽돌(= 순위가 낮은 항목)이 오래 걸림
- 가장 오래 버티는 벽돌 = 그 구의 취약점
"""
import json
from pathlib import Path

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "data" / "processed" / "gu_service_counts.csv"
TEMPLATE = ROOT / "app" / "gu_brick_breaker.html"

CATS = [
    {"key": "전체병원수", "label": "전체병원수", "short": "전체", "color": "#4e79a7"},
    {"key": "야간응급실", "label": "야간응급실", "short": "야간", "color": "#e15759"},
    {"key": "일요일진료", "label": "일요일진료", "short": "일요", "color": "#f28e2b"},
    {"key": "소아청소년과", "label": "소아청소년과", "short": "소아", "color": "#59a14f"},
    {"key": "MRI대수", "label": "MRI대수", "short": "MRI", "color": "#b07aa1"},
]
HIT_SEC = 0.2   # 1타 시간 (고정)
SPEED = 120     # 벽돌 이동 속도 px/s (고정)


@st.cache_data
def load_ranks() -> pd.DataFrame:
    df = pd.read_csv(CSV_PATH, encoding="utf-8-sig")
    for c in CATS:
        df[f"순위_{c['key']}"] = df[c["key"]].rank(method="min", ascending=False).astype(int)
    return df


def build_payload(df: pd.DataFrame) -> dict:
    gus = []
    for _, row in df.iterrows():
        gus.append({
            "gu": row["구"],
            "total": int(row["전체병원수"]),
            "counts": {c["key"]: int(row[c["key"]]) for c in CATS},
            "ranks": {c["key"]: int(row[f"순위_{c['key']}"]) for c in CATS},
        })
    return {"cats": CATS, "gus": gus, "hit_sec": HIT_SEC, "speed": SPEED}


def render_game(payload: dict) -> None:
    data_js = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", data_js)
    height = 34 + 26 * len(payload["gus"]) + 8 + 110  # 상단 버튼·종류 필터·안내 문구 영역
    components.html(html, height=height, scrolling=False)


def weakness_table(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for _, row in df.iterrows():
        ranks = {c["label"]: int(row[f"순위_{c['key']}"]) for c in CATS}
        # 취약 벽돌 = 순위 숫자가 가장 큰(가장 많이 맞아야 하는) 항목, 동점이면 앞 카테고리
        worst = max(CATS, key=lambda c: int(row[f"순위_{c['key']}"]))
        rows.append({"구": row["구"], **ranks, "취약 벽돌": worst["label"]})
    return pd.DataFrame(rows)


st.set_page_config(page_title="구별 의료서비스 벽돌깨기", page_icon="🧱", layout="wide")
st.title("🧱 구별 의료서비스 벽돌깨기")
st.caption(
    "출처: 건강보험심사평가원 「전국 병의원 및 약국 현황」 집계 · "
    "벽돌 타격 수 = 전국 순위(1~25등). 숫자가 클수록 그 구의 취약점입니다."
)

ranked = load_ranks()
render_game(build_payload(ranked))

with st.expander("구별 순위표 (취약 벽돌 확인)"):
    st.dataframe(weakness_table(ranked), hide_index=True, use_container_width=True)
