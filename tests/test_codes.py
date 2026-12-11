import pytest
from hc.codes import code_version, is_dx_shape, mapping_rate, norm_dept, norm_dx


@pytest.mark.parametrize("raw, expected", [
    ("I10.9", "I10.9"), ("i10.9", "I10.9"), ("I109", "I10.9"), (" I10.9", "I10.9"), ("I10.9 ", "I10.9"),
    ("J00", "J00"), ("I5011", "I50.11"), ("e11.9", "E11.9"), ("", ""),
])
def test_norm_dx(raw, expected):
    assert norm_dx(raw) == expected


@pytest.mark.parametrize("code, ok", [
    ("I10.9", True), ("J00", True), ("I50.11", True), ("I1O.9", False), ("E1L.9", False), ("고혈압", False), ("", False),
])
def test_is_dx_shape(code, ok):
    assert is_dx_shape(code) is ok


@pytest.mark.parametrize("raw, expected", [("1", "01"), ("01", "01"), ("0", "00"), ("99", "99"), (" 5", "05")])
def test_norm_dept(raw, expected):
    assert norm_dept(raw) == expected


@pytest.mark.parametrize("day, ver", [("2025-12-31", "KCD-8"), ("2026-01-01", "KCD-9"), ("2026-11-30", "KCD-9")])
def test_code_version_boundary(day, ver):
    assert code_version(day) == ver


def test_mapping_rate():
    rate, miss = mapping_rate(["01", "01", "1", "99"], ["01", "23"])
    assert rate == 0.5
    assert miss == {"1": 1, "99": 1}
