const pastMonth = constants.fnPastMonth(constants.currentMonth)
const prevMonth = constants.fnPastMonth(pastMonth)

publish('tech_report_landscape', {
  schema: 'reports',
  type: 'table',
  tags: ['crux_ready'],
  description:
    'Technology landscape dataset (>=1,000 origins) with priority-based category group, all groups, mobile CWV pass rates, and implies/requires edges exported to GCS'
})
  .query(
    (ctx) => `
WITH category_groups AS (
  SELECT
    c.id,
    c.name AS category,
    COALESCE(c.priority, 99) AS priority,
    c.groups
  FROM ${ctx.ref('wappalyzer', 'categories')} AS c
),

adoption_window AS (
  SELECT
    date,
    technology,
    adoption.mobile AS origins
  FROM ${ctx.ref('reports', 'tech_report_adoption')}
  WHERE
    date IN ('${prevMonth}', '${pastMonth}')
    AND geo = 'ALL'
    AND rank = 'ALL'
    AND version = 'ALL'
    AND technology != 'ALL'
),

adoption_current AS (
  SELECT
    CAST(date AS STRING) AS date,
    technology,
    origins
  FROM adoption_window
  WHERE
    date = '${pastMonth}'
    AND origins >= 1000
),

adoption_prev AS (
  SELECT
    technology,
    origins AS prev_origins
  FROM adoption_window
  WHERE date = '${prevMonth}'
),

tech_group_ranks AS (
  SELECT
    t.name AS technology,
    ARRAY_AGG(
      g.name
      ORDER BY cg.priority ASC, cg.id ASC, g_offset ASC
      LIMIT 1
    )[SAFE_OFFSET(0)] AS primary_group,
    ARRAY_AGG(DISTINCT g.name ORDER BY g.name) AS all_groups
  FROM ${ctx.ref('wappalyzer', 'technologies')} AS t
  CROSS JOIN UNNEST(t.categories) AS cat
  INNER JOIN category_groups AS cg
    ON cg.category = cat
  CROSS JOIN UNNEST(cg.\`groups\`) AS group_name WITH OFFSET AS g_offset
  INNER JOIN ${ctx.ref('wappalyzer', 'groups')} AS g
    ON g.name = group_name
  GROUP BY t.name
),

active_raw AS (
  SELECT
    c.date,
    c.technology,
    c.origins,
    p.prev_origins,
    COALESCE(tg.primary_group, 'Other') AS \`group\`,
    COALESCE(tg.all_groups, ['Other']) AS \`groups\`,
    t.implies AS raw_implies,
    t.requires AS raw_requires
  FROM adoption_current AS c
  LEFT JOIN adoption_prev AS p
    USING (technology)
  INNER JOIN ${ctx.ref('wappalyzer', 'technologies')} AS t
    ON c.technology = t.name
  LEFT JOIN tech_group_ranks AS tg
    ON c.technology = tg.technology
),

active_names AS (
  SELECT technology
  FROM active_raw
),

implies_clean AS (
  SELECT
    a.technology,
    ARRAY_AGG(DISTINCT target ORDER BY target) AS implies
  FROM active_raw AS a,
    UNNEST(a.raw_implies) AS raw_target
  CROSS JOIN UNNEST([TRIM(SPLIT(raw_target, '\\\\;')[SAFE_OFFSET(0)])]) AS target
  INNER JOIN active_names AS valid
    ON target = valid.technology
  WHERE target != a.technology
  GROUP BY a.technology
),

requires_clean AS (
  SELECT
    a.technology,
    ARRAY_AGG(DISTINCT target ORDER BY target) AS requires
  FROM active_raw AS a,
    UNNEST(a.raw_requires) AS raw_target
  CROSS JOIN UNNEST([TRIM(SPLIT(raw_target, '\\\\;')[SAFE_OFFSET(0)])]) AS target
  INNER JOIN active_names AS valid
    ON target = valid.technology
  WHERE target != a.technology
  GROUP BY a.technology
),

cwv_current AS (
  SELECT
    technology,
    ROUND(MAX(IF(v.name = 'overall', SAFE_DIVIDE(v.mobile.good_number, v.mobile.tested) * 100, NULL)), 1) AS cwv,
    ROUND(MAX(IF(v.name = 'LCP', SAFE_DIVIDE(v.mobile.good_number, v.mobile.tested) * 100, NULL)), 1) AS lcp,
    ROUND(MAX(IF(v.name = 'INP', SAFE_DIVIDE(v.mobile.good_number, v.mobile.tested) * 100, NULL)), 1) AS inp,
    ROUND(MAX(IF(v.name = 'CLS', SAFE_DIVIDE(v.mobile.good_number, v.mobile.tested) * 100, NULL)), 1) AS cls
  FROM ${ctx.ref('reports', 'tech_report_core_web_vitals')}
  CROSS JOIN UNNEST(vitals) AS v
  WHERE
    date = '${pastMonth}'
    AND geo = 'ALL'
    AND rank = 'ALL'
    AND version = 'ALL'
    AND technology != 'ALL'
  GROUP BY technology
)

SELECT
  a.date,
  a.technology,
  a.origins,
  ROUND(SAFE_DIVIDE(a.origins - a.prev_origins, NULLIF(a.prev_origins, 0)) * 100, 1) AS mom_pct,
  cwv.cwv,
  cwv.lcp,
  cwv.inp,
  cwv.cls,
  a.\`group\`,
  a.\`groups\`,
  COALESCE(i.implies, []) AS implies,
  COALESCE(r.requires, []) AS requires
FROM active_raw AS a
LEFT JOIN cwv_current AS cwv
  USING (technology)
LEFT JOIN implies_clean AS i
  USING (technology)
LEFT JOIN requires_clean AS r
  USING (technology)
ORDER BY
  a.origins DESC,
  a.technology ASC
`
  )
  .postOps(
    (ctx) => `
SELECT
  reports.run_export_job(
    JSON '''{
      "destination": "cloud_storage",
      "config": {
        "bucket": "${constants.bucket}",
        "name": "${constants.storagePath}tech_report_landscape.json"
      },
      "query": "SELECT * FROM ${ctx.self()} ORDER BY origins DESC, technology ASC"
    }'''
  );
`
  )
