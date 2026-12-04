"""Run Agent Byte.

Examples
    python main.py                                   # chat with Agent Byte (type 'quit' to stop)
    python main.py --fresh --ask "Agent Byte, who did it? Show your evidence." --tip
    python main.py --no-memory --no-notebook --ask "What is a Caesar cipher?"
    python main.py --case tests/case_b.json --notebook case_b_notebook.json --fresh
"""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from agent_byte import tools
from agent_byte.agent import AgentByte
from agent_byte.llm import LLMError
from agent_byte.notebook import Notebook
from agent_byte.transcript import Transcript

HERE = Path(__file__).resolve().parent


def late_clue_message(case: dict) -> str | None:
    """Build the message that delivers the late clues from the case file (the plot twist)."""
    late = case.get("late_clues", [])
    if not late:
        return None
    lines = [f"[{c['id']}] {c['text']} (source: {c['source']}, reliability: {c['reliability']})" for c in late]
    return ("LATE CLUE just arrived:\n" + "\n".join(lines) + "\n"
            "Save it in the notebook as a clue starting 'UNVERIFIED TIP:' with low confidence. Compare it with the "
            "evidence already on file, weigh each source with your trust policy, and say whether "
            "your verdict stays or changes, and why.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Agent Byte, the detective agent.")
    parser.add_argument("--ask", action="append", default=[],
                        help="A question to ask. Repeat for several questions in one run.")
    parser.add_argument("--case", default=str(HERE / "case_file.json"), help="Path to the case file.")
    parser.add_argument("--notebook", default=str(HERE / "case_notebook.json"), help="Path to the notebook.")
    parser.add_argument("--fresh", action="store_true",
                        help="Start a new notebook. The old one is kept as a dated backup, never deleted.")
    parser.add_argument("--no-notebook", action="store_true", help="Run without long-term memory (Levels 1-2).")
    parser.add_argument("--no-memory", action="store_true",
                        help="Goldfish mode: send only the newest message to the LLM.")
    parser.add_argument("--window", type=int, default=6, help="N: past messages sent back each turn.")
    parser.add_argument("--tip", action="store_true", help="After the questions, deliver the late clues.")
    parser.add_argument("--log", help="Name for the Markdown log in logs/ (e.g. level1_tool).")
    args = parser.parse_args()

    load_dotenv(HERE / ".env")
    tools.set_case_file(args.case)
    case = tools.load_case()

    notebook = None
    if not args.no_notebook:
        path = Path(args.notebook)
        if args.fresh and path.exists():
            backup = path.with_name(f"{path.stem}.{datetime.now():%Y%m%d-%H%M%S}.bak.json")
            shutil.move(path, backup)
            print(f"Old notebook kept as {backup.name}")
        notebook = Notebook(path)

    memory = "off (goldfish)" if args.no_memory else f"last {args.window} messages"
    settings = (f"case={Path(args.case).name}, short-term memory={memory}, "
                f"notebook={'off' if notebook is None else Path(args.notebook).name}")
    log_path = HERE / "logs" / f"{args.log}.md" if args.log else None
    transcript = Transcript(log_path, title=case["case_title"], settings=settings)

    agent = AgentByte(memory=not args.no_memory, window=args.window,
                      notebook=notebook, transcript=transcript)
    if notebook is not None:
        transcript.note(f"Notebook loaded: {len(notebook.active_notes())} active notes, "
                        f"{len(notebook.notes) - len(notebook.active_notes())} retracted")

    try:
        run_session(agent, args, case, transcript)
    except TypeError as err:
        if "authentication" not in str(err):
            raise
        sys.exit("No Claude API key found. Copy .env.example to .env and fill in a key (see README).")
    except LLMError as err:
        sys.exit(f"\nStopped: {err}")

    if log_path:
        transcript.note("Run finished")   # checkpoints.py looks for this line to skip finished steps
        print(f"\nLog saved to {log_path.relative_to(HERE)}")
    return 0


def run_session(agent: AgentByte, args: argparse.Namespace, case: dict, transcript: Transcript) -> None:
    """Ask the questions given with --ask (or chat), then deliver the late clues if --tip."""
    if args.ask:
        for question in args.ask:
            agent.ask(question)
    elif not args.tip:
        print(f"Agent Byte is on the case: {case['case_title']}. Type 'quit' to stop.")
        while True:
            try:
                question = input("\nYOU> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if question.lower() in {"quit", "exit"}:
                break
            if question:
                agent.ask(question)

    if args.tip:
        message = late_clue_message(case)
        if message:
            transcript.note("Plot twist: a late clue arrives")
            agent.ask(message)
        else:
            print("This case file has no late clues.")


if __name__ == "__main__":
    sys.exit(main())
