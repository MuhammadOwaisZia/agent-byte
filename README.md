# Agent Byte: a detective agent with tools and memory

Agent Quest, Agentic AI, Assignment 01.
Student: Muhammad Owais Zia · Roll no: 68563 · Codename: **Agent Byte**

Agent Byte solves "The Case of the Vanished Samosa Tray" by itself. It reads the
evidence only through its tools, keeps a short-term conversation buffer, keeps a
long-term notebook on disk, and names the culprit with an evidence trail. Nothing
about the case is written in the code: swap `case_file.json` for another case and
it works unchanged (see `tests/case_b.json`).

- **LLM:** pick one with `LLM_PROVIDER` in `.env`: Groq (`openai/gpt-oss-120b`) or OpenRouter
  (`openrouter/free`) through the `openai` SDK, Google Gemini (`gemini-3.1-flash-lite`) through
  `google-genai`, or Claude (`claude-opus-5-5`) through `anthropic`.
  **What I used:** Levels 1–2 ran on Gemini (`gemini-3.1-flash-lite`). Levels 3–4 and Case B
  ran on Groq (`gpt-oss-120b`, backup `gpt-oss-20b`), with OpenRouter and Gemini as automatic
  backups when Groq was busy.
- **Language:** Python 3.10+
- **IDE:** VS Code

## Run it

### Step by step (Windows)

