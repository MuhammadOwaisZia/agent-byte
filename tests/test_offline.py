"""Offline tests: no API key and no internet needed.

Run with:  python -m tests.test_offline     (or: pytest tests)

The tools and the notebook are tested directly. The agent loop is tested with
a fake LLM that replays scripted replies, so we can check what the loop sends
and does without paying for real calls.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from agent_byte import tools
from agent_byte.agent import AgentByte, build_system_prompt
from agent_byte.llm import ClaudeLLM
from agent_byte.notebook import Notebook
from agent_byte.transcript import Transcript

ROOT = Path(__file__).resolve().parent.parent
CASE_A = ROOT / "case_file.json"
CASE_B = ROOT / "tests" / "case_b.json"


# ---------------- a fake LLM ----------------

def text(t):
    return SimpleNamespace(type="text", text=t)


def tool_use(name, **args):
    return SimpleNamespace(type="tool_use", id=f"call_{name}", name=name, input=args)


class FakeClient:
    """Pretends to be anthropic.Anthropic(). Replays replies and remembers each request."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.messages = self   # so client.messages.create(...) works

    def create(self, **request):
        self.requests.append(json.loads(json.dumps(request, default=lambda o: o.__dict__)))
        content = self.replies.pop(0)
        stop = "tool_use" if any(b.type == "tool_use" for b in content) else "end_turn"
        return SimpleNamespace(content=content, stop_reason=stop)


def quiet():
    return Transcript(None, echo=False)


# ---------------- Level 1: tools ----------------

def test_tools_case_a():
    tools.set_case_file(CASE_A)
    note = tools.search_clue("CIPHER")["matches"][0]
    assert "shift 3" in note["text"]
    secret = note["text"].split(": ")[-1]
    assert tools.decode_message(secret, 3)["decoded"] == "CRUMBS LEAD TO A QUIET PLACE"
    assert tools.check_alibi("librarian loss")["confirmed_until"] == "13:10"
    assert tools.travel_time("Library")["minutes_on_foot"] == 8
    assert tools.add_minutes("13:10", 8)["result"] == "13:18"
    assert "before" in tools.compare_times("13:18", "13:30")["answer"]


def test_bad_input_is_friendly():
    tools.set_case_file(CASE_A)
    assert "valid_suspects" in tools.check_alibi("Sherlock")
    assert "valid_places" in tools.travel_time("Moon")
    assert tools.search_clue("unicorn")["matches"] == []
    assert "error" in tools.decode_message("ABC", "three")
    assert "error" in tools.add_minutes("1pm", 5)


def test_tools_work_on_case_b_unchanged():
    tools.set_case_file(CASE_B)
    try:
        clue = tools.search_clue("cipher")["matches"][0]
        assert "shift 5" in clue["text"]
        assert tools.decode_message("HMJHP", 5)["decoded"] == "CHECK"
        assert tools.check_alibi("nurse")["place"] == "Clinic"
        assert tools.travel_time("Clinic")["minutes_on_foot"] == 6
        prompt = build_system_prompt(tools.load_case(), None)
        assert "Nurse Neuron" in prompt and "Prof. Pixel" not in prompt
    finally:
        tools.set_case_file(CASE_A)


def test_case_facts_are_not_in_the_code():
    """Hard rule: no suspect names, places or clue text written in the source code."""
    case = json.loads(CASE_A.read_text())
    source = "".join(p.read_text() for p in (ROOT / "agent_byte").glob("*.py"))
    source += (ROOT / "main.py").read_text()
    for name in case["suspects"] + list(case["travel_minutes_to_scene"]) + [case["scene"]]:
        assert name not in source, f"{name!r} is hard-coded"


# ---------------- Level 2: short-term memory ----------------

def test_goldfish_sends_only_the_newest_message():
    tools.set_case_file(CASE_A)
    client = FakeClient([[text("A1")], [text("A2")]])
    agent = AgentByte(ClaudeLLM(client), memory=False, transcript=quiet())
    agent.ask("Q1")
    agent.ask("Q2")
    assert [m["content"] for m in client.requests[1]["messages"]] == ["Q2"]


