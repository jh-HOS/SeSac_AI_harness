#!/usr/bin/env python3
"""Fetch one Seoul air-quality snapshot and append it to the timeseries CSV."""

import csv
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


def read_seoul_key() -> str:
    env_path = Path(".env")
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise RuntimeError(f"Cannot read {env_path}: {exc}") from exc

    for line in lines:
        if line.startswith("SEOUL_KEY="):
            key = line.split("=", 1)[1].strip()
            if key:
                return key
            break
    raise RuntimeError(f"SEOUL_KEY is missing or empty in {env_path}")


def main() -> int:
    api_host = os.environ.get(
        "API_HOST", "http://openapi.seoul.go.kr:8088"
    ).rstrip("/")
    key = read_seoul_key()
    raw_dir = Path("data/raw/seoul/air")
    csv_path = Path("data/interim/air_timeseries.csv")
    raw_dir.mkdir(parents=True, exist_ok=True)
    csv_path.parent.mkdir(parents=True, exist_ok=True)

    raw_path = raw_dir / f"air_{datetime.now():%Y%m%d_%H%M}.json"
    url = f"{api_host}/{key}/json/RealtimeCityAir/1/25/"
    try:
        with urlopen(url, timeout=30) as response:
            raw_bytes = response.read()
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        print(f"Failed to fetch Seoul air-quality data: {exc}", file=sys.stderr)
        return 1

    raw_path.write_bytes(raw_bytes)
    try:
        payload = json.loads(raw_bytes)
    except (json.JSONDecodeError, UnicodeDecodeError):
        payload = None

    result = payload.get("RealtimeCityAir", {}).get("RESULT", {}) if isinstance(payload, dict) else {}
    if result.get("CODE") != "INFO-000":
        preview = raw_bytes[:200].decode("utf-8", errors="replace")
        print(f"Failed: {preview}", file=sys.stderr)
        return 1

    rows = payload["RealtimeCityAir"].get("row", [])
    if not rows:
        print("Failed: API response contains no air-quality rows.", file=sys.stderr)
        return 1

    stamp = rows[0]["MSRMT_DT"]
    if not csv_path.exists():
        with csv_path.open("w", encoding="utf-8", newline="") as output:
            csv.writer(output, lineterminator="\n").writerow(
                ["측정시각", "권역", "구", "PM10", "PM25", "통합지수", "등급"]
            )

    with csv_path.open("r", encoding="utf-8", newline="") as source:
        already_recorded = any(row and row[0] == stamp for row in csv.reader(source))
    if already_recorded:
        print(f"⏭  {stamp} 측정분은 이미 기록돼 있습니다(대기질은 1시간마다 갱신).")
        return 0

    with csv_path.open("a", encoding="utf-8", newline="") as output:
        writer = csv.writer(output, quoting=csv.QUOTE_ALL, lineterminator="\n")
        for row in rows:
            writer.writerow(
                [
                    row["MSRMT_DT"],
                    row["SAREA_NM"],
                    row["MSRSTN_NM"],
                    row["PM"],
                    row["FPM"],
                    row["CAI_IDX"],
                    row["CAI_GRD"],
                ]
            )

    with csv_path.open("r", encoding="utf-8", newline="") as source:
        line_count = sum(1 for _ in csv.reader(source)) - 1
    print(f"✅ {stamp} 측정분 {len(rows)}개 구 추가 → {csv_path} (지금까지 {line_count}줄)")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1) from exc
