# Day10 · 코드 매핑 인수인계 (2026-12-11)

## 후임자가 먼저 읽을 것
1. docs/data_dictionary/day10_visits_coded.csv — 열마다 뜻·모양·허용값·코드 체계
2. data/reference/ — 진료과목·진단(수업용 일부)·버전 코드표. 코드는 늘 글자로 읽는다(dtype=str)
3. 2026-01-01부터 KCD-9. 개정을 넘어 비교할 때는 앞 3자리(dx3) 또는 대응표로 묶어서 센다

## 다시 돌리는 법
- uv run python days/day10/tools/make_visits10.py
- uv run python days/day10/tools/check_dictionary.py data/processed/day10_visits_coded.csv docs/data_dictionary/day10_visits_coded.csv
- uv run pytest tests/test_codes.py (25 passed in 0.07s)

## 아직 남은 것(원본 확인 필요)
- reports/day10_unmatched.csv — 미매칭 진단 코드와 원인
- 진료과목 99 · 수가 코드 소문자/없는 코드

## 내 숫자
- 진료과목 매핑률: (  )% → (  )%
- 진단 코드 종류: (  ) → (  )
- 사전 점검: 통과 (  )/11 열
