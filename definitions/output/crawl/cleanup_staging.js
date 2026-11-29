const STAGING_TABLES = ['pages', 'requests', 'parsed_css']
const STAGING_RETENTION_DAYS = 7
const projectId = dataform.projectConfig.defaultDatabase

STAGING_TABLES.forEach((table) => {
  operate(`cleanup_crawl_staging_${table}`)
    .tags(['crawl_cleanup'])
    .queries(
      (ctx) => `
DECLARE total_partitions INT64 DEFAULT 0;
DECLARE waiting_count INT64 DEFAULT 0;
DECLARE stale_count INT64 DEFAULT 0;
DECLARE stale_details STRING DEFAULT NULL;

SET (total_partitions, waiting_count, stale_count, stale_details) = (
  WITH cutoff AS (
    SELECT TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL ${STAGING_RETENTION_DAYS} DAY) AS ts
  ),
  staging AS (
    SELECT
      partition_id,
      total_rows AS staging_rows,
      last_modified_time AS staging_last_modified
    FROM \`${projectId}.crawl_staging.INFORMATION_SCHEMA.PARTITIONS\`
    WHERE table_name = '${table}'
      AND total_rows > 0
  ),
  prod AS (
    SELECT
      partition_id,
      total_rows AS prod_rows,
      last_modified_time AS prod_last_modified
    FROM \`${projectId}.crawl.INFORMATION_SCHEMA.PARTITIONS\`
    WHERE table_name = '${table}'
  ),
  evaluated AS (
    SELECT
      s.partition_id,
      s.staging_rows,
      s.staging_last_modified,
      p.prod_rows,
      p.prod_last_modified,
      s.staging_last_modified <= c.ts AS staging_age_ok,
      (
        p.prod_rows IS NOT NULL
        AND p.prod_rows = s.staging_rows
        AND p.prod_last_modified IS NOT NULL
        AND p.prod_last_modified >= s.staging_last_modified
      ) AS copied_ok,
      (
        p.prod_last_modified IS NOT NULL
        AND p.prod_last_modified <= c.ts
      ) AS copy_age_ok
    FROM staging AS s
    CROSS JOIN cutoff AS c
    LEFT JOIN prod AS p
      ON s.partition_id = p.partition_id
  ),
  classified AS (
    SELECT
      partition_id,
      CASE
        WHEN copied_ok AND staging_age_ok AND copy_age_ok THEN 'ready'
        WHEN staging_age_ok AND NOT copied_ok THEN 'stale_unverified'
        ELSE 'waiting'
      END AS status,
      CASE
        WHEN prod_rows IS NULL THEN CONCAT(partition_id, ': missing partition in crawl')
        WHEN prod_rows != staging_rows THEN CONCAT(
          partition_id, ': row count mismatch (staging=', CAST(staging_rows AS STRING),
          ', crawl=', CAST(prod_rows AS STRING), ')'
        )
        WHEN prod_last_modified IS NULL OR prod_last_modified < staging_last_modified THEN CONCAT(
          partition_id, ': staging modified after crawl (staging=',
          CAST(staging_last_modified AS STRING), ', crawl=',
          COALESCE(CAST(prod_last_modified AS STRING), 'missing'), ')'
        )
        ELSE NULL
      END AS issue
    FROM evaluated
  )
  SELECT AS STRUCT
    COUNT(*) AS total_partitions,
    COUNTIF(status = 'waiting') AS waiting_count,
    COUNTIF(status = 'stale_unverified') AS stale_count,
    STRING_AGG(IF(status = 'stale_unverified', issue, NULL), '; ' ORDER BY partition_id) AS stale_details
  FROM classified
);

IF stale_count > 0 THEN
  RAISE USING MESSAGE = FORMAT(
    'crawl_staging.${table} has stale unverified partition(s) (>= ${STAGING_RETENTION_DAYS}d): %s',
    stale_details
  );
ELSEIF total_partitions > 0 AND waiting_count = 0 THEN
  -- Truncate crawl_failures first so any permission/transient error keeps crawl_staging intact for retry.
  TRUNCATE TABLE ${ctx.ref('crawl_failures', table)};
  TRUNCATE TABLE ${ctx.ref('crawl_staging', table)};
END IF;
`
    )
})
