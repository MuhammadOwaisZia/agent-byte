"""Agent Byte: the agent loop that ties tools and memory together.

    think   -> the LLM reads the question, the recent conversation and the notebook
    act     -> it asks for a tool call (or answers straight away)
    observe -> we run the tool and hand the result back
    remember-> short-term: the conversation buffer; long-term: the case notebook

The loop is written by hand (no framework) so every step is visible.
The LLM itself (Gemini or Claude) lives in llm.py.
"""

from __future__ import annotations

import json

from . import tools as case_tools
from .llm import make_llm
from .notebook import NOTEBOOK_TOOL_SCHEMAS, Notebook
from .transcript import Transcript

MAX_STEPS = 40  # safety limit on LLM calls in one turn


def build_system_prompt(case: dict, notebook: Notebook | None) -> str:
    """Write the instructions for the LLM.

    Only the case title, the scene and the suspect names are copied from the
    case file. Clues, alibis and travel times are NOT given here: the agent
    has to fetch them with its tools.
    """
    suspects = ", ".join(case["suspects"])
    prompt = f"""You are Agent Byte, a small detective robot with a cheerful hard-boiled streak.
You speak in short, confident sentences and enjoy a detective one-liner now and then,
but accuracy always comes first: never state a fact you have not checked.

THE CASE: {case['case_title']}
Crime scene: {case['scene']}
Suspects: {suspects}

HOW YOU WORK
- You do not know the evidence yet. Get every fact from your tools; never invent clues,
  times or places. If a tool returns nothing, say so.
- Answer general-knowledge questions (for example "what is a cipher?") directly,
  without calling any tool.
- Decode secret messages with decode_message, never in your head. The clue says which cipher and shift.
- Do all clock arithmetic with add_minutes and compare_times, never in your head.
- To decide if a suspect had the opportunity: earliest arrival = confirmed_until (check_alibi)
  + walking minutes to the scene (travel_time). If the earliest arrival is AFTER the end of
  the crime window, the suspect could not have done it. Find the crime window with search_clue.
- Evidence that merely points toward someone (a footprint, a rumour) is a hypothesis, not a fact.
- Work efficiently: never repeat a tool call you already made in this conversation; reuse its result.
  Handle one suspect at a time (alibi, travel time, arrival, decision) before moving on.
- Follow-up questions ("is he still a suspect?", "what have we found so far?") are about
  THIS conversation. Answer them from the earlier messages (and your notebook, if you have one).
  Do not start a new investigation to answer them. If you cannot see what was said before,
  say plainly that you do not remember it and ask the user to remind you.

TRUST POLICY (weigh sources in this order)
1. Machine records and sensor logs (gate scans, cameras, controller logs).
2. Physical evidence (crumbs, footprints, notes).
3. Named eyewitnesses.
4. Anonymous tips and rumours.
Also use each clue's "reliability" field. A low-reliability source never overturns
several high-reliability records; it can only add a doubt.

FINAL REPORT
When asked who did it, investigate every suspect, then answer with:
- Verdict: one culprit and a confidence level (low / medium / high and a number).
- Opportunity table: Suspect | Last confirmed place and time | Travel (min) | Earliest arrival | Could do it? | Evidence (clue ids)
- Trail: the chain of clues that led to the verdict, in order.
- Doubts: what could change the verdict.
"""
    if notebook is None:
        return prompt

    prompt += """
LONG-TERM MEMORY: THE CASE NOTEBOOK
Your notebook survives restarts. Follow these habits:
1. The active notes are listed below; treat them as what you already know.
2. As soon as you finish checking something, call save_note (do not wait until the end).
   Give its source and a confidence: about 0.9-0.95 for a fact from a high-reliability record,
   about 0.4 for a hypothesis based on one medium-reliability clue, 0.2 or less for an unverified tip.
   When a clue only POINTS TOWARD a suspect (traces, soil, a rumour), save two notes: the clue
   itself (kind "clue") and a separate hypothesis naming the suspect (kind "hypothesis", about 0.4).
   Save an anonymous tip as kind "clue", text starting "UNVERIFIED TIP:", confidence 0.2 or less.
   Save each ruled-out or still-possible suspect as kind "suspect_status".
   When the note comes from a case tool, fill in from_tool and from_input.
3. Before calling a case tool, check the notes below (or call recall_notes). If the fact
   is already known, use the note and do not look it up again.
4. Never delete. When new evidence disproves a note, call retract_note with the id and a
   reason that names the new evidence. Then save the corrected fact.
Before a Final Report, call recall_notes once and check your verdict against every
active note (the critic pass). Say if you found a contradiction and how you resolved it.
"""
    active = notebook.active_notes()
    if active:
        lines = [f"#{n['id']} [{n['kind']}, conf {n['confidence']}] {n['text']} (source: {n['source']})"
                 for n in active]
        prompt += "\nACTIVE NOTES (loaded from case_notebook.json at startup):\n" + "\n".join(lines) + "\n"
    else:
        prompt += "\nACTIVE NOTES: none yet. This is a fresh investigation.\n"
    return prompt


