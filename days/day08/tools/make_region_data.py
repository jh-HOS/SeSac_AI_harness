"""make_region_data.py — 지역 의료자원 실습용 '합성 대체본' 생성기 (Day08, 수업용)

실행: uv run python days/day08/tools/make_region_data.py
결과: data/synthetic/day08_hospitals_synth_cp949.csv  전국 병의원 현황과 같은 열 구조(CP949 글자표, 30,012행)
      data/synthetic/day08_population_synth.csv       시군구 주민등록 인구표와 같은 열 구조(UTF-8, 250행)
      data/synthetic/day08_README.txt                 이 자료가 무엇인지 적은 안내문

합성 대체본 — 실제 통계 아님. 시도 이름 17개만 실제 이름이고, 시군구 229곳의 이름·인구·기관은 모두 가짜다.
기관 이름 끝에 (합성)을 붙였다. 같은 시드(20261209)라 누가 언제 실행해도 글자 하나까지 같은 파일이 나온다.
실제 자료에서 자주 만나는 문제(글자표·앞자리 0·빈칸·중복·표기 불일치·입력 실수)를 일부러 심어 두었다.
"""
import csv
import hashlib
import random
from pathlib import Path

SEED = 20261209                                    # 수업 날짜를 시드로 → 반 전체 같은 난수
N_BASE = 30000                                     # 기관 수(중복으로 심는 12행 제외)
OUT_DIR = Path("data/synthetic")
HOSP = OUT_DIR / "day08_hospitals_synth_cp949.csv"
POP = OUT_DIR / "day08_population_synth.csv"
NOTE = OUT_DIR / "day08_README.txt"

# (짧은 이름, 정식 이름, 시도코드, 시군구 수, 유형, 우편번호 시작) — 시도 이름·코드 체계만 실제와 같다
SIDO = [
    ("서울", "서울특별시", "110000", 25, "metro", 1000), ("부산", "부산광역시", "210000", 16, "metro", 46000),
    ("인천", "인천광역시", "220000", 10, "metro", 21000), ("대구", "대구광역시", "230000", 9, "metro", 41000),
    ("광주", "광주광역시", "240000", 5, "metro", 61000), ("대전", "대전광역시", "250000", 5, "metro", 34000),
    ("울산", "울산광역시", "260000", 5, "metro", 44000), ("경기", "경기도", "310000", 31, "do", 10000),
    ("강원", "강원특별자치도", "320000", 18, "do", 24000), ("충북", "충청북도", "330000", 11, "do", 27000),
    ("충남", "충청남도", "340000", 15, "do", 31000), ("전북", "전북특별자치도", "350000", 14, "do", 54000),
    ("전남", "전라남도", "360000", 22, "do", 57000), ("경북", "경상북도", "370000", 22, "do", 36000),
    ("경남", "경상남도", "380000", 18, "do", 50000), ("제주", "제주특별자치도", "390000", 2, "do", 63000),
    ("세종", "세종특별자치시", "410000", 1, "sejong", 30000),
]
STEMS = ("가람 나래 다솜 라온 마루 바다 새별 아라 한빛 푸른 누리 도담 미르 보람 슬기 은솔 해솔 가온 다온 소담 "
         "이든 초롱 하늘 단비 별하 새롬 온새 윤슬 잔디 한울 고운 늘봄 다래 마음 버들 솔빛 아름 여울 지음 한결").split()
WORDS = ("새봄 맑은 든든 햇살 미소 다정 온누리 바른 밝은 열린 늘편한 참좋은 푸른숲 연세봄 서울봄 한마음 사랑 "
         "정다운 튼튼 으뜸 누리봄 새하늘 한사랑 예쁜 편안한 고마운 반가운 싱그런 포근한 든솔").split()
DEPTS = ["내과", "내과", "내과", "소아청소년과", "정형외과", "이비인후과", "가정의학과", "안과", "피부과",
         "산부인과", "정신건강의학과", "외과", "비뇨의학과", "신경과", "재활의학과", ""]
KIND_CODE = {"상급종합병원": "01", "종합병원": "11", "병원": "21", "요양병원": "28", "의원": "31", "치과병원": "41",
             "치과의원": "51", "보건소": "71", "보건지소": "72", "한방병원": "92", "한의원": "93"}


