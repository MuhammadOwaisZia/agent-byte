"""Level 3: the case notebook (long-term memory).

Notes live in a JSON file on disk, so they survive when the program stops.
A note is never deleted: when evidence changes, the note is marked
"retracted" with a reason, which keeps an audit trail.

Each note looks like this:
    {"id": 7, "kind": "suspect_status",
     "text": "Dr. Smith ruled out: in the Lab until 14:35",
     "source": "Steam-room camera", "confidence": 0.95,
     "status": "active", "retract_reason": null, "timestamp": "...",
     "from_tool": "check_alibi", "from_input": "Dr. Smith"}

from_tool and from_input are optional. They record which tool call a fact came
from, so the agent can skip that call next time (habit 3).
"""

from __future__ import annotations

import inspect
import json
import os
from datetime import datetime
from pathlib import Path

KINDS = ["clue", "suspect_status", "hypothesis"]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Notebook:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.notes: list[dict] = []
        if self.path.exists():
            with open(self.path, encoding="utf-8") as f:
                self.notes = json.load(f)

    def _write(self) -> None:
        """Save to disk. Write to a temp file first so a crash cannot leave half a file."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.notes, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)

    def active_notes(self) -> list[dict]:
        return [n for n in self.notes if n["status"] == "active"]

    def find_lookup(self, tool_name: str, tool_input: dict) -> dict | None:
        """Habit 3: return an active note that already holds the answer to this tool call."""
        values = {str(v).strip().lower() for v in tool_input.values()}
        for note in self.active_notes():
            if (note.get("from_tool") == tool_name
                    and str(note.get("from_input", "")).strip().lower() in values):
                return note
        return None

    # ---- the three memory tools the LLM can call ----

    def save_note(self, kind: str, text: str, source: str, confidence: float,
                  from_tool: str = "", from_input: str = "") -> dict:
        """Save a finding to the case notebook, which survives restarts.

        Call this after every important finding. kind is one of: "clue" (a
        piece of evidence), "suspect_status" (a suspect ruled in or out, and
        why) or "hypothesis" (a guess that is not yet proven, e.g. "the
        footprints point to X": use a modest confidence such as 0.4). An
        unverified report such as an anonymous tip is a "clue" whose text
        starts with "UNVERIFIED TIP:" and has a low confidence. Always give the source of the
        fact and a confidence from 0.0 to 1.0. If the fact came from a case
        tool, set from_tool to the tool's name and from_input to the main
        argument you passed, so the same lookup is not repeated later.
        """
        if kind not in KINDS:
            return {"error": f"kind must be one of {KINDS}, got {kind!r}."}
        try:
            confidence = float(confidence)
        except (TypeError, ValueError):
            return {"error": "confidence must be a number from 0.0 to 1.0."}
        if not 0.0 <= confidence <= 1.0:
            return {"error": "confidence must be between 0.0 and 1.0."}

        for note in self.active_notes():
            if note["text"].strip().lower() == text.strip().lower():
                return {"message": "Already in the notebook.", "note": note}

        note = {
            "id": max((n["id"] for n in self.notes), default=0) + 1,
            "kind": kind,
            "text": text,
            "source": source,
            "confidence": confidence,
            "status": "active",
            "retract_reason": None,
            "timestamp": _now(),
        }
        if from_tool:
            note["from_tool"] = from_tool
            note["from_input"] = from_input
        self.notes.append(note)
        self._write()
        return {"saved": note}

    def recall_notes(self, kind: str = "", keyword: str = "",
                     include_retracted: bool = False) -> dict:
        """Look up notes already in the case notebook.

        Use this BEFORE calling a case tool, to check whether the fact is
        already known, and before giving a verdict, to re-read the evidence.
        Filter by kind ("clue", "suspect_status", "hypothesis") and/or
        by a keyword found in the note's text or source. Leave both empty to
        get every active note. Retracted notes are hidden unless
        include_retracted is true.
        """
        found = self.notes if include_retracted else self.active_notes()
        if kind:
            found = [n for n in found if n["kind"] == kind]
        if keyword:
            word = keyword.lower()
            found = [n for n in found if word in n["text"].lower() or word in n["source"].lower()]
        return {"count": len(found), "notes": found}

    def retract_note(self, note_id: int, reason: str) -> dict:
        """Retract a note that newer evidence has disproved. Notes are never deleted.

        Use this when a hypothesis or fact turns out to be wrong. Give the
        note's id and the reason, naming the evidence that disproved it. The
        note stays in the file, marked "retracted", as an audit trail.
        """
        if not reason.strip():
            return {"error": "Please give a reason for the retraction."}
        for note in self.notes:
            if note["id"] == int(note_id):
                if note["status"] == "retracted":
                    return {"message": f"Note {note_id} was already retracted.", "note": note}
                note["status"] = "retracted"
                note["retract_reason"] = reason
                note["retracted_at"] = _now()
                self._write()
                return {"retracted": note}
        return {"error": f"No note with id {note_id}.",
                "active_ids": [n["id"] for n in self.active_notes()]}

    # ---- tool definitions for the LLM ----

    def tools(self) -> dict:
        return {"save_note": self.save_note, "recall_notes": self.recall_notes,
                "retract_note": self.retract_note}


def _schema(fn, properties: dict, required: list[str]) -> dict:
    return {"name": fn.__name__, "description": inspect.cleandoc(fn.__doc__),
            "input_schema": {"type": "object", "properties": properties, "required": required}}


NOTEBOOK_TOOL_SCHEMAS = [
    _schema(Notebook.save_note, {
        "kind": {"type": "string", "enum": KINDS, "description": "What sort of note this is."},
        "text": {"type": "string", "description": "The finding in one clear sentence."},
        "source": {"type": "string", "description": "Where it came from, e.g. the clue id and its source."},
        "confidence": {"type": "number", "description": "How sure you are, 0.0 to 1.0."},
        "from_tool": {"type": "string", "description": "Optional: the case tool the fact came from."},
        "from_input": {"type": "string", "description": "Optional: the main argument given to that tool."},
    }, ["kind", "text", "source", "confidence"]),
    _schema(Notebook.recall_notes, {
        "kind": {"type": "string", "description": "Optional filter: clue, suspect_status or hypothesis."},
        "keyword": {"type": "string", "description": "Optional word to look for in the notes."},
        "include_retracted": {"type": "boolean", "description": "Also show retracted notes."},
    }, []),
    _schema(Notebook.retract_note, {
        "note_id": {"type": "integer", "description": "The id of the note to retract."},
        "reason": {"type": "string", "description": "Why it is wrong, naming the new evidence."},
    }, ["note_id", "reason"]),
]
