-- 원본 JSON을 바로 읽어 구별 약국 수와 일요일 21시 영업 약국 수를 센다 (pandas 결과와 비교용)
WITH pharm AS (
  SELECT unnest(TbPharmacyOperateInfo.row, recursive := true)
  FROM read_json_auto('data/raw/seoul/TbPharmacyOperateInfo/*/page_*.json')
)
SELECT
  split_part(DUTYADDR, ' ', 2)                                        AS 구,
  count(*)                                                             AS 약국수,
  count(*) FILTER (WHERE DUTYTIME7S IS NOT NULL AND DUTYTIME7C IS NOT NULL
                     AND ( (DUTYTIME7S < DUTYTIME7C AND DUTYTIME7S <= '2100' AND '2100' < DUTYTIME7C)
                        OR (DUTYTIME7S > DUTYTIME7C AND ('2100' >= DUTYTIME7S OR '2100' < DUTYTIME7C)) )
                  )                                                    AS 일요일21시영업
FROM pharm
GROUP BY 구
ORDER BY 일요일21시영업 DESC, 구;