1. Install Python 3.10 or newer from python.org. During install, tick **Add python.exe to PATH**.
2. Unzip the project and open the `agent_byte` folder in VS Code (File > Open Folder).
3. Open a terminal (Terminal > New Terminal).
4. Create and activate a virtual environment: `python -m venv .venv`, then `.venv\Scripts\activate`.
5. `pip install --no-cache-dir -r requirements.txt`
6. `python -m tests.test_offline` should end with "All 15 offline tests passed" (no key needed).
7. Get a free key from one provider, e.g. Groq: https://console.groq.com/keys, **Create API Key**, copy it.
   (Or Gemini: https://aistudio.google.com/apikey, or OpenRouter: https://openrouter.ai/settings/keys.)
8. Copy `.env.example` to `.env` (`copy .env.example .env`), open `.env`, set
   `LLM_PROVIDER` (groq, gemini, openrouter or claude) and paste the key after the matching `..._API_KEY=`.
9. Solve the case:

```bash
python main.py --fresh --ask "Agent Byte, who took the samosa tray? Show your evidence." --tip
```

That one command starts a fresh notebook, solves the case, prints the Final Report,
then delivers the late anonymous tip and shows how the agent weighs it.

`.env` is in `.gitignore`, so the key is never committed; do not put it in your zip.
On macOS or Linux use `cp` instead of `copy` and `python3` instead of `python`.

**Which LLM?** A Gemini app subscription (Gemini Plus/Pro) does not include API
access, but the Gemini API has a free tier with an AI Studio key. Free tiers have
per-minute and daily limits. If the model name gives a "not found" error, pick a
current model and set `GEMINI_MODEL` (or `GROQ_FALLBACK_MODEL` for Groq's backup).
**Backups:** put every key you have in `.env`. `LLM_PROVIDER` is tried first; if it is
still busy after a short retry, the next provider that has a key takes over the same
question (order set by `LLM_BACKUPS`), and it is told which tool results were already
gathered, so nothing is repeated. To use Claude instead, set `LLM_PROVIDER=claude`
and `ANTHROPIC_API_KEY` (paid, from console.anthropic.com).

Other ways to run it:

| Command | What it does |
|---|---|
| `python main.py` | Chat with Agent Byte (type `quit` to stop). Notebook is `case_notebook.json`. |
| `python main.py --no-memory --no-notebook` | Goldfish mode: only the newest message is sent. |
| `python main.py --window 4` | Send the last 4 messages back each turn (N = 4). |
| `python main.py --fresh` | Start a new notebook. The old one is kept as a dated backup, never deleted. |
| `python main.py --case tests/case_b.json --notebook caseb.json --fresh` | Run on the surprise Case B. |
| `python main.py --log my_run --ask "..."` | Also save the run as `logs/my_run.md`. |
| `python -m tests.test_offline` | 15 offline tests (no API key needed): tools, bad input, Case B, memory window, notebook, habits, provider fallback. |
| `python evidence_board.py --start 13:00 --end 13:30` | Draw the evidence board (side quest). |

## Produce the evidence logs

```bash
python checkpoints.py list      # which steps are done
python checkpoints.py level1    # then level2, level3_restart, level3_herring, level4, caseb
python checkpoints.py all       # every step that is not done yet
```

Finished steps are skipped, so if a provider is busy and a step stops, wait a few
minutes and run the same command again. `--redo` runs a finished step again.
Each step runs `main.py` as a separate process and writes a Markdown log to `logs/`
and notebook snapshots to `evidence/`:

| Checkpoint | Files |
|---|---|
| Level 1, tool vs no tool | `logs/level1_cipher_with_tool.md` ("What does the secret note say?" → `search_clue` then `decode_message`), `logs/level1_no_tool_needed.md` ("What is a Caesar cipher?" → 0 tool calls) |
| Level 2, Goldfish Test | `logs/level2_goldfish_before.md` (no memory), `logs/level2_memory_N2.md`, `logs/level2_memory_N4_after.md` |
| Level 3, Restart Test | `logs/level3_restart_run1.md`, `logs/level3_restart_run2.md` ("Where did we leave off?" answered from the notebook) |
| Level 3, red herring | `logs/level3_herring_part1.md`, `logs/level3_herring_part2.md`, `evidence/case_notebook_before_retraction.json`, `evidence/case_notebook_after_retraction.json` |
| Level 4, accusation + tip | `logs/level4_final_report_and_tip.md`, `evidence/case_notebook_final.json` |
| Boss room, Case B | `logs/caseb_final_report.md` |

The runs use a real LLM, so each run's wording differs. I read every log and checked
that the agent reached its verdict through tool calls.

## Project layout

```
main.py                 command line: chat, --ask, --tip, --no-memory, --window, --case, --fresh
agent_byte/tools.py     Level 1: search_clue, decode_message, check_alibi, travel_time (+ add_minutes, compare_times)
agent_byte/llm.py       the LLM: GeminiLLM, OpenAIStyleLLM (Groq, OpenRouter) and ClaudeLLM, all with
                        the same start/send/add_tool_results methods, plus retries and provider fallback
agent_byte/agent.py     the agent loop (think, act, observe, remember), short-term memory, system prompt
agent_byte/notebook.py  Level 3: case_notebook.json with save_note, recall_notes, retract_note
agent_byte/transcript.py  readable logs on screen and in logs/
checkpoints.py          runs every checkpoint and saves the evidence
evidence_board.py       side quest: timeline chart of the suspects against the crime window
tests/test_offline.py   offline tests with a fake LLM
tests/case_b.json       a second case, to prove nothing is hard-coded
design/design_card.pdf  the one-page Agent Design Card (HTML source next to it)
```

## How it works

**The loop** (`agent_byte/agent.py`, `AgentByte.ask`): the question, the last N
messages and the active notes go to the LLM together with the tool list. If the LLM
asks for tools, Python runs them and sends the results back; this repeats until
it answers without a tool call (there is a cap on tool calls per turn, and an exact
repeat of a call in the same turn returns the earlier result). The question and the
final answer are then added to the short-term buffer.

**Level 1, tools.** Each tool is a plain function with type hints. Its docstring is
sent as the tool description, so it says what the tool does and when to use it.
Every tool opens `case_file.json` on each call. Bad input returns a helpful message
(an unknown suspect returns the list of valid names; an unknown keyword returns the
keywords that exist). Side quest gadget: `add_minutes` and `compare_times`, so the
LLM never does clock arithmetic itself.

**Level 2, short-term memory.** Strategy: a sliding window of the last N messages
(default N = 6, three question-answer pairs). The smallest N at which the three
questions still worked was **4**. With no memory, the agent mixed up who "he" was
(it talked about Librarian Loss) and said "I've just started digging" when asked who
we had ruled out. With N = 2, it lost the earlier turns and had to re-check suspects
with 8 tool calls. With N = 4, it knew "he" meant Prof. Pixel and answered "Who have
we ruled out so far?" from memory with 0 tool calls. I chose the last-N window
because it is simple and keeps every call small and cheap. The trade-off is that
anything older than N is forgotten unless it is saved in the notebook. I also told
the agent to answer follow-up questions from the conversation instead of starting a
new investigation, because re-checking everything hides the forgetting and wastes
tool calls. A full history would grow the cost and time of every call as the chat
gets longer, and a very long chat would eventually not fit in the model's context.

**Level 3, long-term memory.** `case_notebook.json` holds notes with `id`, `kind`
(`clue`, `suspect_status`, `hypothesis`), `text`, `source`, `confidence`,
`status` (`active` or `retracted`), `retract_reason` and `timestamp`. An anonymous
tip is saved as a `clue` whose text starts with "UNVERIFIED TIP:", at confidence 0.2
or lower. The four habits:

1. On startup (each turn) the active notes are put in the system prompt.
2. The prompt tells the agent to save a note after every important finding, with source and confidence (about 0.4 for a hunch from one medium-reliability clue, 0.9+ for a solid record).
3. A note can record which tool call it came from (`from_tool`, `from_input`). Before running a case tool, the code checks the notebook and, if a note already answers that call, returns the note instead of looking it up again.
4. `retract_note` marks a note retracted with a reason. There is no delete function.

In my red-herring run, the footprints were saved as a hypothesis pointing to
Gardener Gradient at 0.4, then retracted with a reason after the alibi check showed
the earliest arrival was 13:33, after the 13:30 window.

**Level 4, accusation.** The prompt asks for a Verdict with confidence, an
opportunity table (last confirmed place and time, travel, earliest arrival, could
do it?), the Trail of clues in order, and Doubts. Before the verdict the agent
re-reads its notebook and checks for contradictions (the critic pass side quest).
With `--tip`, the late clues in the case file are delivered after the verdict and
the agent must save, weigh and judge them. In my run it named Librarian Loss and kept
that verdict after the low-reliability anonymous tip about the Gardener.

## Trust policy

1. Machine records and sensor logs (gate scans, cameras, controller logs) are the strongest.
2. Physical evidence (crumbs, footprints, notes) comes next.
3. Named eyewitnesses come after that.
4. Anonymous tips and rumours are the weakest.

The `reliability` field of each clue is also used. A low-reliability source can add a
doubt but never overturns several high-reliability records on its own. This policy
is in the system prompt in `agent_byte/agent.py`.

## Boss room notes

- **Delete `case_notebook.json` now?** Long-term memory is gone. The agent still works
  but starts from zero and has to look everything up again; short-term memory in the
  running program is not affected.
- **Where could it hallucinate?** Inventing clues or times, doing clock maths or
  decoding in its head. The prompt says facts come only from tools, the notes keep a
  source, and clock maths and decoding are done in code.
- **What must stay the same for Case B?** The structure of the case file (the keys
  `case_title`, `scene`, `suspects`, `travel_minutes_to_scene`, `alibis`, `clues`,
  `late_clues`). The values can be anything. On Case B the agent named Nurse Neuron.

## AI assistance (disclosure)

I used Claude (Anthropic's AI assistant) to help scaffold this project: the code
structure, the first version of the tools, agent loop, notebook, tests, checkpoint
script, Design Card layout and this README, and to debug API errors (busy servers,
rate limits and model fallbacks). I set up the environment on my laptop, ran every
checkpoint myself, read the logs, chose N = 4 from my Level 2 results, and checked
that the red-herring retraction and the final verdict came from tool calls. I can
explain each part of the code.

## What I learned

1. A tool's docstring decides when the model uses it, so clear descriptions matter as much as the code.
2. Memory has to be designed: without it the agent forgot who "he" was after one turn, and a window of 4 messages was enough to fix that.
3. Retracting a note with a reason, instead of deleting it, keeps an honest record of how the investigation changed its mind.
