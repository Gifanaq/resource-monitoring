\getenv pass LAB_READER
SELECT 'CREATE ROLE dashboard LOGIN' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='dashboard') \gexec
ALTER ROLE dashboard PASSWORD :'pass';
CREATE OR REPLACE VIEW observations AS
WITH results AS (
 SELECT s.code, r.checked_at AS time, r.overall_level, r.status_code, r.response_time_ms,
   r.healthcheck #>> '{result,error}' AS error,
   (r.healthcheck #>> '{result,checked_at}')::timestamptz AS received,
   CASE WHEN r.healthcheck #>> '{result,error}' IS NULL THEN r.healthcheck #> '{result,snapshot}' END AS snap
 FROM check_results r JOIN checks c ON c.id=r.check_id JOIN services s ON s.id=c.service_id
 WHERE r.tls_result_id IS NOT NULL AND s.is_active AND c.is_active
)
SELECT code, time, overall_level, status_code, response_time_ms, error,
 CASE overall_level WHEN 'GREEN' THEN 1 WHEN 'YELLOW' THEN 2 WHEN 'RED' THEN 3 WHEN 'UNKNOWN' THEN 0 END AS level,
 snap->>'status' AS app_status, snap->>'reported_at' AS reported,
 snap->'http' AS traffic, (snap#>>'{capacity,in_flight_requests}')::int AS active,
 (SELECT string_agg(item->>'reason', ', ') FROM jsonb_array_elements(snap->'checks') item WHERE item->>'status'<>'ok') AS reason,
 (SELECT jsonb_object_agg(metric->>'name',metric->'value') FROM jsonb_array_elements(snap->'checks') item,
 jsonb_array_elements(NULLIF(item->'metrics','null')) metric WHERE item->>'name' IN ('storage.pool','schedule.data_freshness')
 AND metric->>'name' IN ('pool_capacity','pool_in_use','pool_waiters','pool_wait_p95','data_age')) AS metrics,
 (jsonb_path_query_first(snap,'$.checks[*] ? (@.name == "schedule.data_freshness").details.max_data_age_sec')#>>'{}')::float AS max_age, received
FROM results;
GRANT SELECT ON observations TO dashboard;
