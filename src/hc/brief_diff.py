"""Day18 브리핑 비교기 — 기준(A)과 비교 파일(B)을 줄·토큰 단위로 대조하고,
B의 공식 브리핑 비권고 표현을 고친 사본(변경사항 주석 포함)을 만든다.

명령줄:  uv run python -m hc.brief_diff [기준.md 비교.md] [--out 정리본.md]
노트북:  import hc.brief_diff as bd; bd.run()        # 기본 경로 사용
종료 코드: 0 = A·B 숫자·단어 100% 일치 + 수동 검토 없음 · 1 = 차이 또는 수동 검토 필요
"""
import argparse
import difflib
import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")   # Windows cp949 콘솔 대비(노트북에선 무시)
except Exception:
    pass

ROOT = Path(__file__).resolve().parents[2]     # src/hc/brief_diff.py → 프로젝트 루트
DRAFTS = ROOT / "reports/briefings/drafts"
BASE = DRAFTS / "day18_claude_draft.md"        # 원본(A)
TARGET = DRAFTS / "day18_sample_draft.md"      # 비교 대상(B)
OUT = DRAFTS / "day18_sample_clean.md"         # 결과 — 같은 폴더

TOKEN = re.compile(r"[+-]?\d[\d,]*(?:\.\d+)?|[가-힣A-Za-z]+|\S")
NUM = re.compile(r"[+-]?\d[\d,]*(?:\.\d+)?")

RULES = [
    (r"해\s*사상 최대(?: 수준)?입니다", "했습니다", "근거 없는 최상급 해석 — 사실 서술로 끝맺음"),
    (r"\s*사상 최대(?: 수준)?",        "",         "근거 없는 최상급 해석 삭제"),
    (r"역대\s*(?:최고|최대|최저)?\s*", "",         "근거 표에 없는 비교 범위('역대') 삭제"),
    (r"처음으로\s*",                    "",         "근거 표로 확인할 수 없는 '최초' 주장 삭제"),
    (r"확실(?:히|하게)\s*",             "",         "단정 부사 삭제"),
    (r"반드시\s*",                      "",         "단정 부사 삭제"),
    (r"확실",  None, "단정 표현 — 자동 삭제 불가, 재작성 필요"),
    (r"때문",  None, "인과 단정 — 근거 표에 원인 근거 없음, 재작성 필요"),
    (r"전망",  None, "미래 예측 — 브리핑은 관측값만, 재작성 필요"),
    (r"예상",  None, "미래 예측 — 브리핑은 관측값만, 재작성 필요"),
]


def read_lines(path) -> list:
    return [l.rstrip() for l in Path(path).read_text(encoding="utf-8-sig").splitlines()]


def nums(line: str) -> list:
    return [n.replace(",", "") for n in NUM.findall(line)]


def compare(a_lines: list, b_lines: list) -> list:
    diffs = []
    sm = difflib.SequenceMatcher(None, a_lines, b_lines, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        a_blk, b_blk = a_lines[i1:i2], b_lines[j1:j2]
        for k in range(max(len(a_blk), len(b_blk))):
            a = a_blk[k] if k < len(a_blk) else None
            b = b_blk[k] if k < len(b_blk) else None
            la = i1 + k + 1 if a is not None else "-"
            lb = j1 + k + 1 if b is not None else "-"
            if a is None or b is None:
                diffs.append(("줄 추가" if a is None else "줄 삭제", la, lb, a or "", b or ""))
                continue
            ta, tb = TOKEN.findall(a), TOKEN.findall(b)
            ts = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
            for top, x1, x2, y1, y2 in ts.get_opcodes():
                if top == "equal":
                    continue
                old, new = " ".join(ta[x1:x2]), " ".join(tb[y1:y2])
                kind = "숫자" if NUM.search(old) or NUM.search(new) else "단어"
                diffs.append((kind, la, lb, old, new))
    return diffs


def clean(lines: list):
    out, log, manual = [], [], []
    for i, line in enumerate(lines, start=1):
        new = line
        for pat, rep, why in RULES:
            m = re.search(pat, new)
            if not m:
                continue
            if rep is None:
                manual.append((i, m.group().strip(), why))
                continue
            candidate = re.sub(pat, rep, new)
            if nums(candidate) != nums(new):
                manual.append((i, m.group().strip(), "자동 수정 시 숫자 변동 — 수동 검토"))
                continue
            log.append((i, m.group().strip(), rep.strip() or "(삭제)", why))
            new = candidate
        out.append(new)
    return out, log, manual


def run(base=BASE, target=TARGET, out=OUT) -> int:
    """노트북·명령줄 공용. 반환값 = 종료 코드."""
    a, b = read_lines(base), read_lines(target)

    diffs = compare(a, b)
    print(f"## 1. 차이  A={Path(base).name}  ↔  B={Path(target).name}")
    for kind, la, lb, old, new in diffs:
        print(f"  [{kind}] A{la}줄 / B{lb}줄: '{old}' → '{new}'")
    print("  ✅ 숫자·단어 100% 일치" if not diffs
          else f"  ❌ 차이 {len(diffs)}곳 (숫자 {sum(d[0]=='숫자' for d in diffs)}곳)")

    cleaned, log, manual = clean(b)
    notes = {}
    for i, old, new, why in log:
        notes.setdefault(i, []).append(f"<!-- 변경사항(B {i}줄): '{old}' → '{new}' · {why} -->")
    for i, word, why in manual:
        notes.setdefault(i, []).append(f"<!-- 수동 검토(B {i}줄): '{word}' · {why} -->")
    body = []
    for i, line in enumerate(cleaned, start=1):
        body.append(line)
        body.extend(notes.get(i, []))
    Path(out).write_text("\n".join(body) + "\n", encoding="utf-8")

    print(f"\n## 2. 비권고 표현 정리 → {out}")
    for i, old, new, why in log:
        print(f"  ✏️ {i}줄: '{old}' → '{new}' · {why}")
    for i, word, why in manual:
        print(f"  ⚠️ {i}줄: '{word}' · {why}")
    if not log and not manual:
        print("  ✅ 비권고 표현 없음")
    return 1 if diffs or manual else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="브리핑 비교·정리기")
    ap.add_argument("base", nargs="?", default=BASE)
    ap.add_argument("target", nargs="?", default=TARGET)
    ap.add_argument("--out", default=OUT)
    args = ap.parse_args(argv)
    return run(args.base, args.target, args.out)


if __name__ == "__main__" and "ipykernel" not in sys.modules:   # 노트북 셀에선 자동 실행 안 함
    sys.exit(main())