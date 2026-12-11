# Example: Code Review + Deterministic Test Gate (`pr_audit.yaml`)

Demonstrates how engineering teams combine **deterministic CI gates** with **cross-model parallel PR review**:

1. **Staff Software Engineer** (`openai/gpt-5-mini`) fixes a buggy billing module while honoring `.loam/memory.md` standing rules.
2. **Deterministic Test Gate (`type: gate`)** runs `python3 -m unittest -v test_billing.py` — if it fails, Loam automatically loops back to the Coder with the exact test output.
3. **Parallel PR Review (`type: parallel_review`)** runs a **Security Auditor** (`anthropic/claude-sonnet-5.5`) and **Architecture Reviewer** (`google/gemini-2.5-flash-lite`) until both sign off `APPROVED` (saving `review_notes.md`).

## Run It

```bash
cd examples/code_review_gate
loam run pr_audit.yaml "Fix all precision and security bugs in billing.py and make all unit tests pass" -y
```
