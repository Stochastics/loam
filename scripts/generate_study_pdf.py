"""Generate the Nitty-Gritty Loam Architecture & Code Study PDF (docs/loam_deep_dive.pdf).

Run anytime after codebase changes to refresh live line counts and architecture reference:
    python3 scripts/generate_study_pdf.py
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
LOAM_PKG = REPO_ROOT / "loam"
OUT_PDF = REPO_ROOT / "docs" / "loam_deep_dive.pdf"

# Palette — clean editorial technical slate/forest/amber
FOREST = colors.HexColor("#123524")
DEEP = colors.HexColor("#0F172A")
ACCENT = colors.HexColor("#1D4ED8")
TEAL = colors.HexColor("#0F766E")
AMBER = colors.HexColor("#B45309")
SLATE = colors.HexColor("#334155")
MUTED = colors.HexColor("#64748B")
BG_LIGHT = colors.HexColor("#F8FAFC")
BG_TINT = colors.HexColor("#EFF6FF")
BG_MINT = colors.HexColor("#ECFDF5")
BG_CODE = colors.HexColor("#F1F5F9")
BORDER = colors.HexColor("#CBD5E1")


def _loc(filename: str) -> str:
    p = LOAM_PKG / filename
    if not p.is_file():
        return "—"
    return str(len(p.read_text(encoding="utf-8").splitlines()))


def _build_arch_diagram() -> Drawing:
    """Vector block diagram of Loam's end-to-end execution architecture."""
    w, h = 7.1 * inch, 2.05 * inch
    d = Drawing(w, h)
    d.add(Rect(0, 0, w, h, fillColor=BG_LIGHT, strokeColor=BORDER, strokeWidth=0.8, rx=6, ry=6))

    def box(x: float, y: float, bw: float, bh: float, title: str, sub: str, fill, stroke):
        d.add(Rect(x, y, bw, bh, fillColor=fill, strokeColor=stroke, strokeWidth=1.1, rx=5, ry=5))
        d.add(String(x + bw / 2, y + bh - 15, title, textAnchor="middle", fontName="Helvetica-Bold", fontSize=8.3, fillColor=DEEP))
        d.add(String(x + bw / 2, y + 8, sub, textAnchor="middle", fontName="Helvetica", fontSize=6.8, fillColor=SLATE))

    def arrow(x1: float, y1: float, x2: float, y2: float):
        d.add(Line(x1, y1, x2, y2, strokeColor=SLATE, strokeWidth=1.1))
        if abs(y2 - y1) < 1:
            s = 4.5 if x2 > x1 else -4.5
            d.add(Polygon([x2, y2, x2 - s, y2 + 3, x2 - s, y2 - 3], fillColor=SLATE, strokeColor=SLATE))
        else:
            s = 4.5 if y2 > y1 else -4.5
            d.add(Polygon([x2, y2, x2 - 3, y2 - s, x2 + 3, y2 - s], fillColor=SLATE, strokeColor=SLATE))

    # Top row: YAML -> Engine -> Validators -> Receipt/Eval
    y_top = 92
    box(10, y_top, 108, 42, "1. YAML Config", "config.py (8 presets)", colors.HexColor("#DBEAFE"), ACCENT)
    arrow(118, y_top + 21, 138, y_top + 21)
    box(138, y_top, 128, 42, "2. WorkflowEngine", "single|debate|gate|review", colors.HexColor("#D1FAE5"), TEAL)
    arrow(266, y_top + 21, 286, y_top + 21)
    box(286, y_top, 106, 42, "3. Hard Gates", "pytest / node --check", colors.HexColor("#FEF3C7"), AMBER)
    arrow(392, y_top + 21, 412, y_top + 21)
    box(412, y_top, 90, 42, "4. Audit & Eval", "receipt.json + evals", colors.HexColor("#E0E7FF"), ACCENT)

    # Bottom row: Core Harness + Tools + Memory/Skills + MCP
    y_bot = 16
    box(10, y_bot, 118, 44, "Harness Loop", "LiteLLM + retries + cost", colors.white, FOREST)
    box(138, y_bot, 118, 44, "ToolRegistry", "sandbox + diffs + subagent", colors.white, FOREST)
    box(266, y_bot, 114, 44, "Memory & Skills", ".loam/memory.md + *.md", colors.white, TEAL)
    box(390, y_bot, 112, 44, "Stdio MCP Client", "JSON-RPC 2.0 + timeout", colors.white, AMBER)

    # Connectors from Engine down to runtime layers
    for bx in (69, 197, 323, 446):
        d.add(Line(202, y_top, bx, y_bot + 44, strokeColor=BORDER, strokeWidth=0.9))

    d.add(String(12, h - 13, "LOAM EXECUTION DATA FLOW (PLAIN YAML -> DETERMINISTIC GATES -> VERIFIED RECEIPTS)",
                 fontName="Helvetica-Bold", fontSize=7.2, fillColor=MUTED))
    return d


