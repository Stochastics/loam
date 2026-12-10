from __future__ import annotations

import os
import random
import sys
import threading
import time
from typing import TextIO

SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
ANSI_COLORS = (
    "\033[38;5;114m",  # soft moss green
    "\033[38;5;150m",  # sage
    "\033[38;5;180m",  # warm loam
    "\033[38;5;110m",  # misty slate
    "\033[38;5;183m",  # foxglove lavender
    "\033[38;5;216m",  # aster peach
)
ANSI_RESET = "\033[0m"
ANSI_BOLD = "\033[1m"
ANSI_DIM = "\033[2m"
ANSI_GREEN = "\033[32m"
ANSI_RED = "\033[31m"
ANSI_CYAN = "\033[36m"
ANSI_YELLOW = "\033[33m"
ANSI_MOSS = "\033[38;5;114m"
ANSI_SAGE = "\033[38;5;108m"
ANSI_LOAM = "\033[38;5;137m"
ANSI_STONE = "\033[38;5;242m"
ANSI_MIST = "\033[38;5;152m"
ANSI_PEAK = "\033[38;5;252m"


def render_terrain_banner(
    preset: str,
    model: str,
    workspace: str,
    *,
    color: bool = True,
) -> str:
    """Render a truecolor half-block terrain banner (or clean ASCII fallback) on REPL startup."""
    c_sage = ANSI_SAGE if color else ""
    c_moss = ANSI_MOSS if color else ""
    c_stone = ANSI_STONE if color else ""
    bold = ANSI_BOLD if color else ""
    dim = ANSI_DIM if color else ""
    r = ANSI_RESET if color else ""

    if color:
        from loam.terrain_art import TERRAIN_TRUECOLOR_LINES

        art = list(TERRAIN_TRUECOLOR_LINES)
    else:
        art = [
            "            ·        ✦              ·         ",
            "                /\\               /\\           ",
            "          /\\   /  \\    /\\       /  \\   /\\     ",
            "     /\\  /  \\_/    \\__/  \\  /\\_/    \\_/  \\    ",
            "    /  \\/  ♣   ✿   ♣    ✿ \\/   ♣    ✿   ♣ \\   ",
            "   ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓ ",
        ]
    header = f"  {bold}{c_moss}loam{r} {dim}·{r} {bold}{preset}{r}   {dim}{model}{r}"
    path_line = f"  {dim}{workspace}{r}"
    hints = (
        f"  {dim}commands:{r} {c_sage}/crew{r} {dim}·{r} {c_sage}/review{r} {dim}·{r} "
        f"{c_sage}/test{r} {dim}·{r} {c_sage}/model{r} {dim}·{r} {c_sage}/tools{r} {dim}·{r} {c_sage}/help{r}"
    )
    rule = f"  {c_stone}{'─' * 58}{r}"
    return "\n".join(["", *art, "", header, path_line, rule, hints, ""])

SPINNER_PHRASES = (
    "Tending the loam...",
    "Tracing root systems...",
    "Reading between the lines...",
    "Pollinating ideas...",
    "Checking for hidden thorns...",
    "Untangling the brambles...",
    "Growing a clean diff...",
    "Auditing edge cases...",
)


def use_color(stream: TextIO = sys.stderr) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    return hasattr(stream, "isatty") and stream.isatty()


def colorize_diff(diff_text: str, *, enabled: bool = True) -> str:
    if not enabled or not diff_text:
        return diff_text
    out: list[str] = []
    for line in diff_text.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            out.append(f"{ANSI_BOLD}{line}{ANSI_RESET}")
        elif line.startswith("@@"):
            out.append(f"{ANSI_CYAN}{line}{ANSI_RESET}")
        elif line.startswith("+"):
            out.append(f"{ANSI_GREEN}{line}{ANSI_RESET}")
        elif line.startswith("-"):
            out.append(f"{ANSI_RED}{line}{ANSI_RESET}")
        else:
            out.append(line)
    return "\n".join(out)


class ThinkingSpinner:
    """Lightweight animated terminal spinner that clears itself before output streams."""

    def __init__(self, label: str = "Loam", *, stream: TextIO = sys.stderr) -> None:
        self.label = label
        self.stream = stream
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._active = False
        self._start_ts = 0.0

    def start(self) -> None:
        if self._active or not (hasattr(self.stream, "isatty") and self.stream.isatty()):
            return
        self._stop.clear()
        self._active = True
        self._start_ts = time.monotonic()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if not self._active:
            return
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
        self._thread = None
        self._active = False
        try:
            self.stream.write("\r\033[2K")
            self.stream.flush()
        except OSError:
            pass

    def _run(self) -> None:
        phrase = random.choice(SPINNER_PHRASES)
        color = random.choice(ANSI_COLORS) if use_color(self.stream) else ""
        reset = ANSI_RESET if color else ""
        idx = 0
        while not self._stop.is_set():
            elapsed = time.monotonic() - self._start_ts
            frame = SPINNER_FRAMES[idx % len(SPINNER_FRAMES)]
            try:
                self.stream.write(f"\r\033[2K{color}{frame} [{self.label}] {phrase} ({elapsed:.1f}s){reset}")
                self.stream.flush()
            except OSError:
                break
            idx += 1
            if idx % 35 == 0:
                phrase = random.choice(SPINNER_PHRASES)
                if color:
                    color = random.choice(ANSI_COLORS)
            self._stop.wait(0.1)
