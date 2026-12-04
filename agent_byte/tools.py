"""Level 1: Agent Byte's gadget belt.

Every tool is a plain Python function. Each one opens the case file and reads
what it needs, so nothing about the case (suspects, places, times, clues) is
written in this code. Swap in another case file and the tools still work.

The docstring of each tool is sent to the LLM as the tool's description, so
the docstrings are written for the LLM: what the tool does, and when to use it.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

# The case file the tools read. main.py can point this at another file
# (for example the surprise Case B) with set_case_file().
CASE_FILE = Path(__file__).resolve().parent.parent / "case_file.json"


def set_case_file(path: str | Path) -> None:
    """Point every tool at a different case file."""
    global CASE_FILE
    CASE_FILE = Path(path).resolve()


def load_case() -> dict:
    """Read the case file from disk. Called on every tool call, so edits show up at once."""
    with open(CASE_FILE, encoding="utf-8") as f:
        return json.load(f)


def _find_name(name: str, valid_names: list[str]) -> str | None:
    """Match a name the LLM typed against the real names, ignoring case.

    An exact match wins. Otherwise a unique partial match is accepted, so
    "smith" finds "Dr. Smith". Returns None when there is no single match.
    """
    wanted = name.strip().lower()
    for real in valid_names:
        if real.lower() == wanted:
            return real
    partial = [real for real in valid_names if wanted and wanted in real.lower()]
    return partial[0] if len(partial) == 1 else None


def _to_minutes(hhmm: str) -> int:
    """Turn "13:05" into 785 minutes after midnight."""
    hours, minutes = hhmm.strip().split(":")
    return int(hours) * 60 + int(minutes)


# --------------------------------------------------------------------------
# The four required tools
# --------------------------------------------------------------------------

def search_clue(keyword: str) -> dict:
    """Search the case evidence for clues that mention a keyword.

    Use this to discover evidence: what was found at the scene, what logs and
    cameras recorded, and when the crime happened. Pass ONE short word: a type
    of evidence (for example "camera" or "message"), a person's name or a place. The keyword
    is matched, ignoring upper and lower case, against each clue's keyword list
    and its text. Returns every matching clue with its id, text, source and
    reliability. If nothing matches, it returns the list of keywords that do
    exist, so you can try again.
    """
    case = load_case()
    word = keyword.strip().lower()
    if not word:
        return {"error": "Please give a keyword to search for."}

    matches = []
    for clue in case["clues"]:
        in_keywords = any(word in k.lower() for k in clue["keywords"])
        in_text = word in clue["text"].lower()
        if in_keywords or in_text:
            matches.append({
                "id": clue["id"],
                "text": clue["text"],
                "source": clue["source"],
                "reliability": clue["reliability"],
            })

    if matches:
        return {"keyword": keyword, "matches": matches}

    known = sorted({k for clue in case["clues"] for k in clue["keywords"]})
    return {
        "keyword": keyword,
        "matches": [],
        "message": f"Nothing found for '{keyword}'. Keywords that exist: {', '.join(known)}",
    }


def decode_message(text: str, shift: int) -> dict:
    """Decode a Caesar-cipher message by shifting each letter back by `shift`.

    Use this whenever a clue contains an encoded or secret message, instead of
    decoding it in your head: letter-by-letter decoding is easy to get wrong.
    Find the shift in the clue itself (search for it first). Letters are
    shifted back through the alphabet (with shift 3, D becomes A); spaces,
    digits and punctuation are kept as they are.
    """
    try:
        shift = int(shift)
    except (TypeError, ValueError):
        return {"error": f"shift must be a whole number, got {shift!r}."}

    decoded = []
    for ch in text:
        if ch.isalpha() and ch.isascii():
            base = ord("A") if ch.isupper() else ord("a")
            decoded.append(chr((ord(ch) - base - shift) % 26 + base))
        else:
            decoded.append(ch)
    return {"cipher_text": text, "shift": shift, "decoded": "".join(decoded)}


def check_alibi(suspect: str) -> dict:
    """Return where a suspect was confirmed to be, from when until when, and the source.

    Use this when you need to know whether a suspect could have reached the
    crime scene. `confirmed_until` is the LAST time the suspect is known to
    have been at `place`; combine it with travel_time(place) to get the
    earliest time they could have arrived at the scene. Valid names come from
    the case file; if the name is unknown, the valid names are returned.
    """
    case = load_case()
    name = _find_name(suspect, list(case["alibis"]))
    if name is None:
        return {
            "error": f"No alibi record for '{suspect}'.",
            "valid_suspects": list(case["alibis"]),
        }
    record = case["alibis"][name]
    return {
        "suspect": name,
        "place": record["place"],
        "confirmed_from": record["confirmed_from"],
        "confirmed_until": record["confirmed_until"],
        "source": record["source"],
    }


def travel_time(place: str) -> dict:
    """Return how many minutes it takes to walk from a place to the crime scene.

    Use this together with check_alibi: a suspect's earliest arrival at the
    scene is their confirmed_until time plus this travel time. Pass a place
    name exactly as check_alibi returned it. If the place is unknown, the
    valid places are returned.
    """
    case = load_case()
    table = case["travel_minutes_to_scene"]
    name = _find_name(place, list(table))
    if name is None:
        return {"error": f"No travel time for '{place}'.", "valid_places": list(table)}
    return {"place": name, "scene": case["scene"], "minutes_on_foot": table[name]}


# --------------------------------------------------------------------------
# Side quest: a gadget of my own
# --------------------------------------------------------------------------

def add_minutes(time: str, minutes: int) -> dict:
    """Add minutes to a clock time in HH:MM (24-hour) format and return the new time.

    Use this for ALL clock arithmetic, for example confirmed_until + travel
    minutes = earliest arrival. Do not add times in your head.
    """
    try:
        total = _to_minutes(time) + int(minutes)
    except (ValueError, AttributeError):
        return {"error": f"Use time as 'HH:MM' and minutes as a whole number, got {time!r} and {minutes!r}."}
    result = f"{(total // 60) % 24:02d}:{total % 60:02d}"
    return {"start": time, "minutes_added": int(minutes), "result": result}


def compare_times(first: str, second: str) -> dict:
    """Say whether the first HH:MM time is before, equal to, or after the second.

    Use this to decide, for example, whether a suspect's earliest arrival at
    the scene is before or after the end of the crime window.
    """
    try:
        a, b = _to_minutes(first), _to_minutes(second)
    except (ValueError, AttributeError):
        return {"error": f"Both times must look like 'HH:MM', got {first!r} and {second!r}."}
    relation = "before" if a < b else "after" if a > b else "equal to"
    return {"first": first, "second": second, "answer": f"{first} is {relation} {second}",
            "difference_minutes": a - b}


# --------------------------------------------------------------------------
# Registering the tools with the LLM
# --------------------------------------------------------------------------

# Argument descriptions for each tool. The tool's purpose comes from its docstring.
CASE_TOOL_ARGS = {
    search_clue: {
        "keyword": {"type": "string", "description": "One short word to search for, e.g. 'camera', a name or a place."},
    },
    decode_message: {
        "text": {"type": "string", "description": "The encoded text, copied exactly from the clue."},
        "shift": {"type": "integer", "description": "How many letters each letter was shifted by (stated in the clue)."},
    },
    check_alibi: {
        "suspect": {"type": "string", "description": "The suspect's name as it appears in the case file."},
    },
    travel_time: {
        "place": {"type": "string", "description": "A place name, as returned by check_alibi."},
    },
    add_minutes: {
        "time": {"type": "string", "description": "A clock time in 24-hour HH:MM format, e.g. '13:10'."},
        "minutes": {"type": "integer", "description": "Minutes to add (can be negative)."},
    },
    compare_times: {
        "first": {"type": "string", "description": "A time in HH:MM format."},
        "second": {"type": "string", "description": "Another time in HH:MM format."},
    },
}


def make_schema(fn, args: dict) -> dict:
    """Build the tool definition the Claude API expects from a function and its argument descriptions."""
    return {
        "name": fn.__name__,
        "description": inspect.cleandoc(fn.__doc__),
        "input_schema": {
            "type": "object",
            "properties": args,
            "required": list(args),
        },
    }


CASE_TOOLS = {fn.__name__: fn for fn in CASE_TOOL_ARGS}
CASE_TOOL_SCHEMAS = [make_schema(fn, args) for fn, args in CASE_TOOL_ARGS.items()]
