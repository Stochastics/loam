# Loam Declarative Evals (`evals/`)

Run any YAML eval suite with `loam eval`:

```bash
# Single-vendor baseline
loam eval evals/adversarial_security.yaml \
  --model openrouter/openai/gpt-5-mini \
  --out runs/eval_single_vendor.json

# Two-vendor adversarial benchmark (Reviewer = Claude, Security = Gemini)
loam eval evals/adversarial_security.yaml \
  --model openrouter/openai/gpt-5-mini \
  --agent-model reviewer=openrouter/anthropic/claude-sonnet-5.5 \
  --agent-model security=openrouter/google/gemini-2.5-flash \
  --out runs/eval_two_vendor.json

# Behavioral memory recall & override eval
loam eval evals/memory_recall.yaml \
  --model openrouter/openai/gpt-5-mini
```

Every case runs in an isolated temporary workspace, verifies `receipt.json` integrity, and reports pass rate, token usage, latency, and estimated USD cost.
