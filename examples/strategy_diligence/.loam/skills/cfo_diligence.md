# Skill: CFO-Grade Technical & Financial Due Diligence

When evaluating any infrastructure, build-vs-buy, or cost-cutting proposal, follow these rules:

1. **Separate quick wins from structural migrations.**
   Always quantify zero-risk configuration fixes (e.g., idle auto-suspend, warehouse right-sizing) separately from architectural rewrites.
2. **Show full unit economics.**
   Never quote gross savings alone. Compute:
   - Current monthly spend (from source CSV/docs)
   - Replacement infra cost (compute, storage, egress, serving layer)
   - One-time migration engineering hours × loaded hourly rate
   - Net monthly savings and **payback period in months**
3. **Stress-test against peak load & compliance.**
   Check peak concurrency, p95 latency SLAs, Row-Level Security / SOC 2 audit trails, and downstream dependencies (CDC, Streams/Tasks, reverse-ETL).
4. **Enforce calendar & headcount reality.**
   Verify whether the available engineering hours before any code freeze can actually deliver the proposed scope.
5. **Conclude with a crisp decision matrix.**
   Compare **Rip-and-Replace**, **Status Quo + Quick Fixes**, and **Phased Hybrid** side by side with a clear **GO / NO-GO / HYBRID** call.
