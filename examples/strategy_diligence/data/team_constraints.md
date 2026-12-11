# Engineering & Budget Constraints

- **Current Snowflake spend:** ~$14,595/mo ($175k/yr), up 22% YoY.
- **CFO target:** Cut monthly warehouse spend by at least **55–70%** ($8k–$10k/mo savings).
- **Proposal on the table:** "Rip out Snowflake completely and replace it with DuckDB + S3 Parquet."
- **Team capacity:** 2 data engineers (fully loaded; ~15 hrs/week available for infra work).
- **Hard constraints:**
  - Q4 code freeze starts in **6 weeks**.
  - Zero downtime allowed for Monday morning exec dashboards or Salesforce reverse-ETL.
  - SOC 2 Type II audit requires enforceable Row-Level Security (RLS) and query audit logs.
  - Estimated engineering labor cost: $125/hr (loaded).
