"""Memory: facts about the user that Waji keeps and uses in every task.

"My manager is Sam Lee", "I fly window seat", "sign emails with Best, Sam":
the user says "remember that ..." (or "yaad rakho ...") or runs
`waji memory add`, and the fact reaches the planner prompt of every later
task, in every app, until it is removed. Facts are the user's own words, kept
in one owner-only JSON file in the data folder (~/.waji/memory.json). They are
capped so they cannot crowd the prompt, and like per-app notes they never
change the safety rules: the gate, confirmations and modes do not read them.

Turn it off with `memory = false` in the config or WAJI_MEMORY=0.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import app_notes as _notes  # the same lock and atomic-replace helpers

FILE_NAME = "memory.json"
MAX_FACTS = 100
MAX_CHARS = 300  # per fact
# The newest facts that fit this many characters go into the prompt.
MAX_PROMPT_CHARS = 6000

SAVED = "Saved to memory"


class MemoryStoreError(ValueError):
    """A fact the store refuses, or a file it will not overwrite."""


def fact_key(text: str) -> str:
    """How facts are compared: case, extra spaces and a final full stop do not matter."""
    return " ".join(str(text).split()).rstrip(" .!").casefold()


def _check_fact(text: str) -> str:
    if not isinstance(text, str):
        raise MemoryStoreError("fact is empty")
    text = " ".join(text.split())  # one line: newlines become spaces
    if not text:
        raise MemoryStoreError("fact is empty")
    if not text.isprintable():
        raise MemoryStoreError("a fact is one line of plain text")
    if len(text) > MAX_CHARS:
        raise MemoryStoreError(f"a fact is at most {MAX_CHARS} characters")
    return text


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Memory:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser()

    @classmethod
    def in_data_dir(cls, data_dir: str | Path) -> Memory:
        return cls(Path(data_dir).expanduser() / FILE_NAME)

    # ------------------------------------------------------------------ read
    def _read(self) -> tuple[list[dict], int]:
        """(facts, next id); raises MemoryStoreError when the file is unreadable."""
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return [], 1
        except (OSError, ValueError) as exc:
            raise MemoryStoreError(f"cannot read {self.path}: {exc}") from exc
        facts = raw.get("facts") if isinstance(raw, dict) else None
        if not isinstance(facts, list):
            raise MemoryStoreError(f"cannot read {self.path}: no facts list")
        version = raw.get("version", 1)
        if type(version) is not int or version != 1:
            raise MemoryStoreError(f"cannot read {self.path}: unsupported memory version")
        # The file can be edited by hand: keep only what the caps allow.
        out, seen, ids = [], set(), set()
        for fact in facts:
            if len(out) >= MAX_FACTS or not isinstance(fact, dict):
                continue
            fid = fact.get("id")
            try:
                text = _check_fact(fact.get("text"))
            except MemoryStoreError:
                continue
            if type(fid) is not int or fid < 1 or fid in ids or fact_key(text) in seen:
                continue
            created = fact.get("created")
            out.append({"id": fid, "text": text, "created": created if isinstance(created, str) else ""})
            ids.add(fid)
            seen.add(fact_key(text))
        next_id = raw.get("next_id")
        floor = max(ids, default=0) + 1
        return out, next_id if type(next_id) is int and next_id >= floor else floor

    def all(self) -> list[dict]:
        """Every fact, oldest first: {"id", "text", "created"}."""
        return self._read()[0]

    def for_prompt(self) -> list[str]:
        """The facts for the planner prompt, oldest first, newest kept when
        they do not all fit MAX_PROMPT_CHARS. Never raises: a broken file
        means no memory, not a failed task."""
        try:
            facts = self._read()[0]
        except MemoryStoreError:
            return []
        kept, used = [], 0
        for fact in reversed(facts):
            used += len(fact["text"]) + 3
            if used > MAX_PROMPT_CHARS:
                break
            kept.append(fact["text"])
        return kept[::-1]

    # ----------------------------------------------------------------- write
    @contextmanager
    def _locked(self):
        """One writer at a time, exactly like per-app notes (app_notes.py):
        flock on macOS and Linux, msvcrt.locking on Windows."""
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path.with_name(self.path.name + ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if _notes.fcntl is not None:
                _notes.fcntl.flock(fd, _notes.fcntl.LOCK_EX)
                yield
            elif _notes.msvcrt is not None:
                try:
                    _notes._lock_windows(fd)
                except _notes.AppNotesError:
                    raise MemoryStoreError("another program kept the memory locked; try again") from None
                try:
                    yield
                finally:
                    os.lseek(fd, 0, os.SEEK_SET)
                    _notes.msvcrt.locking(fd, _notes.msvcrt.LK_UNLCK, 1)
            else:
                yield
        finally:
            os.close(fd)

    def _write(self, facts: list[dict], next_id: int) -> None:
        """Replace the file atomically. Call with the lock held."""
        if not facts:
            self._unlink()
            return
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:  # mkstemp makes it 0600
                json.dump({"version": 1, "next_id": next_id, "facts": facts}, fh, ensure_ascii=False, indent=2)
            _notes._while_shared(lambda: os.replace(tmp, self.path))
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def _unlink(self) -> None:
        try:
            _notes._while_shared(self.path.unlink)
        except FileNotFoundError:
            pass

    def add(self, text: str) -> tuple[dict, bool]:
        """Keep one fact; returns (the fact, True when it is new). A fact
        already kept (case aside) is not added twice: (the kept one, False)."""
        text = _check_fact(text)
        with self._locked():
            facts, next_id = self._read()
            for fact in facts:
                if fact_key(fact["text"]) == fact_key(text):
                    return fact, False
            if len(facts) >= MAX_FACTS:
                raise MemoryStoreError(f"memory holds at most {MAX_FACTS} facts; remove some first")
            fact = {"id": next_id, "text": text, "created": _now()}
            facts.append(fact)
            self._write(facts, next_id + 1)
        return fact, True

    def remove(self, fid: int | str) -> dict | None:
        """Forget the fact with this id; returns it, or None when there is none."""
        try:
            fid = int(str(fid).strip().lstrip("#"))
        except ValueError:
            return None
        with self._locked():
            facts, next_id = self._read()
            gone = next((f for f in facts if f["id"] == fid), None)
            if gone is not None:
                facts.remove(gone)
                self._write(facts, next_id)
        return gone

    def forget(self, query: str) -> list[dict]:
        """The facts that match `query`: an exact match (case aside) first,
        else every fact that contains it. Exactly one match is removed;
        several are returned and none is removed (the caller says so)."""
        key = fact_key(query)
        if not key:
            return []
        with self._locked():
            facts, next_id = self._read()
            found = [f for f in facts if fact_key(f["text"]) == key] or [f for f in facts if key in fact_key(f["text"])]
            if len(found) == 1:
                facts.remove(found[0])
                self._write(facts, next_id)
        return found

    def clear(self) -> None:
        """Delete the memory file (every fact)."""
        with self._locked():
            self._unlink()


# ------------------------------------------------------- voice and text hook
_LEAD = r"^\s*(?:(?:please|hey\s+waji|ok(?:ay)?\s+waji|waji)[,\s]+)*"
_REMEMBER = re.compile(
    _LEAD
    + r"(?:remember(?:\s+that\b|\s*:)|"
    + r"yaad\s+rakh(?:o|na|ein|en|iye|ie)(?:\s+(?:ke|ki|keh|kay)\b|\s*:)?)"
    + r"[\s,:]*(?P<fact>.+?)\s*$",
    re.I | re.S,
)
# Roman Urdu also puts the verb last: "mera manager Sam hai, yaad rakho".
_REMEMBER_LAST = re.compile(
    r"^\s*(?P<fact>.+?)[\s,.;:-]+(?:yaad\s+rakh(?:o|na|ein|en|iye|ie)|یاد\s+رکھ(?:و|نا|یں|ئیے))[\s.!]*$",
    re.I | re.S,
)
_REMEMBER_URDU = re.compile(r"^\s*یاد\s+رکھ(?:و|نا|یں|ئیے)(?:\s+(?:کہ|کے))?[\s،,:]*(?P<fact>.+?)\s*$", re.S)
_FORGET = re.compile(
    _LEAD + r"(?:forget(?:\s+that\b|\s*:)|bhool\s+jao(?:\s+(?:ke|ki|keh|kay)\b|\s*:)?)[\s,:]*(?P<fact>.+?)\s*$",
    re.I | re.S,
)
_FORGET_LAST = re.compile(r"^\s*(?P<fact>.+?)[\s,.;:-]+bhool\s+jao[\s.!]*$", re.I | re.S)


def parse(text: str) -> tuple[str, str] | None:
    """("remember", fact) or ("forget", text) when `text` asks for that, else
    None. Only the phrasings in _REMEMBER and _FORGET: "remember to buy milk"
    stays a task for the model."""
    if not isinstance(text, str):
        return None
    for verb, patterns in (
        ("forget", (_FORGET, _FORGET_LAST)),
        ("remember", (_REMEMBER, _REMEMBER_URDU, _REMEMBER_LAST)),
    ):
        for rx in patterns:
            if m := rx.match(text):
                fact = m.group("fact").strip().strip("\"'“”").strip()
                if fact:
                    return verb, fact
    return None


def handle(text: str, store: Memory | None, enabled: bool = True) -> str | None:
    """What to say when `text` is a remember or forget request, after doing
    it; None when it is not one (the task goes to the model as usual)."""
    asked = parse(text)
    if asked is None:
        return None
    verb, fact = asked
    if not enabled or store is None:
        return "Memory is off, so nothing was saved or forgotten (turn it on with memory = true in the config)."
    try:
        if verb == "remember":
            _, new = store.add(fact)
            return SAVED if new else "Already in memory"
        found = store.forget(fact)
    except MemoryStoreError as exc:
        return f"Memory: {exc}"
    if not found:
        return "Nothing in memory matches that."
    if len(found) > 1:
        return (
            f"{len(found)} facts in memory match that, so nothing was forgotten. "
            "Say more of the fact, or remove it by id with: waji memory list"
        )
    return f"Forgotten: {found[0]['text']}"
