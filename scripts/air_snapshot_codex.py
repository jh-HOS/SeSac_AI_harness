"""서울 25개 구의 대기질을 한 번 수집한다. 실행 방법은 python scripts/air_snapshot_codex.py"""

import csv
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ("MSRMT_DT", "SAREA_NM", "MSRSTN_NM", "PM", "FPM", "CAI_IDX", "CAI_GRD")


def fetch_rows():
    lines = (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines()
    key = next((s.removeprefix("SEOUL_KEY=").strip() for s in lines if s.startswith("SEOUL_KEY=")), "")
    if not key:
        raise ValueError(".env에 SEOUL_KEY가 없습니다.")

    host = (os.getenv("API_HOST") or "http://openapi.seoul.go.kr:8088").rstrip("/")
    raw = ROOT / "data/raw/seoul/air" / f"air_{datetime.now():%Y%m%d_%H%M}.json"
    raw.parent.mkdir(parents=True, exist_ok=True)
    with urlopen(f"{host}/{key}/json/RealtimeCityAir/1/25/", timeout=30) as response:
        body = response.read()
    raw.write_bytes(body)

    data = json.loads(body)
    air = data.get("RealtimeCityAir", {})
    result = air.get("RESULT") or data.get("RESULT", {})
    if result.get("CODE") != "INFO-000":
        raise ValueError(result.get("MESSAGE") or f"API 응답을 확인하세요. {raw}")
    rows = air.get("row")
    if not rows or not rows[0].get("MSRMT_DT"):
        raise ValueError("측정 데이터 또는 측정시각이 없습니다.")
    return rows


def main():
    rows = fetch_rows()
    stamp = str(rows[0]["MSRMT_DT"])
    path = ROOT / "data/interim/air_timeseries.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8", newline="") as file:
        file.seek(0)
        reader = csv.reader(file)
        if next(reader, None) is None:
            file.write("측정시각,권역,구,PM10,PM25,통합지수,등급\n")
        count = 0
        for record in reader:
            if record and record[0] == stamp:
                print(f"⏭  {stamp} 측정분은 이미 기록돼 있습니다(대기질은 1시간마다 갱신).")
                return
            count += 1

        writer = csv.writer(file, quoting=csv.QUOTE_NONNUMERIC, lineterminator="\n")
        writer.writerows([row.get(field) for field in FIELDS] for row in rows)
    print(f"✅ {stamp} 측정분 {len(rows)}개 구 추가 → {path.relative_to(ROOT)} (지금까지 {count + len(rows)}줄)")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, AttributeError, TypeError, KeyError) as exc:
        sys.exit(f"❌ 실패: {exc}")