class AgentByte:
    def __init__(self, llm=None, *, memory: bool = True, window: int = 6,
                 notebook: Notebook | None = None, transcript: Transcript | None = None):
        self.llm = llm or make_llm()   # Gemini or Claude, chosen in .env (see llm.py)

        self.memory = memory        # False = Goldfish mode: only the newest message is sent
        self.window = window        # N: how many past messages to send back each turn
        self.history: list[dict] = []   # short-term memory (the goldfish pad), lives in RAM

        self.notebook = notebook    # long-term memory, lives on disk (None = Level 1/2 mode)
        self.log = transcript or Transcript(None)

        self.tool_functions = dict(case_tools.CASE_TOOLS)
        self.tool_schemas = list(case_tools.CASE_TOOL_SCHEMAS)
        if notebook is not None:
            self.tool_functions.update(notebook.tools())
            self.tool_schemas += NOTEBOOK_TOOL_SCHEMAS

        self.tool_calls_this_turn = 0
        self.turn_cache: dict[str, dict] = {}

    # ---- short-term memory ----

    def recent_history(self) -> list[dict]:
        """The last N messages of the conversation (the sliding window)."""
        if not self.memory or self.window <= 0:
            return []
        recent = self.history[-self.window:]
        # The API wants the conversation to start with a user message.
        while recent and recent[0]["role"] != "user":
            recent = recent[1:]
        return recent

    # ---- one tool call ----

    def run_tool(self, name: str, tool_input: dict) -> str:
        self.log.tool_call(name, tool_input)

        # Habit 3: if the notebook already holds this fact, do not look it up again.
        if self.notebook is not None and name in case_tools.CASE_TOOLS:
            known = self.notebook.find_lookup(name, tool_input)
            if known:
                result = {"already_in_notebook": known,
                          "message": "This fact is already in the notebook; no lookup needed."}
                self.log.tool_result(name, result, skipped=True)
                return json.dumps(result)

        # Same case-tool call twice in one turn? Reuse the first answer instead of running it again.
        key = name + json.dumps(tool_input, sort_keys=True)
        if name in case_tools.CASE_TOOLS and key in self.turn_cache:
            result = {"already_called": True, "result": self.turn_cache[key],
                      "message": "You already made this exact call in this turn. Use this result and move on."}
            self.log.tool_result(name, result, skipped=True)
            return json.dumps(result, ensure_ascii=False)

        fn = self.tool_functions.get(name)
        if fn is None:
            result = {"error": f"Unknown tool {name!r}. Tools: {sorted(self.tool_functions)}"}
        else:
            try:
                result = fn(**tool_input)
            except TypeError as err:  # wrong or missing arguments
                result = {"error": f"Bad arguments for {name}: {err}"}
            self.tool_calls_this_turn += 1
        if name in case_tools.CASE_TOOLS:
            self.turn_cache[key] = result
        self.log.tool_result(name, result)
        return json.dumps(result, ensure_ascii=False, separators=(",", ":"))  # compact = fewer tokens

    # ---- the agent loop ----

    def ask(self, question: str) -> str:
        self.log.user(question)
        self.tool_calls_this_turn = 0
        self.turn_cache = {}   # case-tool results already fetched in this turn

        case = case_tools.load_case()
        system = build_system_prompt(case, self.notebook)   # habit 1: notes loaded into context
        messages = self.recent_history() + [{"role": "user", "content": question}]

        # THINK: give the LLM its instructions, the tool list and the conversation so far.
        self.llm.start(system, self.tool_schemas, messages)
        nudged = False
        for _ in range(MAX_STEPS):
            reply = self.llm.send()
            answer = reply.text
            if not reply.tool_calls and not answer and not nudged:
                # Some free models stop with an empty answer. Ask once for the written answer.
                nudged = True
                self.llm.add_user_text("Please write your full answer to my question now, "
                                       "using the tool results you already have.")
                continue
            if not reply.tool_calls:
                break  # no more tools wanted: this is the final answer

            # ACT + OBSERVE: run every tool the LLM asked for and hand back the results.
            results = [(call, self.run_tool(call.name, call.args)) for call in reply.tool_calls]
            self.llm.add_tool_results(results)
        else:
            answer = (answer + "\n\n" if answer else "") + (
                "(Stopped: hit the safety limit of tool calls in one turn. "
                "Ask again and I will continue from my notes.)")

        # REMEMBER: keep the question and the final answer in the goldfish pad.
        self.history.append({"role": "user", "content": question})
        self.history.append({"role": "assistant", "content": answer})
        self.log.agent(answer, self.tool_calls_this_turn)
        return answer