def make_districts(rng):
    """시군구 229곳(이름·코드·인구·유형)을 만든다. 같은 이름의 구·시·군이 여러 시도에 나온다(실제의 '중구'처럼)."""
    out = []
    for short, full, code, n, typ, zip0 in SIDO:
        if typ == "sejong":
            names = ["세종시"]
        else:
            stems = rng.sample(STEMS, n)
            if short in ("서울", "부산", "대전") and "한빛" not in stems:
                stems[0] = "한빛"                       # 기본 예시 구 '한빛구'가 세 시도에 있게
            if short == "서울":
                stems.remove("한빛")
                stems.insert(0, "한빛")
            n_si = n if typ == "metro" else max(1, round(n * 0.45))
            names = []
            for k, s in enumerate(stems):
                if typ == "metro":
                    names.append(s + ("군" if short != "서울" and k == n - 1 else "구"))
                else:
                    names.append(s + ("시" if k < n_si else "군"))
        for k, name in enumerate(names, start=1):
            suffix = name[-1]
            if typ == "sejong":
                pop = 391000 + rng.randrange(0, 900)
            elif suffix == "구":
                pop = int(rng.triangular(80000, 560000, 230000))
            elif suffix == "시":
                pop = int(rng.triangular(60000, 900000, 180000))
            else:
                pop = int(rng.triangular(18000, 110000, 38000))
            if short == "서울":
                factor = 1.35
            elif typ == "metro":
                factor = 1.15 if suffix == "구" else 0.8
            elif suffix == "군":
                factor = 0.72
            else:
                factor = 1.0 if short == "경기" else 0.93
            factor *= rng.lognormvariate(0, 0.22)      # 지역마다 다른 '의료기관 밀도'
            out.append({"sido": short, "sido_full": full, "sido_code": code, "sgg": name,
                        "sgg_code": f"{code[:2]}{k:04d}", "pop": pop, "kind": suffix, "factor": factor,
                        "zip0": zip0 + (k - 1) * 100})
    return out


def kind_weights(d):
    """그 시군구에서 기관 종류가 뽑힐 가중치. 군 지역은 병원이 드물고 보건지소가 많다."""
    big = d["pop"] >= 300000 and d["kind"] != "군"
    gun = d["kind"] == "군"
    return {"상급종합병원": 0.0016 if big else 0.0, "종합병원": 0.0016 if gun else 0.0050,
            "병원": 0.006 if gun else 0.021, "요양병원": 0.030 if gun else 0.017, "의원": 0.44 if gun else 0.50,
            "치과병원": 0.0 if gun else 0.003, "치과의원": 0.20 if gun else 0.26, "한방병원": 0.002 if gun else 0.008,
            "한의원": 0.21 if gun else 0.19, "보건지소": 0.16 if gun else (0.0 if d["kind"] == "구" else 0.03)}


def doctors(kind, rng):
    """종별에 맞는 의사 수."""
    if kind == "상급종합병원":
        return int(max(300, min(1500, rng.gauss(620, 160))))
    if kind == "종합병원":
        return int(max(15, min(350, rng.lognormvariate(4.0, 0.6))))
    if kind == "병원":
        return int(max(2, min(40, rng.lognormvariate(1.9, 0.6))))
    if kind in ("요양병원", "한방병원"):
        return rng.randint(2, 11)
    if kind == "치과병원":
        return rng.randint(3, 20)
    if kind == "보건소":
        return rng.randint(2, 8)
    if kind == "보건지소":
        return 1
    return rng.choices([1, 2, 3, 4, 5, 6], weights=[72, 18, 5, 3, 1, 1])[0]   # 의원·치과의원·한의원


def open_date(rng):
    """개설일자(YYYYMMDD 글자). 최근에 연 곳이 더 많다."""
    y = int(rng.triangular(1975, 2027, 2016))
    m = rng.randint(1, 11 if y == 2026 else 12)
    return f"{min(y, 2026)}{m:02d}{rng.randint(1, 28):02d}"


def make_hospitals(districts, rng):
    """기관 30,000곳: 시군구마다 보건소 1곳 + 인구×밀도에 비례해 나눈 나머지."""
    weights = [d["pop"] * d["factor"] for d in districts]
    rest = N_BASE - len(districts)
    raw = [w / sum(weights) * rest for w in weights]
    counts = [int(x) for x in raw]
    order = sorted(range(len(raw)), key=lambda i: (raw[i] - counts[i], -i), reverse=True)
    for i in order[: rest - sum(counts)]:
        counts[i] += 1                                  # 남는 몫을 소수 부분이 큰 순서로 1씩(합계를 정확히 맞춤)
    rows = []
    for d, c in zip(districts, counts):
        kw = kind_weights(d)
        kinds = ["보건소"] + rng.choices(list(kw), weights=list(kw.values()), k=c)
        for kind in kinds:
            word = rng.choice(WORDS)
            if kind == "의원":
                name = f"{word}{rng.choice(DEPTS)}의원"
            elif kind == "상급종합병원":
                name = f"{word}대학교병원"
            elif kind == "보건소":
                name = f"{d['sgg']}보건소"
            elif kind == "보건지소":
                name = f"{d['sgg']} {word}보건지소"
            else:
                name = f"{word}{kind}"
            rows.append({"요양기호": "", "요양기관명": f"{name}(합성)", "종별코드": KIND_CODE[kind], "종별코드명": kind,
                         "시도코드": d["sido_code"], "시도코드명": d["sido"], "시군구코드": d["sgg_code"],
                         "시군구코드명": d["sgg"], "우편번호": f"{d['zip0'] + rng.randrange(100):05d}",
                         "개설일자": open_date(rng), "총의사수": doctors(kind, rng)})
    rng.shuffle(rows)
    for i, r in enumerate(rows, start=1):
        r["요양기호"] = f"SYNH-{i:05d}"                 # 수업용 합성 번호(실제 암호화요양기호 아님)
    return rows