def test_memory_sends_the_last_n_messages():
    tools.set_case_file(CASE_A)
    client = FakeClient([[text("A1")], [text("A2")], [text("A3")]])
    agent = AgentByte(ClaudeLLM(client), memory=True, window=2, transcript=quiet())
    for q in ["Q1", "Q2", "Q3"]:
        agent.ask(q)
    sent = [m["content"] for m in client.requests[2]["messages"]]
    assert sent == ["Q2", "A2", "Q3"]


def test_tool_loop_runs_tools_and_returns_answer():
    tools.set_case_file(CASE_A)
    client = FakeClient([
        [tool_use("check_alibi", suspect="Prof. Pixel")],
        [text("He was in class until 13:45.")],
    ])
    agent = AgentByte(ClaudeLLM(client), memory=True, transcript=quiet())
    assert "13:45" in agent.ask("Check Prof. Pixel's alibi.")
    tool_result = client.requests[1]["messages"][-1]["content"][0]
    assert tool_result["type"] == "tool_result" and "Lecture Hall B" in tool_result["content"]


def test_gemini_backend_runs_the_same_loop():
    from google.genai import types
    from agent_byte.llm import GeminiLLM

    def reply(*parts):
        return types.GenerateContentResponse(candidates=[types.Candidate(
            content=types.Content(role="model", parts=list(parts)))])

    class FakeGemini:
        def __init__(self):
            self.replies = [
                reply(types.Part(function_call=types.FunctionCall(
                    name="travel_time", args={"place": "Library"}))),
                reply(types.Part(text="Eight minutes on foot.")),
            ]
            self.requests = []
            self.models = self

        def generate_content(self, model, contents, config):
            self.requests.append(list(contents))
            return self.replies.pop(0)

    tools.set_case_file(CASE_A)
    fake = FakeGemini()
    agent = AgentByte(GeminiLLM(client=fake, model="test"), transcript=quiet())
    assert agent.ask("How far is the library?") == "Eight minutes on foot."
    sent_back = fake.requests[1][-1].parts[0].function_response
    assert sent_back.name == "travel_time" and "8" in sent_back.response["result"]


def test_gemini_busy_retries_then_falls_back():
    from google.genai import errors, types
    from agent_byte.llm import GeminiLLM

    class BusyThenOk:
        def __init__(self):
            self.models_tried = []
            self.models = self

        def generate_content(self, model, contents, config):
            self.models_tried.append(model)
            if model == "main":
                raise errors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE",
                                                         "message": "busy"}})
            return types.GenerateContentResponse(candidates=[types.Candidate(
                content=types.Content(role="model", parts=[types.Part(text="ok")]))])

    tools.set_case_file(CASE_A)
    fake = BusyThenOk()
    llm = GeminiLLM(client=fake, model="main")
    llm.fallback_model, llm.wait_seconds = "backup", [0, 0]
    agent = AgentByte(llm, transcript=quiet())
    assert agent.ask("hi") == "ok"
    assert fake.models_tried == ["main", "backup"] and llm.model == "backup"


def test_groq_openrouter_backend_runs_the_same_loop():
    from agent_byte.llm import OpenAIStyleLLM

    def reply(content=None, calls=None):
        tool_calls = [SimpleNamespace(id=f"call_{i}", function=SimpleNamespace(name=n, arguments=json.dumps(a)))
                      for i, (n, a) in enumerate(calls or [])]
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content=content, tool_calls=tool_calls or None))])

    class FakeOpenAI:
        def __init__(self):
            self.replies = [reply(calls=[("check_alibi", {"suspect": "Janitor Epoch"})]),
                            reply("Hall C until 13:30.")]
            self.requests = []
            self.chat = SimpleNamespace(completions=self)

        def create(self, **request):
            self.requests.append(json.loads(json.dumps(request)))
            return self.replies.pop(0)

    tools.set_case_file(CASE_A)
    fake = FakeOpenAI()
    agent = AgentByte(OpenAIStyleLLM("groq", client=fake), transcript=quiet())
    assert agent.ask("Where was the janitor?") == "Hall C until 13:30."
    last = fake.requests[1]["messages"]
    assert last[0]["role"] == "system" and last[-1]["role"] == "tool" and "Hall C" in last[-1]["content"]


