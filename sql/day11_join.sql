-- 약국 표와 병의원 표를 '구'로 이어 붙이기(JOIN)
WITH p AS (
  SELECT split_part(DUTYADDR, ' ', 2) AS 구, count(*) AS 약국
  FROM (SELECT unnest(TbPharmacyOperateInfo.row, recursive := true)
        FROM read_json_auto('data/raw/seoul/TbPharmacyOperateInfo/*/page_*.json'))
  GROUP BY 구
),
h AS (
  SELECT split_part(DUTYADDR, ' ', 2) AS 구, count(*) AS 병의원
  FROM (SELECT unnest(TbHospitalInfo.row, recursive := true)
        FROM read_json_auto('data/raw/seoul/TbHospitalInfo/*/page_*.json'))
  GROUP BY 구
)
SELECT p.구, p.약국, h.병의원, round(h.병의원 / p.약국, 1) AS 약국1곳당_병의원
FROM p JOIN h ON p.구 = h.구
ORDER BY 약국1곳당_병의원 DESC;