"""Readable run logs: printed to the screen and saved as Markdown in logs/."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path


class Transcript:
    def __init__(self, path: str | Path | None, title: str = "Agent Byte run", settings: str = "",
                 echo: bool = True):
        self.path = Path(path) if path else None
        self.echo = echo  # False = do not print (used by the offline tests)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            started = datetime.now().isoformat(timespec="seconds")
            header = f"# {title}\n\nStarted: {started}  \nSettings: {settings}\n"
            self.path.write_text(header, encoding="utf-8")

    def _write(self, screen: str, markdown: str) -> None:
        if self.echo:
            print(screen, flush=True)
        if self.path:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(markdown + "\n")

    def note(self, text: str) -> None:
        self._write(f"\n--- {text} ---", f"\n> {text}\n")

    def user(self, text: str) -> None:
        self._write(f"\nYOU: {text}", f"\n## You\n\n{text}\n")

    def tool_call(self, name: str, args: dict) -> None:
        shown = ", ".join(f"{k}={v!r}" for k, v in args.items())
        self._write(f"  [tool] {name}({shown})", f"- **Tool call:** `{name}({shown})`")

    def tool_result(self, name: str, result: dict, skipped: bool = False) -> None:
        text = json.dumps(result, ensure_ascii=False)
        label = "Answered from notebook" if skipped else "Result"
        short = text if len(text) < 400 else text[:400] + " ..."
        self._write(f"  [{label.lower()}] {short}", f"  - {label}: `{text}`")

    def agent(self, text: str, tool_calls: int) -> None:
        self._write(f"\nAGENT BYTE ({tool_calls} tool calls):\n{text}",
                    f"\n## Agent Byte ({tool_calls} tool calls)\n\n{text}\n")