def plant_hospital_problems(rows, rng):
    """문제를 서로 다른 행에 심는다(행마다 한 가지). 무엇이 어디 있는지는 수업에서 코드로 찾는다."""
    clinics = [i for i, r in enumerate(rows) if r["종별코드명"] == "의원"]
    dental = [i for i, r in enumerate(rows) if r["종별코드명"] == "치과의원"]
    used = set()

    def pick(pool, k):
        got = rng.sample([i for i in pool if i not in used], k)
        used.update(got)
        return got

    everything = range(len(rows))
    for i, v in zip(pick(clinics, 3), (2100, 1800, 1650)):
        rows[i]["총의사수"] = v                          # 의원인데 의사 수천 명(입력 실수)
    for i in pick(clinics, 35):
        rows[i]["종별코드명"] = "의원 "                   # 뒤에 공백
    for i in pick(dental, 20):
        rows[i]["종별코드명"] = " 치과의원"               # 앞에 공백
    for i in pick(everything, 180):
        rows[i]["총의사수"] = ""                         # 빈칸
    for i in pick(everything, 4):
        rows[i]["총의사수"] = f'{rows[i]["총의사수"]}명'    # 숫자 칸에 단위를 같이 적음
    for i in pick(everything, 60):
        rows[i]["우편번호"] = ""
    for i in pick(everything, 25):
        rows[i]["개설일자"] = ""
    for i in pick(everything, 40):
        s = rows[i]["개설일자"]
        rows[i]["개설일자"] = f"{s[:4]}-{s[4:6]}-{s[6:]}"   # 날짜 형식이 섞임
    for i, v in zip(pick(everything, 3), ("20231301", "20220230", "19990931")):
        rows[i]["개설일자"] = v                          # 달력에 없는 날짜
    dup_src = pick(everything, 12)
    for i in dup_src:
        rows.insert(rng.randrange(len(rows)), dict(rows[i]))   # 같은 행을 통째로 한 번 더(요양기호 중복)
    return rows


def make_population(districts, rng):
    """주민등록 인구표 모양: 전국 1행 + 시도 17행 + 시군구 229행 + 지난달 행이 남은 3곳."""
    month = "2026-11"
    rows = [{"시도명": "전국", "시군구명": "", "총인구수": sum(d["pop"] for d in districts), "기준월": month}]
    old = set(rng.sample(range(len(districts)), 3))
    spaced = set(rng.sample([i for i in range(len(districts)) if i not in old], 4))
    for short, full, code, n, typ, zip0 in SIDO:
        mine = [(i, d) for i, d in enumerate(districts) if d["sido"] == short]
        rows.append({"시도명": full, "시군구명": "", "총인구수": sum(d["pop"] for _, d in mine), "기준월": month})
        for i, d in mine:
            if i in old:                                # 지난달(2026-10) 행이 지워지지 않고 남음 → 키 중복
                rows.append({"시도명": full, "시군구명": d["sgg"], "총인구수": d["pop"] + rng.randint(40, 400), "기준월": "2026-10"})
            name = d["sgg"] + (" " if i in spaced else "")   # 이름 뒤 공백 4곳
            rows.append({"시도명": full, "시군구명": name, "총인구수": d["pop"], "기준월": month})
    for r in rows:
        r["세대수"] = f'{int(r["총인구수"] / 2.2):,}'
        r["총인구수"] = f'{r["총인구수"]:,}'              # 1,234,567 처럼 쉼표가 든 글자
    return [{k: r[k] for k in ("시도명", "시군구명", "총인구수", "세대수", "기준월")} for r in rows]


def write_csv(path, rows, encoding):
    with open(path, "w", newline="", encoding=encoding) as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\n")   # 줄바꿈을 \n 하나로 고정
        w.writeheader()
        w.writerows(rows)
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def main():
    rng = random.Random(SEED)
    districts = make_districts(rng)
    hosp = plant_hospital_problems(make_hospitals(districts, rng), rng)
    pop = make_population(districts, rng)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    h1 = write_csv(HOSP, hosp, "cp949")
    h2 = write_csv(POP, pop, "utf-8")
    NOTE.write_text("합성 대체본 — 실제 통계 아님 (Day08 수업용)\n"
                    "day08_hospitals_synth_cp949.csv : 전국 병의원 현황과 같은 열 구조, 글자표 CP949\n"
                    "day08_population_synth.csv      : 시군구 주민등록 인구표와 같은 열 구조, 글자표 UTF-8\n"
                    "시도 이름 17개만 실제 이름이고 시군구·기관·인구는 모두 가짜입니다. 실제 지역 통계로 인용하지 마세요.\n"
                    "다시 만들기: uv run python days/day08/tools/make_region_data.py (시드 20261209)\n", encoding="utf-8", newline="\n")
    print("합성 대체본 — 실제 통계 아님")
    print(f"만든 파일: {HOSP} · {len(hosp):,}행 · 지문 {h1}")
    print(f"만든 파일: {POP} · {len(pop):,}행 · 지문 {h2}")


if __name__ == "__main__":
    main()
