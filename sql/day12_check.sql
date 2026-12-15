-- 명령(cut/awk)으로 센 숫자와 SQL로 센 숫자를 나란히 — 쉼표가 든 이름 때문에 다른가?
SELECT 시도코드명 AS 시도,
       count(*)                                    AS 기관수,
       count(*) FILTER (WHERE 요양기관명 LIKE '%,%') AS 이름에_쉼표
FROM read_csv('data/interim/hira/2026Q3/hospitals.csv')
GROUP BY 시도
ORDER BY 기관수 DESC
LIMIT 5;