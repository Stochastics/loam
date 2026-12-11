# Example: SRE Incident Forensics & Blameless Postmortem (`postmortem.yaml`)

Shows how SRE and platform teams turn raw production logs, latency CSVs, and deploy diffs into an evidence-checked, blameless postmortem:

- **On-Call SRE Investigator** (`openai/gpt-5-mini`) correlates timestamps across `app_errors.log`, `deploy_diff.txt`, and `latency_metrics.csv`.
- **Reliability Skeptic** (`anthropic/claude-sonnet-5.5`) digs past "bad deploy" to surface systemic contributors (external HTTP call held inside a DB transaction, missing timeout, retry amplification, 7-minute alert lag).
- **Incident Commander** (`google/gemini-2.5-flash-lite`) synthesizes the agreed findings into a clean, blameless `postmortem.md`.

## Run It

```bash
cd examples/incident_postmortem
loam run postmortem.yaml "Investigate the Dec 8 checkout-api 503 outage and produce a blameless postmortem with P0/P1/P2 action items." -y
```
