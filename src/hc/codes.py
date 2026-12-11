"""hc.codes — 의료 코드 표기 통일과 매핑 점검 (Day10)."""
import re

DX_PATTERN = re.compile(r"^[A-Z][0-9]{2}(\.[0-9]{1,2})?$")
KCD9_START = "2026-01-01"                              # KCD-9 시행일


def norm_dx(code):
    """진단 코드 표기 통일: 공백 제거 → 대문자 → 4글자 이상이고 점이 없으면 3번째 글자 뒤에 점."""
    c = code.strip().upper()
    if len(c) >= 4 and "." not in c:
        c = c[:3] + "." + c[3:]
    return c


def is_dx_shape(code):
    """통일한 진단 코드가 '영문 1 + 숫자 2 (+ 점 + 숫자 1~2)' 모양이면 True."""
    return bool(DX_PATTERN.match(code))


def norm_dept(code):
    """진료과목 코드: 공백 제거 후 두 자리로('1' → '01')."""
    return code.strip().zfill(2)


def code_version(visit_date):
    """진료일(YYYY-MM-DD)로 진단 코드표 버전을 정한다."""
    return "KCD-9" if visit_date >= KCD9_START else "KCD-8"


def mapping_rate(codes, table):
    """codes 중 table 에 있는 비율(0~1)과 미매칭 값별 건수를 돌려준다."""
    table = set(table)
    miss = {}
    for c in codes:
        if c not in table:
            miss[c] = miss.get(c, 0) + 1
    n = len(codes)
    return (n - sum(miss.values())) / n if n else 1.0, miss
