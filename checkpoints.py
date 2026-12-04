"""Produce the evidence logs for every checkpoint in the assignment.

    python checkpoints.py list         # show the steps and which ones are done
    python checkpoints.py level1       # run one step (makes real LLM calls)
    python checkpoints.py all          # run every step that is not done yet
    python checkpoints.py level2 --redo   # run a step again even if it is done

A step counts as done when all its logs in logs/ end with "Run finished".
Finished steps are skipped, so after a "busy" error you just run the same
command again and it carries on where it stopped.

Each run is a separate `python main.py ...` process, exactly as you would type
it yourself, so the restart test really does start a brand-new program.
Logs go to logs/, notebook snapshots go to evidence/.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOGS = HERE / "logs"
EVIDENCE = HERE / "evidence"


class StepFailed(Exception):
    pass


def finished(log_name: str) -> bool:
    log = LOGS / f"{log_name}.md"
    return log.exists() and "Run finished" in log.read_text(encoding="utf-8")


def run(log_name: str, *args: str) -> None:
    command = [sys.executable, str(HERE / "main.py"), "--log", log_name, *args]
    print("\n$ python main.py --log " + log_name + " "
          + " ".join(f'"{a}"' if " " in a else a for a in args), flush=True)
    if subprocess.run(command, cwd=HERE).returncode != 0:
        raise StepFailed(log_name)


def snapshot(notebook: Path, name: str) -> None:
    EVIDENCE.mkdir(exist_ok=True)
    shutil.copy(notebook, EVIDENCE / name)
    print(f"Saved notebook snapshot: evidence/{name}")


# ---- the steps: (logs the step writes, function that runs it) ----

def level1() -> None:
    # The agent must find the shift by searching, then decode with the tool.
    if not finished("level1_cipher_with_tool"):
        run("level1_cipher_with_tool", "--no-notebook", "--ask", "What does the secret note say?")
    # A general question: the right move is to answer without any tool.
    if not finished("level1_no_tool_needed"):
        run("level1_no_tool_needed", "--no-notebook", "--ask", "What is a Caesar cipher?")


GOLDFISH = ["Check Prof. Pixel's alibi.", "So, is he still a suspect?", "Who have we ruled out so far?"]


def level2() -> None:
    questions = [arg for q in GOLDFISH for arg in ("--ask", q)]
    for log_name, memory_args in [("level2_goldfish_before", ["--no-memory"]),
                                  ("level2_memory_N2", ["--window", "2"]),
                                  ("level2_memory_N4_after", ["--window", "4"])]:
        if not finished(log_name):
            run(log_name, "--no-notebook", *memory_args, *questions)


def level3_restart() -> None:
    # The Restart Test: two separate processes share one notebook file.
    notebook = str(EVIDENCE / "restart_notebook.json")
    run("level3_restart_run1", "--notebook", notebook, "--fresh",
        "--ask", "Start investigating. Check the alibis and travel times and rule out "
                 "at least three suspects. Save what you learn.")
    run("level3_restart_run2", "--notebook", notebook, "--ask", "Where did we leave off?")


def level3_herring() -> None:
    # The red herring: a hypothesis is saved, then retracted when stronger evidence arrives.
    notebook = EVIDENCE / "herring_notebook.json"
    run("level3_herring_part1", "--notebook", str(notebook), "--fresh",
        "--ask", "Search for footprints evidence. Who might it point to? Save that as a hypothesis.")
    snapshot(notebook, "case_notebook_before_retraction.json")
    run("level3_herring_part2", "--notebook", str(notebook),
        "--ask", "Now check the alibi and any records for the person the footprints pointed to. "
                 "If the evidence has changed, retract the hypothesis with a reason.")
    snapshot(notebook, "case_notebook_after_retraction.json")


def level4() -> None:
    notebook = EVIDENCE / "final_notebook.json"
    run("level4_final_report_and_tip", "--notebook", str(notebook), "--fresh", "--tip",
        "--ask", "Agent Byte, who took the samosa tray? Show your evidence.")
    snapshot(notebook, "case_notebook_final.json")


def caseb() -> None:
    run("caseb_final_report", "--case", str(HERE / "tests" / "case_b.json"),
        "--notebook", str(EVIDENCE / "caseb_notebook.json"), "--fresh", "--tip",
        "--ask", "Agent Byte, who did it? Show your evidence.")


# Steps whose runs depend on each other (restart, herring) are redone as a whole
# if any of their logs is missing, so the notebook story stays consistent.
STEPS = {
    "level1": (["level1_cipher_with_tool", "level1_no_tool_needed"], level1),
    "level2": (["level2_goldfish_before", "level2_memory_N2", "level2_memory_N4_after"], level2),
    "level3_restart": (["level3_restart_run1", "level3_restart_run2"], level3_restart),
    "level3_herring": (["level3_herring_part1", "level3_herring_part2"], level3_herring),
    "level4": (["level4_final_report_and_tip"], level4),
    "caseb": (["caseb_final_report"], caseb),
}


def main() -> int:
    args = [a for a in sys.argv[1:] if a != "--redo"]
    redo = "--redo" in sys.argv
    wanted = args or ["list"]

    if wanted == ["list"]:
        for name, (logs, _) in STEPS.items():
            status = "done" if all(finished(log) for log in logs) else "to do"
            print(f"{name:16} {status}")
        print("\nRun one step with: python checkpoints.py <step>   (or 'all')")
        return 0

    names = list(STEPS) if wanted == ["all"] else wanted
    for name in names:
        if name not in STEPS:
            print(f"Unknown step {name!r}. Choose from: list, all, {', '.join(STEPS)}")
            return 1
        logs, step = STEPS[name]
        if redo:
            for log in logs:
                (LOGS / f"{log}.md").unlink(missing_ok=True)
        if all(finished(log) for log in logs):
            print(f"\n=== {name}: already done, skipping (use --redo to run it again) ===")
            continue
        print(f"\n=== {name} ===")
        try:
            step()
        except StepFailed as failed:
            print(f"\nStep {name} stopped during {failed}. Finished steps are kept. "
                  f"Wait a few minutes, then run: python checkpoints.py {name}")
            return 1
    print("\nAll requested steps are done. See logs/ and evidence/.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