def build_pdf(out_path: Path = OUT_PDF) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=letter,
        leftMargin=0.65 * inch,
        rightMargin=0.65 * inch,
        topMargin=0.6 * inch,
        bottomMargin=0.6 * inch,
        title="Loam — Nitty-Gritty Architecture & Code Study Guide",
        author="Bradley Strong",
    )

    styles = getSampleStyleSheet()
    s_title = ParagraphStyle("LoamTitle", parent=styles["Title"], fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=colors.white, alignment=0)
    s_sub = ParagraphStyle("LoamSub", parent=styles["Normal"], fontName="Helvetica", fontSize=9.5, leading=13, textColor=colors.HexColor("#CBD5E1"))
    s_h1 = ParagraphStyle("LoamH1", parent=styles["Heading1"], fontName="Helvetica-Bold", fontSize=13, leading=16, textColor=FOREST, spaceBefore=10, spaceAfter=4)
    s_h2 = ParagraphStyle("LoamH2", parent=styles["Heading2"], fontName="Helvetica-Bold", fontSize=10.2, leading=13, textColor=DEEP, spaceBefore=7, spaceAfter=2)
    s_body = ParagraphStyle("LoamBody", parent=styles["Normal"], fontName="Helvetica", fontSize=8.8, leading=12.4, textColor=SLATE, spaceAfter=4)
    s_bullet = ParagraphStyle("LoamBullet", parent=s_body, leftIndent=12, firstLineIndent=-8, spaceAfter=2.5)
    s_code = ParagraphStyle("LoamCode", parent=styles["Code"], fontName="Courier", fontSize=7.6, leading=10.2, textColor=DEEP, backColor=BG_CODE, leftIndent=6, rightIndent=6, spaceBefore=2, spaceAfter=4)
    s_callout = ParagraphStyle("LoamCallout", parent=s_body, fontSize=8.5, leading=11.8, textColor=DEEP)
    s_th = ParagraphStyle("TH", parent=s_body, fontName="Helvetica-Bold", fontSize=8.0, textColor=colors.white, spaceAfter=0)
    s_td = ParagraphStyle("TD", parent=s_body, fontSize=7.8, leading=10.5, textColor=DEEP, spaceAfter=0)

    def callout(title: str, text: str, bg=BG_TINT, border=ACCENT) -> Table:
        tbl = Table([[Paragraph(f"<b>{title}</b><br/>{text}", s_callout)]], colWidths=[7.2 * inch])
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), bg),
            ("LINEBEFORE", (0, 0), (0, -1), 3.0, border),
            ("BOX", (0, 0), (-1, -1), 0.5, BORDER),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 9),
            ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ]))
        return tbl

    def b(text: str) -> Paragraph:
        return Paragraph(f"• {text}", s_bullet)

    story: list = []

    # ── PAGE 1: COVER, MENTAL MODEL & MODULE MAP ─────────────────────────────
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    banner = Table(
        [[
            Paragraph("LOAM — NITTY-GRITTY ARCHITECTURE &amp; CODE STUDY GUIDE", s_title),
        ], [
            Paragraph(
                f"Complete Engineering Walkthrough of Every Module, Control Loop, Gate, Receipt &amp; Eval  ·  Generated {today}",
                s_sub,
            ),
        ]],
        colWidths=[7.2 * inch],
    )
    banner.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), FOREST),
        ("TOPPADDING", (0, 0), (-1, 0), 12),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 2),
        ("TOPPADDING", (0, 1), (-1, 1), 0),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 10),
        ("LEFTPADDING", (0, 0), (-1, -1), 14),
        ("RIGHTPADDING", (0, 0), (-1, -1), 14),
    ]))
    story.append(banner)
    story.append(Spacer(1, 8))

    story.append(callout(
        "The Core Mental Model",
        "An LLM by itself is a stateless <b>text → text</b> function. A <b>harness</b> is the deterministic control plane "
        "around the model: the tool-calling loop, workspace sandbox, retry shield, stage orchestrator, hard verification gates, "
        "tamper-evident receipts, and eval runner. Loam keeps this entire engine small, readable, and vendor-agnostic "
        "(Ollama, OpenRouter, Anthropic, OpenAI, Gemini) by compiling plain YAML into multi-agent crews.",
        bg=BG_MINT,
        border=TEAL,
    ))
    story.append(Spacer(1, 8))
    story.append(_build_arch_diagram())
    story.append(Spacer(1, 8))

    story.append(Paragraph("1. Complete Codebase Map (Live Line Counts)", s_h1))
    mod_rows = [
        [Paragraph(h, s_th) for h in ("Module", "LOC", "Responsibility", "Key Symbols")],
        ["loam/harness.py", _loc("harness.py"), "LiteLLM tool loop, streaming, retry shield, rollback, usage/cost", "Harness.send, _complete_with_retry, _extract_usage_and_cost"],
        ["loam/tools.py", _loc("tools.py"), "Sandboxed file/shell tools, diff previews, read-only subagent", "Tool, ToolRegistry, create_default_tools, create_spawn_subagent_tool"],
        ["loam/config.py", _loc("config.py"), "YAML workflow compiler, model resolution, local .loam/ overrides", "WorkflowConfig, AgentConfig, StageConfig, load_workflow"],
        ["loam/engine.py", _loc("engine.py"), "4-stage orchestrator, state.json resume, trace.jsonl, receipt.json", "WorkflowEngine, TraceLogger, read_run_state, verify_receipt"],
        ["loam/validators.py", _loc("validators.py"), "Deterministic gates (shell, files_exist, node --check), CSV/JSON", "run_validator, validate_html_js, inject_model_json, summarize_csv"],
        ["loam/memory.py", _loc("memory.py"), "Persistent global & project memory with tail-preserving cap", "load_memory, append_memory, clear_memory"],
        ["loam/skills.py", _loc("skills.py"), "Pluggable Markdown playbooks (.loam/skills/*.md)", "discover_skills, load_skills_block, create_starter_skill"],
        ["loam/mcp.py", _loc("mcp.py"), "Zero-dependency stdio JSON-RPC 2.0 MCP client + timeouts", "MCPServerConfig, StdioMCPClient, MCPManager"],
        ["loam/evals.py", _loc("evals.py"), "Declarative YAML eval runner + 8 graders + scorecards", "load_eval_suite, run_eval_suite, format_eval_report"],
        ["loam/cli.py + ui.py", f"{_loc('cli.py')}+{_loc('ui.py')}", "CLI subcommands, moss REPL, logs/verify/eval/resume, spinner", "main, _execute_workflow, _cmd_logs, _cmd_verify, _cmd_eval"],
    ]
    tbl_data = [mod_rows[0]] + [
        [Paragraph(f"<b>{r[0]}</b>", s_td), Paragraph(r[1], s_td), Paragraph(r[2], s_td), Paragraph(f"<font name='Courier' size='7'>{r[3]}</font>", s_td)]
        for r in mod_rows[1:]
    ]
    t = Table(tbl_data, colWidths=[1.15 * inch, 0.55 * inch, 2.55 * inch, 2.95 * inch], repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), DEEP),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, BG_LIGHT]),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(t)

    # ── PAGE 2: CORE LOOP (HARNESS.PY) & TOOLS/SANDBOX (TOOLS.PY) ────────────
    story.append(PageBreak())
    story.append(Paragraph("2. The Core Agentic Loop (loam/harness.py)", s_h1))
    story.append(Paragraph(
        "Every single agent in Loam (Coder, Researcher, Skeptic, Reviewer, Security, Designer) is just an instance of "
        "<b>Harness</b> with a different system prompt, model string, and subset of tools. Understanding <b>Harness.send()</b> "
        "means you understand 90% of how Claude Code, Codex, and every modern agent loop works under the hood.",
        s_body,
    ))
    story.append(Paragraph("Step-by-Step Anatomy of Harness.send()", s_h2))
    story.append(b("<b>Crash-Safe Checkpoint Rollback:</b> Saves <font name='Courier'>checkpoint = len(self.messages)</font> before appending the user message. If any unrecoverable exception fires mid-loop, <font name='Courier'>del self.messages[checkpoint:]</font> restores clean history so a failed API call never leaves dangling tool_call IDs."))
    story.append(b("<b>Bounded Tool Loop:</b> Runs <font name='Courier'>for _ in range(self.max_steps):</font> (default 12). Each iteration calls <font name='Courier'>_complete_with_retry()</font>. If the model returns text with no <font name='Courier'>tool_calls</font>, the loop terminates and returns <font name='Courier'>final_reply</font>."))
    story.append(b("<b>Streaming Chunk Assembly:</b> In <font name='Courier'>_complete_stream()</font>, tool calls arrive fragmented across SSE deltas keyed by <font name='Courier'>tc.index</font>. Loam concatenates <font name='Courier'>id</font>, <font name='Courier'>function.name</font>, and <font name='Courier'>function.arguments</font> in <font name='Courier'>tool_calls_by_index</font>, then converts them into a single standard assistant message."))
    story.append(b("<b>Retry Shield (stream → sync fallback):</b> <font name='Courier'>_complete_with_retry()</font> catches transient errors (<font name='Courier'>Timeout</font>, <font name='Courier'>MidStreamFallbackError</font>, <font name='Courier'>RateLimitError</font>, <font name='Courier'>502/503</font>, and empty provider responses). On retry it flips <font name='Courier'>use_stream = False</font> (eliminating mid-stream socket drops) with exponential backoff (2s, 4s, 8s, 16s)."))
    story.append(b("<b>Malformed Tool JSON Guard:</b> If a model's tool arguments get truncated by <font name='Courier'>max_tokens</font> and fail <font name='Courier'>json.loads()</font>, Loam does <i>not</i> crash—it feeds a clear error string back as a <font name='Courier'>role: tool</font> message so the model self-corrects on the next step."))
    story.append(b("<b>Per-Call Telemetry:</b> Times each LLM call with <font name='Courier'>time.monotonic()</font>, extracts <font name='Courier'>prompt_tokens</font>, <font name='Courier'>completion_tokens</font>, and <font name='Courier'>cost_usd</font> via <font name='Courier'>litellm.completion_cost</font> / <font name='Courier'>cost_per_token</font>, updates <font name='Courier'>self.total_usage</font>, and fires <font name='Courier'>on_llm_call(meta)</font>."))

    story.append(Paragraph("3. Sandboxed Tools &amp; Non-Recursive Subagents (loam/tools.py)", s_h1))
    story.append(Paragraph(
        "Tools are plain Python callables wrapped in a frozen <b>Tool</b> dataclass with a JSON Schema (<font name='Courier'>to_schema()</font>) "
        "and a <font name='Courier'>requires_confirmation</font> flag. <b>ToolRegistry.subset(allowed_names)</b> lets each agent in YAML "
        "receive least-privilege tools (e.g., Reviewers only get read-only tools and physically cannot mutate files).",
        s_body,
    ))
    story.append(b("<b>Strict Workspace Sandboxing:</b> When <font name='Courier'>strict_workspace=True</font>, <font name='Courier'>_resolve_path()</font> resolves symlinks and rejects any path escaping <font name='Courier'>root</font> via <font name='Courier'>target.relative_to(root)</font>."))
    story.append(b("<b>Output Truncation (12,000 chars):</b> <font name='Courier'>ToolRegistry.execute()</font> truncates giant command outputs or file reads at <font name='Courier'>MAX_OUTPUT_CHARS = 12_000</font> so a single <font name='Courier'>grep</font> can't blow up the context window."))
    story.append(b("<b>Unified Diff Previews &amp; Approval Gates:</b> Mutating tools (<font name='Courier'>write_file</font>, <font name='Courier'>edit_file</font>, <font name='Courier'>run_command</font>) set <font name='Courier'>requires_confirmation=True</font>. Before running, the CLI renders a colored unified diff via <font name='Courier'>preview_tool_diff()</font> and prompts <font name='Courier'>[y/N/a(ll)]</font>. Denials return <font name='Courier'>\"Tool execution denied by user.\"</font> cleanly into history."))
    story.append(b("<b>Dynamic Read-Only Subagents (<font name='Courier'>spawn_subagent</font>):</b> Spins up a brand-new child <font name='Courier'>Harness</font> with <font name='Courier'>READ_ONLY_TOOL_NAMES</font> ONLY (no <font name='Courier'>write_file</font>, no <font name='Courier'>run_command</font>, and <b>no <font name='Courier'>spawn_subagent</font></b> — guaranteeing zero infinite recursion). Noisy 10-file digging stays isolated in the child and returns only a concise summary to the parent."))
    story.append(Paragraph(
        "Read-only tools:  list_files · glob_files · grep_files · read_file\n"
        "Mutating tools:   write_file · edit_file · run_command   (requires_confirmation=True)\n"
        "Delegation tool:  spawn_subagent(role='researcher|reviewer|security', task='...')",
        s_code,
    ))

    # ── PAGE 3: YAML COMPILER & MULTI-STAGE ENGINE ───────────────────────────
    story.append(PageBreak())
    story.append(Paragraph("4. Declarative YAML Compiler (loam/config.py)", s_h1))
    story.append(Paragraph(
        "Instead of hard-coding Python classes per crew, Loam compiles plain YAML files into immutable dataclasses: "
        "<b>WorkflowConfig</b> → <b>AgentConfig</b> + <b>StageConfig</b> + <b>MCPServerConfig</b>. "
        "Local overrides in <font name='Courier'>.loam/&lt;name&gt;.yaml</font> automatically take precedence over built-in presets in <font name='Courier'>loam/presets/</font>.",
        s_body,
    ))
    story.append(b("<b>Model Resolution Precedence (highest → lowest):</b> <font name='Courier'>--agent-model id=m</font> → agent's <font name='Courier'>model:</font> in YAML → <font name='Courier'>--model</font> → <font name='Courier'>$LOAM_MODEL</font> / <font name='Courier'>$LITELLM_MODEL</font> → saved <font name='Courier'>~/.config/loam/config.json</font> → workflow <font name='Courier'>default_model:</font>."))
    story.append(b("<b>Workspace Modes:</b> <font name='Courier'>workspace: cwd</font> operates directly in your project repo (ideal for <font name='Courier'>moss</font> &amp; <font name='Courier'>nightshade</font>, refreshing <font name='Courier'>{git_diff}</font> between stages). <font name='Courier'>workspace: run_dir</font> creates an isolated timestamped folder <font name='Courier'>runs/YYYYMMDD_HHMMSS_&lt;wf&gt;_&lt;stem&gt;/</font> and copies input files in."))

    story.append(Paragraph("5. Multi-Stage Orchestrator &amp; Resume (loam/engine.py)", s_h1))
    story.append(Paragraph(
        "<b>WorkflowEngine.run()</b> executes stages sequentially while threading a shared template context dict (<font name='Courier'>ctx</font>) "
        "containing <font name='Courier'>{task}</font>, <font name='Courier'>{input_file}</font>, <font name='Courier'>{data_preview}</font>, "
        "<font name='Courier'>{git_diff}</font>, <font name='Courier'>{model_schema}</font>, and every prior <font name='Courier'>{stage_&lt;id&gt;}</font> output.",
        s_body,
    ))

    stage_rows = [
        [Paragraph(h, s_th) for h in ("Stage Type", "Execution Mechanics", "Best Use Case")],
        ["single", "Sends templated prompt to 1 agent. Checks required_files (auto-nudges once if missing). Optional post_hook (e.g. inject_model_json).", "Extraction, analysis, drafting, prototyping"],
        ["debate", "Bounded loop (max_rounds) alternating agent_a <-> agent_b. Stops early on stop_marker (e.g. SPEC_LOCKED / OUTLINE_LOCKED). Saves meeting_transcript.md.", "PM <-> DS discovery, Researcher <-> Skeptic diligence"],
        ["gate", "Runs deterministic non-LLM validator (shell / files_exist / html_js). On failure, loops back to on_fail.loop_to agent with exact error output up to max_retries.", "pytest test gate, Python math gate, node --check"],
        ["parallel_review", "Spins up fresh read-only reviewer harnesses (different model families). Requires APPROVED from every reviewer; otherwise sends combined critiques to fix_agent and repeats.", "Cross-model code/security/credit/legal audits"],
    ]
    st_tbl = Table(
        [stage_rows[0]] + [[Paragraph(f"<b>{r[0]}</b>", s_td), Paragraph(r[1], s_td), Paragraph(r[2], s_td)] for r in stage_rows[1:]],
        colWidths=[1.05 * inch, 4.15 * inch, 2.0 * inch],
        repeatRows=1,
    )
    st_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), TEAL),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, BG_LIGHT]),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(st_tbl)
    story.append(Spacer(1, 6))

    story.append(Paragraph("Per-Stage Checkpointing, --resume &amp; --from &lt;stage&gt;", s_h2))
    story.append(b("<b>Atomic State Writes:</b> After every passing stage, <font name='Courier'>_write_run_state()</font> writes <font name='Courier'>state.json.tmp</font> and atomically replaces <font name='Courier'>state.json</font> (recording workflow name, task, <font name='Courier'>completed_stages</font>, <font name='Courier'>stage_outputs</font>, and <font name='Courier'>ctx</font>)."))
    story.append(b("<b>Failure-Aware Resuming:</b> Unapproved <font name='Courier'>gate</font> or <font name='Courier'>parallel_review</font> stages are intentionally <i>not</i> added to <font name='Courier'>completed_stages</font>, so running <font name='Courier'>loam --resume runs/&lt;dir&gt;</font> skips all prior passing stages and immediately retries the failed stage."))
    story.append(b("<b>Targeted Replay (<font name='Courier'>--from &lt;stage&gt;</font>):</b> Truncates <font name='Courier'>completed_stages</font> to only stages strictly before <font name='Courier'>from_stage</font>—so you can freeze Stage 1–2 and re-run Stage 3 on a different model without re-paying for earlier stages."))
    story.append(b("<b>CLI Auto-Inference:</b> Passing <font name='Courier'>loam --resume runs/&lt;dir&gt;</font> without a preset name reads <font name='Courier'>state.json</font> (or falls back to <font name='Courier'>trace.jsonl</font>) to automatically load the matching workflow."))

    # ── PAGE 4: VALIDATORS, MEMORY, SKILLS & MCP ─────────────────────────────
    story.append(PageBreak())
    story.append(Paragraph("6. Deterministic Verification Gates (loam/validators.py)", s_h1))
    story.append(Paragraph(
        "The single biggest reliability gap in AI agents is letting an LLM self-certify broken output. "
        "<b>validators.py</b> provides zero-LLM, deterministic checks wired directly into <font name='Courier'>gate</font> and <font name='Courier'>parallel_review</font> stages:",
        s_body,
    ))
    story.append(b("<b><font name='Courier'>shell</font> validator:</b> Runs any shell command (e.g., <font name='Courier'>pytest</font> or <font name='Courier'>python3 validate_math.py</font>) in the workspace and passes iff <font name='Courier'>returncode == 0</font>."))
    story.append(b("<b><font name='Courier'>files_exist</font> validator:</b> Verifies every required output file exists and is non-empty."))
    story.append(b("<b><font name='Courier'>html_js</font> validator (<font name='Courier'>validate_html_js</font>):</b> Extracts every inline <font name='Courier'>&lt;script&gt;</font> block from <font name='Courier'>index.html</font>, runs <font name='Courier'>node --check</font>, and maps any JS syntax error back to the <i>exact line number in index.html</i> with a 3-line code snippet so the Designer fixes it in one shot."))
    story.append(b("<b><font name='Courier'>inject_model_json</font>:</b> Replaces <font name='Courier'>__MODEL_JSON__</font> in <font name='Courier'>index.html</font> with real <font name='Courier'>model.json</font> data (escaping <font name='Courier'>&lt;/</font> as <font name='Courier'>&lt;\\/</font> to prevent premature script-tag closure) so dashboards work offline over <font name='Courier'>file://</font>."))
    story.append(b("<b><font name='Courier'>summarize_csv</font> &amp; <font name='Courier'>summarize_model_schema</font>:</b> Stdlib-only profilers that inject real column types, missing counts, and compact JSON schemas into prompts so agents never hallucinate column names."))

    story.append(Paragraph("7. Persistent Memory &amp; Pluggable Skills (memory.py, skills.py)", s_h1))
    story.append(b("<b>Prompt Composition Order (<font name='Courier'>_compose_system_prompt</font>):</b> (1) Agent's base YAML prompt → (2) Active Skills block (default user skills + workflow skills + CLI <font name='Courier'>--skill</font> + agent skills, capped at 12,000 chars) → (3) Persistent Memory block (global <font name='Courier'>~/.config/loam/memory.md</font> + project <font name='Courier'>.loam/memory.md</font> + YAML <font name='Courier'>memory.files</font>)."))
    story.append(b("<b>Tail-Preserving Truncation:</b> When memory exceeds <font name='Courier'>MAX_MEMORY_CHARS = 8_000</font>, <font name='Courier'>load_memory()</font> slices from the <i>end</i> (snapping to a clean newline) so the newest notes are always preserved and stale oldest lines drop first."))
    story.append(b("<b>Defense Against Memory Poisoning:</b> Agents have <b>read-only</b> access to memory—only the human writes via <font name='Courier'>loam memory add</font> or <font name='Courier'>/remember</font>. Untrusted data (CSVs, PRs, web pages) cannot silently plant persistent prompt injections."))

    story.append(Paragraph("8. Zero-Dependency Stdio MCP Client (loam/mcp.py)", s_h1))
    story.append(Paragraph(
        "Connects any Model Context Protocol server (SQLite, Postgres, Snowflake, Slack, GitHub, custom Python scripts) "
        "with 3 lines of YAML under <font name='Courier'>mcp_servers:</font>—without pulling in heavy third-party MCP SDKs.",
        s_body,
    ))
    story.append(b("<b>Wire Protocol:</b> Spawns the server via <font name='Courier'>subprocess.Popen</font> over line-delimited JSON-RPC 2.0 on stdin/stdout: sends <font name='Courier'>initialize</font> → <font name='Courier'>notifications/initialized</font> → <font name='Courier'>tools/list</font>, then wraps each discovered tool as <font name='Courier'>mcp_&lt;server&gt;_&lt;tool&gt;</font> inside <font name='Courier'>ToolRegistry</font>."))
    story.append(b("<b>Per-Request Timeouts &amp; Clean Teardown:</b> A daemon reader thread pushes stdout lines into a <font name='Courier'>queue.Queue</font>, allowing <font name='Courier'>_request()</font> to enforce configurable <font name='Courier'>timeout:</font> deadlines (default 30s) cross-platform. <font name='Courier'>close()</font> terminates/kills the subprocess <i>before</i> closing pipes so hung servers never stall exit."))
    story.append(Paragraph(
        "mcp_servers:\n"
        "  sqlite:\n"
        "    command: python3\n"
        "    args: [\"mcp_sqlite_server.py\", \"sales.db\"]\n"
        "    timeout: 20\n"
        "    requires_confirmation: false",
        s_code,
    ))

    # ── PAGE 5: COMPLETE AUDITABILITY, EVALS & CHEAT SHEET ───────────────────
    story.append(PageBreak())
    story.append(Paragraph("9. Complete Auditability: trace.jsonl &amp; receipt.json", s_h1))
    story.append(Paragraph(
        "Regulated teams (legal, private credit, finance, healthcare) need a verifiable record of <i>everything</i> an agent "
        "saw, called, and produced. Every Loam run automatically emits two complementary audit artifacts:",
        s_body,
    ))
    story.append(b("<b>Append-Only Event Log (<font name='Courier'>trace.jsonl</font>):</b> Records timestamped JSON lines for <font name='Courier'>run_start</font>/<font name='Courier'>run_resume</font>, <font name='Courier'>stage_start</font>/<font name='Courier'>stage_end</font> (with <font name='Courier'>duration_ms</font>), <font name='Courier'>agent_start</font> (full prompt + <font name='Courier'>prompt_sha256</font>), <font name='Courier'>llm_call</font> (model, latency, prompt/completion/total tokens, <font name='Courier'>cost_usd</font>), <font name='Courier'>tool_call</font>, <font name='Courier'>tool_result</font> (output + <font name='Courier'>output_sha256</font>), <font name='Courier'>gate</font>, <font name='Courier'>agent_end</font> (full reply + <font name='Courier'>reply_sha256</font>), and <font name='Courier'>run_end</font>."))
    story.append(b("<b>Tamper-Evident Receipt (<font name='Courier'>receipt.json</font>):</b> Emitted right after <font name='Courier'>run_end</font> so it hashes the final <font name='Courier'>trace.jsonl</font> too! Stores <font name='Courier'>models</font>, per-agent <font name='Courier'>usage</font>, <font name='Courier'>stages</font>, <font name='Courier'>gates</font>, SHA-256 <font name='Courier'>inputs</font>, SHA-256 <font name='Courier'>outputs</font>, and a canonical self-hash <font name='Courier'>receipt_sha256</font>."))
    story.append(b("<b>Cryptographic Verification (<font name='Courier'>loam verify &lt;run_dir&gt;</font>):</b> Recomputes <font name='Courier'>receipt_sha256</font> and every output file's SHA-256 hash. Editing <i>either</i> an output artifact (e.g. <font name='Courier'>brief.md</font>) <i>or</i> <font name='Courier'>receipt.json</font> itself causes <font name='Courier'>loam verify</font> to exit <font name='Courier'>1</font> with the exact mismatch."))

    story.append(Paragraph("10. Declarative Eval Runner (loam/evals.py + evals/)", s_h1))
    story.append(Paragraph(
        "Unit tests verify Python mechanics with mocked LLMs. <b>loam eval</b> tests real workflows against seeded-bug "
        "and behavioral benchmarks defined in plain YAML, turning quality into hard numbers:",
        s_body,
    ))
    story.append(b("<b>Isolated Execution:</b> Every case runs in a fresh <font name='Courier'>TemporaryDirectory</font> with its own seeded <font name='Courier'>files:</font>, <font name='Courier'>memory:</font>, and optional <font name='Courier'>git_init: true</font>—zero cross-case contamination."))
    story.append(b("<b>8 Built-In Graders:</b> <font name='Courier'>approved</font>, <font name='Courier'>output_contains</font>, <font name='Courier'>output_not_contains</font>, <font name='Courier'>files_exist</font>, <font name='Courier'>file_contains</font>, <font name='Courier'>receipt_valid</font>, <font name='Courier'>shell</font>, and optional <font name='Courier'>rubric</font> (LLM-as-judge)."))
    story.append(b("<b>Two-Vendor Adversarial Benchmarking:</b> Run the exact same suite (<font name='Courier'>evals/adversarial_security.yaml</font>) once with a single model and once with <font name='Courier'>--agent-model reviewer=... --agent-model security=...</font> to empirically measure seeded-bug catch rate vs. USD cost."))

    story.append(Paragraph("11. End-to-End Execution Trace (10-Step Cheat Sheet)", s_h1))
    story.append(Paragraph(
        "1. loam run workflow.yaml \"task\" -y        → cli.py parses args &amp; resolves model precedence\n"
        "2. load_workflow()                        → config.py compiles YAML into WorkflowConfig\n"
        "3. _prepare_workspace() / read_run_state  → creates runs/&lt;ts&gt;_... or loads state.json on --resume\n"
        "4. load_memory() + load_skills_block()    → injects global/project memory &amp; markdown skills\n"
        "5. MCPManager.start_all()                 → spawns stdio MCP servers &amp; discovers mcp_* tools\n"
        "6. for stage in workflow.stages:          → dispatches single | debate | gate | parallel_review\n"
        "7.   Harness.send()                       → LiteLLM loop + retries + sandboxed tools + telemetry\n"
        "8.   _write_run_state(state.json)         → atomic checkpoint after every passing stage\n"
        "9. trace.log('run_end') + receipt.json    → SHA-256 hashes of inputs, outputs, trace &amp; self-hash\n"
        "10. loam logs / loam verify / loam eval   → inspect cost, prove zero tampering, score models",
        s_code,
    ))
    story.append(Spacer(1, 4))
    story.append(callout(
        "3-Sentence Pitch (Interviews &amp; Consulting)",
        "1) <b>Verification gap:</b> Single-vendor agents grade their own homework and create a human review trap; Loam wires "
        "cross-model adversarial review (GPT vs. Claude vs. Gemini) with deterministic Python/test gates.<br/>"
        "2) <b>Zero-bloat transparency:</b> The entire engine—YAML compiler, sandboxed tools, stdio MCP client, resume checkpoints, "
        "tamper-evident receipts, and eval runner—lives in ~10 small, readable Python modules you own end-to-end.<br/>"
        "3) <b>Provable auditability:</b> Every run emits a full <font name='Courier'>trace.jsonl</font>, a SHA-256 "
        "<font name='Courier'>receipt.json</font> verified by <font name='Courier'>loam verify</font>, and empirical bug-catch scorecards via <font name='Courier'>loam eval</font>.",
        bg=BG_MINT,
        border=FOREST,
    ))

    def _footer(canvas, doc_obj):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(MUTED)
        canvas.drawString(0.65 * inch, 0.36 * inch, "Loam — Nitty-Gritty Architecture & Code Study Guide  ·  github.com/Stochastics/loam")
        canvas.drawRightString(letter[0] - 0.65 * inch, 0.36 * inch, f"Page {doc_obj.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return out_path


if __name__ == "__main__":
    p = build_pdf()
    print(f"Generated {p} ({p.stat().st_size:,} bytes)")
