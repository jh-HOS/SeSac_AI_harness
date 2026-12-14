"""서울 열린데이터광장 API 원본(JSON)을 표로 바꾸고, 구별 요약과 Tableau용 CSV를 만든다.

사용 예)
  uv run python -m hc.seoul --day 7 --time 2100
  uv run python -m hc.seoul --help
"""
import argparse
import json
import sys
from pathlib import Path

import pandas as pd

RAW = Path("data/raw/seoul")
DAY_NAMES = {1: "월요일", 2: "화요일", 3: "수요일", 4: "목요일", 5: "금요일", 6: "토요일", 7: "일요일", 8: "공휴일"}


def check_result(body: dict, service: str) -> None:
    """응답의 결과 코드가 정상(INFO-000)이 아니면 멈춘다."""
    code = body.get(service, {}).get("RESULT", {}).get("CODE") or body.get("RESULT", {}).get("CODE")
    if code != "INFO-000":
        raise ValueError(f"{service} 응답 오류: {code}")


def load_rows(service: str, day: str | None = None) -> pd.DataFrame:
    """data/raw/seoul/<서비스>/<날짜>/page_*.json 을 모두 읽어 한 표로 합친다. 날짜를 안 주면 가장 최근 날짜."""
    base = RAW / service
    folders = sorted(p for p in base.iterdir() if p.is_dir()) if base.exists() else []
    if not folders:
        raise FileNotFoundError(f"{base} 에 받은 데이터가 없습니다. 먼저 bash scripts/fetch_all.sh {service}")
    folder = base / day if day else folders[-1]
    rows = []
    for page in sorted(folder.glob("page_*.json")):
        body = json.loads(page.read_text(encoding="utf-8"))
        check_result(body, service)
        rows.extend(body[service]["row"])
    return pd.DataFrame(rows)


def gu_of(address) -> str | None:
    """'서울특별시 영등포구 ○○로 1' → '영등포구'"""
    if not isinstance(address, str):
        return None
    parts = address.split()
    return parts[1] if len(parts) > 1 and parts[1].endswith("구") else None