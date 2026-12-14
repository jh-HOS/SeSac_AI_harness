-- 응급실을 운영하는 종합병원이 있는 구와 해당 병원 수
WITH h AS (
  SELECT unnest(TbHospitalInfo.row, recursive := true)
  FROM read_json_auto('data/raw/seoul/TbHospitalInfo/*/page_*.json')
)
SELECT split_part(DUTYADDR, ' ', 2) AS 구,
       count(*) AS 응급실운영_종합병원수
FROM h
WHERE DUTYDIVNAM = '종합병원'
  AND DUTYERYN = '1'
GROUP BY 구
ORDER BY 응급실운영_종합병원수 DESC, 구;
