const RESPONSE_BODY_RETENTION_MONTHS = 18

operate('cleanup_crawl_requests_response_body', {
  disabled: true
})
  //.tags(['crawl_cleanup'])
  .queries(
    (ctx) => `
DECLARE cutoff_date DATE DEFAULT DATE_SUB(
  DATE_TRUNC(CURRENT_DATE('UTC'), MONTH),
  INTERVAL ${RESPONSE_BODY_RETENTION_MONTHS} MONTH
);

UPDATE ${ctx.ref('crawl', 'requests')}
SET response_body = NULL
WHERE date = cutoff_date
  AND response_body IS NOT NULL;
`
  )
