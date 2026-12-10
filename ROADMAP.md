# Loam Roadmap & Notes

## Next Up (Core Harness)
- [ ] **Logs (`loam logs`)** — clean CLI viewer summarizing `trace.jsonl` (stages, tool calls, gate pass/fail, latency, token/cost summary).
- [ ] **Memory (`memory:` in YAML)** — persistent cross-session `.loam/memory.md` (project conventions, user preferences, lessons learned) injected automatically into agents.
- [ ] **Pluggable Skills (`skills:` + `loam setup`)** — drop-in markdown skill files (`.loam/skills/*.md`) configurable via an interactive `loam setup` flow (pick models → toggle skills → ready).
- [ ] **Stage Resuming (`--resume`)** — resume interrupted `run_dir` workflows (`aster`, `foxglove`, `sage`, `reed`) from any completed stage.

## Site & Release Polish (`docs/index.html` — WeatherStar 4000 / Weatherwave)
- [ ] Add one curated 1995 retro visual/photo touch to the Weatherwave page.
- [ ] Add `LICENSE` (MIT) and a short terminal GIF in `README.md`.
- [ ] Enable GitHub Pages from `/docs` on `main`.