def test_missing_backup_model_is_skipped():
    from agent_byte.llm import Busy, ModelMissing, call_with_retries

    tried = []

    def request_once(model):
        tried.append(model)
        if model == "backup":
            raise ModelMissing("model 'backup' not found")
        if len(tried) == 1:
            raise Busy("429")
        return "answer"

    llm = SimpleNamespace(model="main", fallback_model="backup", wait_seconds=[0, 0], label="test")
    assert call_with_retries(llm, request_once) == "answer"
    assert tried == ["main", "backup", "main"] and llm.fallback_model == ""


def test_next_provider_takes_over_without_losing_work():
    from agent_byte.llm import FallbackLLM, LLMError, Reply, ToolCall

    class Scripted:
        def __init__(self, label, replies):
            self.label, self.replies, self.started_with = label, list(replies), None

        def start(self, system, tools, messages):
            self.started_with = messages

        def send(self):
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

        def add_tool_results(self, results):
            pass

    tools.set_case_file(CASE_A)
    first = Scripted("groq", [Reply("", [ToolCall("1", "travel_time", {"place": "Garden"})]),
                              LLMError("groq is still busy")])
    second = Scripted("openrouter", [Reply("Five minutes.")])
    agent = AgentByte(FallbackLLM([first, second]), transcript=quiet())
    assert agent.ask("How far is the garden?") == "Five minutes."
    handed_over = second.started_with[-1]["content"]
    assert "already gathered" in handed_over and "travel_time" in handed_over and "5" in handed_over


def test_empty_answer_gets_one_nudge():
    tools.set_case_file(CASE_A)
    client = FakeClient([[text("")], [text("Here is my answer.")]])
    agent = AgentByte(ClaudeLLM(client), transcript=quiet())
    assert agent.ask("Who did it?") == "Here is my answer."
    assert "write your full answer" in client.requests[1]["messages"][-1]["content"]


# ---------------- Level 3: notebook ----------------

def test_notebook_save_recall_retract_and_persist():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "nb.json"
        nb = Notebook(path)
        hyp = nb.save_note("hypothesis", "Muddy prints point to the gardener", "C2", 0.4)["saved"]
        nb.save_note("suspect_status", "Chef ruled out", "C6", 0.95,
                     from_tool="check_alibi", from_input="Chef Tensor")
        assert "error" in nb.save_note("guess", "x", "y", 0.5)
        assert "error" in nb.save_note("clue", "x", "y", 7)
        assert "message" in nb.save_note("clue", "chef ruled out", "dup", 0.9)  # no duplicates

        nb.retract_note(hyp["id"], "Sprinkler log keeps the gardener away until 13:28")
        again = Notebook(path)  # a brand-new process reading the same file
        assert len(again.notes) == 2  # nothing deleted
        assert again.notes[0]["status"] == "retracted" and again.notes[0]["retract_reason"]
        assert again.recall_notes(kind="hypothesis")["count"] == 0
        assert again.recall_notes(kind="hypothesis", include_retracted=True)["count"] == 1
        assert again.find_lookup("check_alibi", {"suspect": "chef tensor"}) is not None


def test_known_fact_is_not_looked_up_again():
    tools.set_case_file(CASE_A)
    with tempfile.TemporaryDirectory() as tmp:
        nb = Notebook(Path(tmp) / "nb.json")
        nb.save_note("suspect_status", "Chef ruled out", "C6", 0.95,
                     from_tool="check_alibi", from_input="Chef Tensor")
        client = FakeClient([[tool_use("check_alibi", suspect="Chef Tensor")], [text("Known.")]])
        agent = AgentByte(ClaudeLLM(client), notebook=nb, transcript=quiet())
        agent.ask("Where was the chef?")
        assert agent.tool_calls_this_turn == 0
        assert "already_in_notebook" in client.requests[1]["messages"][-1]["content"][0]["content"]
        assert "Chef ruled out" in client.requests[0]["system"]  # habit 1: notes loaded


if __name__ == "__main__":
    tests = [f for name, f in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print(f"PASS  {test.__name__}")
    print(f"\nAll {len(tests)} offline tests passed.")
