"""hc.quality 오류 주입 테스트 (Day14 7교시) — 일부러 망가뜨린 표를 검사기가 잡는지 확인한다."""
from pathlib import Path

import pandas as pd
import pytest

from hc.quality import check_file, main, violations

SRC = Path("data/synthetic/day14/inbox/lab_results_2026-12-10.csv")


@pytest.fixture
def clean():
    """12-10 파일(약속을 지킨 날)의 앞 200행 — 테스트마다 새 복사본."""
    if not SRC.exists():
        pytest.skip("접수 파일이 없음 → D14-02A·D14-02B 먼저")
    return pd.read_csv(SRC).head(200).copy()


def first_positive(d):
    return d.index[d["result"] == "양성"][0]


def age_250(d):
    d.loc[5, "age"] = 250
    return d


def age_with_unit(d):
    d["age"] = d["age"].astype(str)
    d.loc[5, "age"] = "45세"
    return d


def ct_99(d):
    d.loc[first_positive(d), "ct_value"] = 99.0
    return d


def result_pos(d):
    d.loc[5, "result"] = "POS"
    return d


def lab_blank(d):
    d.loc[5, "lab_code"] = None
    return d


def duplicate_row(d):
    return pd.concat([d, d.iloc[[3]]], ignore_index=True)


def specimen_after_report(d):
    d.loc[5, "specimen_date"] = "2026-12-31"
    return d


def ct_on_negative(d):
    i = d.index[d["result"] == "음성"][0]
    d.loc[i, "ct_value"] = 25.0
    return d


def extra_column(d):
    d["memo"] = ""
    return d


INJECTIONS = [age_250, age_with_unit, ct_99, result_pos, lab_blank, duplicate_row,
              specimen_after_report, ct_on_negative, extra_column]


def test_clean_passes(clean):
    assert len(violations(clean)) == 0


@pytest.mark.parametrize("inject", INJECTIONS, ids=lambda f: f.__name__)
def test_injected_error_is_caught(clean, inject):
    assert len(violations(inject(clean))) > 0


def write_batch(folder, d, declared):
    """표를 접수 파일로 쓰고 같은 폴더에 대장(manifest.csv)을 만든다."""
    p = folder / "lab_results_2026-12-10.csv"
    d.to_csv(p, index=False, lineterminator="\n")
    (folder / "manifest.csv").write_text(f"report_date,file,declared_rows\n2026-12-10,{p.name},{declared}\n", encoding="utf-8")
    return p


def test_truncated_file_fails_row_count(clean, tmp_path):
    p = write_batch(tmp_path, clean.head(150), declared=200)      # 대장은 200행인데 150행만 도착
    r = check_file(p)
    assert r["passed"] is False and r["problems"]["행 수≠대장"] == 50


def test_gate_exit_codes(clean, tmp_path):
    good = write_batch(tmp_path, clean, declared=200)
    assert main([str(good)]) == 0                                 # 통과 → 0
    write_batch(tmp_path, result_pos(clean), declared=200)
    assert main([str(good)]) == 1                                 # 실패 → 1
