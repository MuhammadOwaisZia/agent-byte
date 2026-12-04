"""The LLM "brain" behind Agent Byte. Pick one in .env:

    LLM_PROVIDER=gemini      -> Google Gemini (free tier key from aistudio.google.com)
    LLM_PROVIDER=groq        -> Groq (free key from console.groq.com)
    LLM_PROVIDER=openrouter  -> OpenRouter (free models, key from openrouter.ai)
    LLM_PROVIDER=claude      -> Anthropic Claude (key from console.anthropic.com)

Groq and OpenRouter speak the same "OpenAI-style" API, so one class (OpenAIStyleLLM)
serves both; only the web address, key and model differ.

All classes offer the same three methods, so the agent loop does not care which one it uses:

    start(system, tools, messages)  begin one turn: instructions, tool list, conversation so far
    send()                          ask the model; returns a Reply (text + any tool calls)
    add_tool_results(results)       hand the tool outputs back before the next send()

Tools are described once, in Claude's format (name, description, input_schema),
and GeminiLLM and OpenAIStyleLLM convert them.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field


class LLMError(Exception):
    """The LLM could not answer: still busy after every retry, or a setup problem (key, model name)."""


@dataclass
class ToolCall:
    id: str | None  # Claude, Groq and OpenRouter always send an id; Gemini may not
    name: str
    args: dict


@dataclass
class Reply:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)


class Busy(Exception):
    """A temporary failure (server busy, rate limit, timeout) that is worth retrying."""


class ModelMissing(Exception):
    """The provider says this model name does not exist (404)."""


def call_with_retries(llm, request_once):
    """Run request_once(model) until it works, switching between the main and fallback model.

    Order: main, fallback, then wait and try both again, with longer waits each round.
    request_once must raise Busy for temporary failures (any other error stops at once).
    If the fallback answers, it becomes the main model for the rest of the run.
    """
    models = [llm.model] + ([llm.fallback_model] if llm.fallback_model not in ("", llm.model) else [])
    last_error = None
    for wait in [0] + llm.wait_seconds:
        if wait:
            print(f"  [{llm.label}] {last_error}. Waiting {wait}s, then trying again...", flush=True)
            time.sleep(wait)
        for model in list(models):
            try:
                response = request_once(model)
            except Busy as err:
                last_error = f"{model}: {err}"
                continue
            except ModelMissing as err:
                if len(models) == 1:
                    raise LLMError(f"{llm.label}: {err}. Fix the model name in .env.") from err
                print(f"  [{llm.label}] {err}; using only {[m for m in models if m != model][0]}", flush=True)
                models.remove(model)
                llm.model, llm.fallback_model = models[0], ""
                break   # start the round again with the remaining model
            if model != llm.model:
                print(f"  [{llm.label}] {llm.model} is busy, switched to {model}", flush=True)
                llm.model, llm.fallback_model = model, llm.model
            return response
    raise LLMError(f"{llm.label} is still busy or rate-limited ({last_error}). "
                   "Wait a few minutes and run the command again.")


class ClaudeLLM:
    def __init__(self, client=None, model: str | None = None, effort: str | None = None):
        if client is None:
            import anthropic
            client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
        self.client = client
        self.model = model or os.getenv("CLAUDE_MODEL", "claude-opus-5-5")
        self.effort = effort or os.getenv("CLAUDE_EFFORT", "medium")

    def start(self, system: str, tools: list[dict], messages: list[dict]) -> None:
        self.system, self.tools, self.messages = system, tools, list(messages)

    def send(self) -> Reply:
        response = self.client.messages.create(
            model=self.model,
            max_tokens=16000,
            system=self.system,
            tools=self.tools,
            messages=self.messages,
            output_config={"effort": self.effort},
        )
        text = "\n".join(b.text for b in response.content if b.type == "text").strip()
        if response.stop_reason == "refusal":
            return Reply(text or "(The model declined to answer this request.)")
        # Keep the full reply (including tool requests) so the next call sees it.
        self.messages.append({"role": "assistant", "content": response.content})
        calls = [ToolCall(b.id, b.name, b.input) for b in response.content if b.type == "tool_use"]
        return Reply(text, calls)

    def add_user_text(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def add_tool_results(self, results: list[tuple[ToolCall, str]]) -> None:
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": call.id, "content": output}
            for call, output in results
        ]})


class GeminiLLM:
    def __init__(self, client=None, model: str | None = None):
        from google import genai
        from google.genai import types
        self.types = types
        if client is None:
            # Give up on a request after GEMINI_TIMEOUT_SECONDS instead of waiting forever,
            # and switch off the SDK's own retries: _generate() below does the retrying.
            timeout_ms = int(float(os.getenv("GEMINI_TIMEOUT_SECONDS", "90")) * 1000)
            client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"), http_options=types.HttpOptions(
                timeout=timeout_ms, retry_options=types.HttpRetryOptions(attempts=1)))
        self.client = client
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
        # A second free model to switch to if the first one stays overloaded.
        self.fallback_model = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.1-flash-lite")
        self.wait_seconds = [5, 15, 30]   # pauses between retry rounds (backoff)
        self.label = "gemini"

    def start(self, system: str, tools: list[dict], messages: list[dict]) -> None:
        t = self.types
        declarations = [t.FunctionDeclaration(name=tool["name"], description=tool["description"],
                                              parameters_json_schema=tool["input_schema"])
                        for tool in tools]
        self.config = t.GenerateContentConfig(
            system_instruction=system,
            tools=[t.Tool(function_declarations=declarations)],
            # We run the tools ourselves in the agent loop, so switch off the SDK's auto-calling.
            automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True),
        )
        # Gemini calls the assistant role "model".
        self.contents = [t.Content(role="model" if m["role"] == "assistant" else "user",
                                   parts=[t.Part(text=m["content"])])
                         for m in messages]

    def _generate(self):
        """Call Gemini, retrying when it is busy (see call_with_retries)."""
        from google.genai import errors

        def request_once(model):
            try:
                return self.client.models.generate_content(
                    model=model, contents=self.contents, config=self.config)
            except errors.APIError as err:
                if err.code in (429, 500, 503, 504):
                    raise Busy(f"{err.code} {err.status}") from err
                if err.code == 404:
                    raise ModelMissing(f"model {model!r} not found") from err
                # A setup mistake (bad key, wrong model name): retrying will not help.
                raise LLMError(f"Gemini error {err.code} {err.status}: {err.message}. "
                               "Check GEMINI_API_KEY and GEMINI_MODEL in .env.") from err
            except Exception as err:
                if "timeout" in type(err).__name__.lower():
                    raise Busy("no answer before the timeout") from err
                raise

        return call_with_retries(self, request_once)

    def send(self) -> Reply:
        response = self._generate()
        if not response.candidates or response.candidates[0].content is None:
            return Reply("(The model returned no answer. Try again.)")
        content = response.candidates[0].content
        self.contents.append(content)  # keep the reply as-is (it carries Gemini's thought signatures)
        text = "\n".join(p.text for p in content.parts or [] if p.text and not p.thought).strip()
        calls = [ToolCall(c.id, c.name, dict(c.args or {})) for c in response.function_calls or []]
        return Reply(text, calls)

    def add_user_text(self, text: str) -> None:
        self.contents.append(self.types.Content(role="user", parts=[self.types.Part(text=text)]))

    def add_tool_results(self, results: list[tuple[ToolCall, str]]) -> None:
        t = self.types
        parts = [t.Part.from_function_response(name=call.name, response={"result": output},
                                               id=call.id)
                 for call, output in results]
        self.contents.append(t.Content(role="user", parts=parts))


# Settings for the providers that use the OpenAI-style API.
OPENAI_STYLE_PROVIDERS = {
    "groq": {"base_url": "https://api.groq.com/openai/v1", "key": "GROQ_API_KEY",
             "model": ("GROQ_MODEL", "openai/gpt-oss-120b"),
             "fallback": ("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b")},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "key": "OPENROUTER_API_KEY",
                   "model": ("OPENROUTER_MODEL", "openrouter/free"),
                   "fallback": ("OPENROUTER_FALLBACK_MODEL", "")},
}


class OpenAIStyleLLM:
    def __init__(self, provider: str, client=None):
        settings = OPENAI_STYLE_PROVIDERS[provider]
        self.provider = provider
        if client is None:
            import openai
            timeout = float(os.getenv("LLM_TIMEOUT_SECONDS", "90"))
            # max_retries=0: _generate() below does the retrying, so we can see it happen.
            client = openai.OpenAI(base_url=settings["base_url"], api_key=os.getenv(settings["key"]),
                                   timeout=timeout, max_retries=0)
        self.client = client
        self.model = os.getenv(*settings["model"])
        self.fallback_model = os.getenv(*settings["fallback"])
        self.wait_seconds = [5, 15, 30]
        self.label = provider

    def start(self, system: str, tools: list[dict], messages: list[dict]) -> None:
        self.tools = [{"type": "function", "function": {
            "name": tool["name"], "description": tool["description"], "parameters": tool["input_schema"]}}
            for tool in tools]
        # In this API the system prompt is simply the first message.
        self.messages = [{"role": "system", "content": system}] + list(messages)

    def _generate(self):
        """Call the API, retrying when it is busy (see call_with_retries)."""
        import openai

        def request_once(model):
            try:
                return self.client.chat.completions.create(
                    model=model, messages=self.messages, tools=self.tools)
            except (openai.RateLimitError, openai.InternalServerError) as err:
                raise Busy(f"{err.status_code} busy or rate-limited") from err
            except (openai.APITimeoutError, openai.APIConnectionError) as err:
                raise Busy("no answer before the timeout") from err
            except openai.NotFoundError as err:
                raise ModelMissing(f"model {model!r} not found") from err
            except openai.BadRequestError as err:
                # Groq answers 400 when the model wrote a broken tool call. Asking again usually works.
                if "failed_generation" in str(err) or "tool_use_failed" in str(err):
                    raise Busy("the model wrote a broken tool call") from err
                raise LLMError(f"{self.provider} error 400: {err.message}") from err
            except openai.APIStatusError as err:
                # A setup mistake (bad key, wrong model name): retrying will not help.
                raise LLMError(f"{self.provider} error {err.status_code}: {err.message}. "
                               "Check the key and model in .env.") from err

        return call_with_retries(self, request_once)

    def send(self) -> Reply:
        response = self._generate()
        if not response.choices:
            return Reply("(The model returned no answer. Try again.)")
        message = response.choices[0].message
        calls = []
        for call in message.tool_calls or []:
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}  # the tool will then report the missing arguments
            calls.append(ToolCall(call.id, call.function.name, args))
        # Keep the reply (including tool requests) so the next call sees it.
        self.messages.append({
            "role": "assistant",
            "content": message.content or "",
            **({"tool_calls": [{"id": c.id, "type": "function",
                                "function": {"name": c.function.name, "arguments": c.function.arguments}}
                               for c in message.tool_calls]} if message.tool_calls else {}),
        })
        return Reply((message.content or "").strip(), calls)

    def add_user_text(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def add_tool_results(self, results: list[tuple[ToolCall, str]]) -> None:
        for call, output in results:
            self.messages.append({"role": "tool", "tool_call_id": call.id, "content": output})


class FallbackLLM:
    """Several providers in a row. If one gives up (still busy after its retries), the next takes over.

    The new provider starts the turn again, but it is told which tool results were already
    gathered, so no work is lost and no tool is run twice.
    """

    def __init__(self, llms: list):
        self.llms = llms
        self.index = 0

    @property
    def current(self):
        return self.llms[self.index]

    def start(self, system: str, tools: list[dict], messages: list[dict]) -> None:
        self.system, self.tools, self.messages = system, tools, messages
        self.done: list[tuple[ToolCall, str]] = []   # tool results gathered in this turn
        self.current.start(system, tools, messages)

    def _messages_with_progress(self) -> list[dict]:
        if not self.done:
            return self.messages
        lines = [f"- {call.name}({json.dumps(call.args)}) -> {output[:400]}" for call, output in self.done]
        last = self.messages[-1]
        note = "\n\n(Tool results already gathered in this turn; do not repeat these calls:\n" + "\n".join(lines) + ")"
        return self.messages[:-1] + [{"role": last["role"], "content": last["content"] + note}]

    def send(self) -> Reply:
        while True:
            try:
                return self.current.send()
            except LLMError as err:
                if self.index + 1 >= len(self.llms):
                    raise
                old = self.current.label
                self.index += 1
                print(f"  [switch] {old} gave up ({str(err).split('. ')[0]}), "
                      f"handing over to {self.current.label}", flush=True)
                self.current.start(self.system, self.tools, self._messages_with_progress())

    def add_user_text(self, text: str) -> None:
        self.current.add_user_text(text)

    def add_tool_results(self, results: list[tuple[ToolCall, str]]) -> None:
        self.done += results
        self.current.add_tool_results(results)


PROVIDER_KEYS = {"groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY",
                 "gemini": "GEMINI_API_KEY", "claude": "ANTHROPIC_API_KEY"}


def make_one(provider: str):
    if provider == "gemini":
        return GeminiLLM()
    if provider in OPENAI_STYLE_PROVIDERS:
        return OpenAIStyleLLM(provider)
    if provider == "claude":
        llm = ClaudeLLM()
        llm.label = "claude"
        return llm
    raise SystemExit(f"Unknown provider {provider!r}. Use gemini, groq, openrouter or claude.")


def make_llm():
    """Build the LLM from .env.

    LLM_PROVIDER is tried first. Every other provider with a key in .env becomes a backup,
    in the order of LLM_BACKUPS (default: groq, openrouter, gemini, claude).
    """
    first = os.getenv("LLM_PROVIDER", "").strip().lower()
    order = [p.strip().lower() for p in os.getenv("LLM_BACKUPS", "groq,openrouter,gemini,claude").split(",")]
    providers = ([first] if first else []) + [p for p in order if p and p != first]
    providers = [p for p in providers if os.getenv(PROVIDER_KEYS.get(p, ""), "")]
    if first and first not in providers:
        raise SystemExit(f"LLM_PROVIDER is {first} but {PROVIDER_KEYS.get(first, 'its key')} is missing from .env.")
    if not providers:
        return ClaudeLLM()   # no keys at all: main.py prints a friendly message on the first call
    llms = [make_one(p) for p in providers]
    if len(llms) == 1:
        return llms[0]
    for llm in llms[:-1]:
        llm.wait_seconds = [5]   # with backups waiting, give up sooner and hand over
    print(f"LLM: {' -> '.join(providers)} (the next one takes over if one is busy)", flush=True)
    return FallbackLLM(llms)
