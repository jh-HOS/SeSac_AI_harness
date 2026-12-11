"""check_dictionary.py — 데이터 사전대로 CSV를 검사한다 (Day10 6교시, 다시 쓰는 도구)

실행: uv run python days/day10/tools/check_dictionary.py 데이터.csv 사전.csv
사전 칸: column · min · max · format(정규식) · allowed('A|B' 또는 'ref:코드표.csv:열')
출력: 열마다 ✅/⚠️ + 위반 건수·예시, 마지막 줄 '통과 x/y 열'
"""
import csv
import re
import sys
from collections import Counter


def load_allowed(spec):
    """allowed 칸을 허용값 집합으로 바꾼다. 비어 있으면 None(검사 안 함)."""
    if not spec:
        return None
    if spec.startswith("ref:"):                      # ref:파일:열 → 코드표 파일의 그 열 값 전체
        _, path, col = spec.split(":")
        with open(path, encoding="utf-8") as f:
            return {r[col] for r in csv.DictReader(f)}
    return set(spec.split("|"))


def check_value(v, rule, allowed):
    """값 하나가 규칙을 지키면 True."""
    if rule["format"] and not re.fullmatch(rule["format"], v):
        return False
    if allowed is not None and v not in allowed:
        return False
    if rule["min"] and (not re.fullmatch(r"-?[0-9.]+", v) or not float(rule["min"]) <= float(v) <= float(rule["max"])):
        return False
    return True


def main(data_path, dict_path):
    with open(dict_path, encoding="utf-8") as f:
        rules = list(csv.DictReader(f))
    with open(data_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    print(f"검사: {data_path} · {len(rows):,}행 · 사전 {len(rules)}열")
    passed = 0
    for rule in rules:
        col = rule["column"]
        if rows and col not in rows[0]:
            print(f"⚠️ {col:<13} 열 없음")
            continue
        allowed = load_allowed(rule["allowed"])
        bad = Counter(r[col] for r in rows if not check_value(r[col], rule, allowed))
        if not bad:
            print(f"✅ {col:<13} 0건")
            passed += 1
        else:
            ex = ", ".join(f"'{v}'×{n}" for v, n in bad.most_common(3))
            print(f"⚠️ {col:<13} {sum(bad.values())}건 (예: {ex})")
    print(f"통과 {passed}/{len(rules)} 열")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
