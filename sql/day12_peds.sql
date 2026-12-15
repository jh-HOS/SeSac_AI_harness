-- 서울 구별: 소아청소년과를 진료과목으로 둔 기관 수(전체 · 의원) — 적은 구부터 (기관 표 × 진료과목 표)
WITH h AS (SELECT * FROM read_csv('data/interim/hira/2026Q3/hospitals.csv') WHERE 시도코드명 = '서울'),
     s AS (SELECT DISTINCT 암호화요양기호 FROM read_csv('data/interim/hira/2026Q3/subjects.csv')
           WHERE 진료과목코드명 = '소아청소년과')
SELECT h.시군구코드명                               AS 구,
       count(*)                                     AS 소아과진료_기관,
       count(*) FILTER (WHERE h.종별코드명 = '의원') AS 그중_의원
FROM h JOIN s ON h.암호화요양기호 = s.암호화요양기호
GROUP BY 구
ORDER BY 소아과진료_기관
LIMIT 5;