# Warehouse Query & Concurrency Profile (Q2/Q3 Audit)

## 1. ETL_NIGHTLY_WH ($6,330/mo)
- Runs 2:00 AM – 4:15 AM UTC daily; single-threaded batch transforms (concurrency ~1.2).
- Total raw data scanned per night: ~180 GB Parquet in S3 (total active hot dataset: 1.4 TB).
- Auto-suspend is currently 600s (10 min), causing ~18% idle credit burn between sequential dbt jobs.
- Uses 14 Snowflake Streams & Tasks for incremental CDC upserts into `dim_customers` and `fct_orders`.

## 2. BI_DASHBOARD_WH ($5,070/mo)
- Serves 42 active Looker & Metabase users (finance, ops, execs).
- **Peak load:** Monday 8:00–10:00 AM CT hits **38–42 concurrent queries** simultaneously.
- Enforces **Row-Level Security (RLS)** policies by region and customer tier directly in Snowflake views.
- Exec SLA: dashboard p95 load time must stay under 3.5 seconds.

## 3. ADHOC_DS_WH ($2,040/mo)
- Used by 4 data scientists for exploratory SQL & notebook feature extraction.
- Auto-suspend is mistakenly set to **1800s (30 minutes)**; audit shows 64% of billed credits are pure idle time.

## 4. ANALYTICS_WH ($1,155/mo)
- Small warehouse for scheduled finance exports and reverse-ETL (Census) to Salesforce.
