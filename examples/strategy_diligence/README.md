# Example: Cross-Model Strategy & Due Diligence (`diligence.yaml`)

This runnable example demonstrates **every core piece of Loam working together**:

- **Cross-model adversarial debate** (`stage: debate`):
  - **Researcher** (`openrouter/openai/gpt-5-mini`) builds a data-backed proposal from `data/`.
  - **Skeptic** (`openrouter/anthropic/claude-sonnet-5.5`, read-only) verifies the math and attacks hidden risks (42 concurrent BI users, SOC 2 Row-Level Security, 14 Streams/Tasks, 6-week Q4 code freeze).
  - **Writer** (`openrouter/google/gemini-2.5-flash-lite`) synthesizes only claims that survived scrutiny into `brief.md`.
- **Persistent project memory:** [`.loam/memory.md`](.loam/memory.md) automatically injects company-wide standing rules (SOC 2, labor rate, reliability).
- **Pluggable skill:** [`.loam/skills/cfo_diligence.md`](.loam/skills/cfo_diligence.md) teaches the crew CFO-grade unit economics & decision matrices via `skills: [cfo_diligence]`.
- **Full audit trail:** Saves `meeting_transcript.md`, `outline.md`, `brief.md`, and `trace.jsonl`.

## Run It

Make sure `OPENROUTER_API_KEY` is set in your environment (or in Loam's `.env`), then run:

```bash
cd examples/strategy_diligence
loam run diligence.yaml "Should we rip out Snowflake completely and replace it with DuckDB + S3 Parquet to cut our $14.6k/mo bill, or is there a better plan?" -y
```

*(If running from the repo's virtualenv without activating it, use `../../.venv/bin/loam` instead of `loam`.)*

## Inspect the Output

After the run finishes, check the generated `runs/diligence_<timestamp>/` folder:

- `meeting_transcript.md` — full round-by-round debate between GPT-5-mini and Claude Sonnet 5.5
- `outline.md` — the locked outline both models agreed on
- `brief.md` — the final board-ready decision memo
- `loam logs` — inspect every file read, stage, and model call in `trace.jsonl`

## Swap Models on the Fly

Override any role without editing YAML:

```bash
loam run diligence.yaml "Cut our $14.6k/mo Snowflake bill?" \
  --agent-model skeptic=openrouter/deepseek/deepseek-chat \
  -y
```
