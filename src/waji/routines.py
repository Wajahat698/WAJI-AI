"""Routines: named, multi-step tasks you run by name.

`waji routine add morning "open my calendar" "check my inbox"` stores the
steps in <data_dir>/routines.json. `waji routine run morning` runs each step
in order as `python -m waji run --text <step>`: a dry run unless --live is
given. Steps may contain {placeholders}, filled with `--set name=value`.

The text "run routine morning" (or, in Roman Urdu, "routine morning chalao")
given to `waji run --text` runs the routine too, so a schedule such as
`waji schedule add "every day at 9" "run routine morning"` works as is.

Routines here are typed by the user. They are separate from the steps the app
records when it watches a task (src/waji/tasks/routines.py).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

FILE_NAME = "routines.json"
MAX_ROUTINES = 100
MAX_NAME_CHARS = 40
MAX_STEPS = 20
MAX_STEP_CHARS = 2000
MAX_DESCRIPTION_CHARS = 300
MAX_VALUE_CHARS = 500
# A step runs `waji run`, which must never start another routine: set in the
# environment of every step so a nested request is refused, not looped.
DEPTH_ENV = "WAJI_ROUTINE_DEPTH"

_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_VAR_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class RoutineError(ValueError):
    pass


def normalize_name(name: str) -> str:
    """The stored form of a routine name: lower case, words joined by "-".
    "Morning Report" and "morning_report" are both "morning-report"."""
    slug = "-".join(re.split(r"[\s_-]+", str(name).strip().lower())).strip("-")
    if not slug:
        raise RoutineError("the routine name is empty")
    if len(slug) > MAX_NAME_CHARS:
        raise RoutineError(f"the routine name is {len(slug)} characters; the limit is {MAX_NAME_CHARS}")
    if not _NAME.match(slug):
        raise RoutineError(f"routine names use letters, digits and dashes only, got {name!r}")
    return slug


def placeholders(steps: Iterable[str]) -> list[str]:
    """The {placeholder} names the steps use, in first-use order."""
    seen: dict[str, None] = {}
    for step in steps:
        for m in _PLACEHOLDER.finditer(step):
            seen.setdefault(m.group(1))
    return list(seen)


def parse_assignments(pairs: Iterable[str] | None) -> dict[str, str]:
    """`["client=Acme", "amount=500"]` as a dict. Raises RoutineError for a
    pair without "=" or with a name that cannot be a placeholder."""
    values: dict[str, str] = {}
    for pair in pairs or ():
        key, eq, value = str(pair).partition("=")
        key = key.strip()
        if not eq or not _VAR_NAME.match(key):
            raise RoutineError(f"expected name=value, got {pair!r}")
        if len(value) > MAX_VALUE_CHARS:
            raise RoutineError(f"the value of {key} is {len(value)} characters; the limit is {MAX_VALUE_CHARS}")
        values[key] = value
    return values


@dataclass
class Routine:
    name: str
    steps: list[str]
    description: str = ""
    defaults: dict[str, str] = field(default_factory=dict)
    created: str = ""

    @property
    def variables(self) -> list[str]:
        return placeholders(self.steps)

    def payload(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "steps": list(self.steps),
            "variables": self.variables,
            "defaults": dict(self.defaults),
            "created": self.created,
        }

    def fill(self, values: dict[str, str] | None = None) -> list[str]:
        """The steps with every {placeholder} filled from values, then the
        stored defaults. Raises RoutineError naming every missing one."""
        merged = {**self.defaults, **(values or {})}
        missing = [v for v in self.variables if v not in merged]
        if missing:
            flags = " ".join(f"--set {v}=..." for v in missing)
            raise RoutineError(
                f"routine {self.name} needs {'a value' if len(missing) == 1 else 'values'} for "
                f"{', '.join(missing)}: add {flags}"
            )
        out = []
        for i, step in enumerate(self.steps, 1):
            filled = _PLACEHOLDER.sub(lambda m: merged[m.group(1)], step)
            if len(filled) > MAX_STEP_CHARS:
                raise RoutineError(f"step {i} is {len(filled)} characters once filled; the limit is {MAX_STEP_CHARS}")
            if parse_routine_request(filled):
                raise RoutineError(f"step {i} asks for another routine ({filled!r}); routines cannot run routines")
            out.append(filled)
        return out


def _check_steps(steps: Iterable[str]) -> list[str]:
    clean = [" ".join(str(s).split()) for s in steps]
    clean = [s for s in clean if s]
    if not clean:
        raise RoutineError("a routine needs at least one step")
    if len(clean) > MAX_STEPS:
        raise RoutineError(f"the routine has {len(clean)} steps; the limit is {MAX_STEPS}")
    for i, step in enumerate(clean, 1):
        if len(step) > MAX_STEP_CHARS:
            raise RoutineError(f"step {i} is {len(step)} characters; the limit is {MAX_STEP_CHARS}")
        if parse_routine_request(step):
            raise RoutineError(f"step {i} asks for another routine ({step!r}); routines cannot run routines")
    return clean


def _from_entry(entry) -> Routine | None:
    """A stored entry, or None when it is malformed (skipped, never fatal)."""
    if not isinstance(entry, dict):
        return None
    try:
        name = normalize_name(entry.get("name", ""))
        steps = _check_steps(entry.get("steps") or [])
    except (RoutineError, TypeError):
        return None
    defaults = entry.get("defaults") or {}
    if not isinstance(defaults, dict):
        defaults = {}
    return Routine(
        name=name,
        steps=steps,
        description=str(entry.get("description") or ""),
        defaults={str(k): str(v) for k, v in defaults.items()},
        created=str(entry.get("created") or ""),
    )


class RoutineStore:
    """The routines in one JSON file, written atomically (temp file in the
    same folder, then os.replace) so a crash never leaves half a file."""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    @classmethod
    def in_data_dir(cls, data_dir: str | Path) -> RoutineStore:
        return cls(Path(data_dir).expanduser() / FILE_NAME)

    def all(self) -> list[Routine]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError as exc:
            raise RoutineError(f"cannot read {self.path}: {exc}") from None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RoutineError(f"{self.path} is not valid JSON ({exc}); fix or delete it") from None
        items = data.get("routines") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise RoutineError(f"{self.path} has no routines list; fix or delete it")
        return [r for r in map(_from_entry, items) if r is not None]

    def get(self, name: str) -> Routine | None:
        try:
            slug = normalize_name(name)
        except RoutineError:
            return None
        return next((r for r in self.all() if r.name == slug), None)

    def _save(self, routines: list[Routine]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:  # mkstemp makes it 0600
                items = [{k: v for k, v in r.payload().items() if k != "variables"} for r in routines]
                json.dump({"version": 1, "routines": items}, fh, indent=2, ensure_ascii=False)
                fh.write("\n")
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def add(
        self,
        name: str,
        steps: Iterable[str],
        description: str = "",
        defaults: dict[str, str] | None = None,
        replace: bool = False,
    ) -> Routine:
        slug = normalize_name(name)
        clean = _check_steps(steps)
        description = " ".join(str(description or "").split())
        if len(description) > MAX_DESCRIPTION_CHARS:
            raise RoutineError(
                f"the description is {len(description)} characters; the limit is {MAX_DESCRIPTION_CHARS}"
            )
        defaults = dict(defaults or {})
        unused = sorted(set(defaults) - set(placeholders(clean)))
        if unused:
            raise RoutineError(f"no step uses {', '.join('{' + u + '}' for u in unused)}")
        items = self.all()
        existing = [r for r in items if r.name == slug]
        if existing and not replace:
            raise RoutineError(f"a routine named {slug} already exists; add --replace to overwrite it")
        if not existing and len(items) >= MAX_ROUTINES:
            raise RoutineError(f"there are already {MAX_ROUTINES} routines; remove one first")
        routine = Routine(
            name=slug,
            steps=clean,
            description=description,
            defaults=defaults,
            created=datetime.now().replace(microsecond=0).isoformat(),
        )
        kept = [r for r in items if r.name != slug]
        self._save([*kept, routine])
        return routine

    def remove(self, name: str) -> Routine | None:
        routine = self.get(name)
        if routine is None:
            return None
        self._save([r for r in self.all() if r.name != routine.name])
        return routine


# ---------------------------------------------------------------- the spoken / typed trigger
_LEAD = r"^(?:(?:please|hey\s+waji|waji|ok(?:ay)?|can\s+you|could\s+you)[\s,]+)*"
_GO = r"(?:run|start|do|play|launch|begin)"
_URDU_GO = r"(?:chalao|chalaao|chala\s+do|chalaa\s+do|chalayen|chalaen|chalain|shuru\s+karo|start\s+karo|karo)"
_NAME_WORDS = r"(?P<name>[a-z0-9][a-z0-9 _-]{0,%d}?)" % (MAX_NAME_CHARS + 10)
# Explicit forms: the word "routine" comes before the name.
_EXPLICIT = (
    re.compile(_LEAD + _GO + r"\s+(?:the\s+|my\s+)?routine\s+(?:called\s+|named\s+)?" + _NAME_WORDS + r"$"),
    re.compile(_LEAD + r"routine\s+" + _NAME_WORDS + r"\s+" + _URDU_GO + r"$"),
)
# Natural forms: "run my morning routine", "morning routine chalao".
_SUFFIX = (
    re.compile(_LEAD + _GO + r"\s+(?:the\s+|my\s+)?" + _NAME_WORDS + r"\s+routine$"),
    re.compile(_LEAD + r"(?:mera\s+|meri\s+|apna\s+|apni\s+)?" + _NAME_WORDS + r"\s+routine\s+" + _URDU_GO + r"$"),
)
_NOT_NAMES = frozenset({"a", "an", "the", "my", "this", "that", "your", "our", "same", "whole"})


def _clean_text(text) -> str:
    t = " ".join(str(text or "").lower().split())
    return t.rstrip(" .!?").strip()


def _match(text) -> tuple[str, bool] | None:
    t = _clean_text(text)
    if not t or len(t) > 120:
        return None
    for explicit, patterns in ((True, _EXPLICIT), (False, _SUFFIX)):
        for rx in patterns:
            m = rx.match(t)
            if m:
                if m.group("name").strip() in _NOT_NAMES:
                    return None
                try:
                    return normalize_name(m.group("name")), explicit
                except RoutineError:
                    return None
    return None


def parse_routine_request(text) -> str | None:
    """The routine a task text asks for, or None. "run routine morning",
    "please start the routine called morning report", "run my morning
    routine", "routine morning chalao" and "morning routine chalao" all ask
    for one (the name comes back normalized: "morning-report")."""
    found = _match(text)
    return found[0] if found else None


# ---------------------------------------------------------------- running
def step_command(task: str, live: bool = False, config: str | None = None) -> list[str]:
    """The command one step runs: a dry run unless live."""
    cmd = [sys.executable, "-m", "waji", "run"]
    if config:
        cmd += ["--config", config]
    cmd += ["--text", task]
    if live:
        cmd += ["--live", "--yes-live"]
    return cmd


def _depth() -> int:
    try:
        return int(os.environ.get(DEPTH_ENV, "0"))
    except ValueError:
        return 0


def _run_step(cmd: list[str]) -> int:
    env = {**os.environ, DEPTH_ENV: str(_depth() + 1)}
    return subprocess.run(cmd, env=env).returncode


def run_routine(
    routine: Routine,
    values: dict[str, str] | None = None,
    live: bool = False,
    keep_going: bool = False,
    config: str | None = None,
    runner: Callable[[list[str]], int] | None = None,
    out: Callable[[str], None] = print,
) -> int:
    """Run the steps in order. Stops at the first step that exits non-zero
    (and returns its exit code) unless keep_going, which runs every step and
    returns 1 when any failed. Raises RoutineError before running anything
    when a placeholder has no value."""
    steps = routine.fill(values)
    runner = runner or _run_step
    total = len(steps)
    mode = "LIVE" if live else "dry run"
    out(f"routine {routine.name} ({mode}): {total} step{'s' if total != 1 else ''}")
    failed: list[tuple[int, int]] = []
    for i, step in enumerate(steps, 1):
        out(f"step {i}/{total}: {step}")
        code = runner(step_command(step, live=live, config=config))
        if code == 0:
            continue
        out(f"step {i}/{total} failed (exit code {code})")
        failed.append((i, code))
        if not keep_going:
            left = total - i
            if left:
                out(f"stopped: {left} step{'s' if left != 1 else ''} not run (add --keep-going to run them anyway)")
            return code
    if failed:
        out(
            f"routine {routine.name}: {total - len(failed)}/{total} steps done; failed: "
            + ", ".join(f"step {i} (exit code {c})" for i, c in failed)
        )
        return 1
    out(f"routine {routine.name}: all {total} steps done")
    return 0


def run_from_task(
    text: str,
    data_dir: str | Path,
    live: bool = False,
    config: str | None = None,
    runner: Callable[[list[str]], int] | None = None,
    out: Callable[[str], None] = print,
    err: Callable[[str], None] = lambda line: print(line, file=sys.stderr),
) -> int | None:
    """For `waji run --text`: when the text asks for a routine, run it and
    return the exit code; None when the text is an ordinary task. A natural
    form ("run my backup routine") naming no stored routine stays an ordinary
    task; an explicit one ("run routine backup") is an error."""
    found = _match(text)
    if found is None:
        return None
    name, explicit = found
    try:
        store = RoutineStore.in_data_dir(data_dir)
        routine = store.get(name)
        if routine is None:
            if not explicit:
                return None
            names = ", ".join(r.name for r in store.all()) or "none yet"
            err(f"error: no routine named {name} (routines: {names})")
            return 2
        if _depth() > 0:
            err(f"error: routine {name} was asked for inside a routine step; routines cannot run routines")
            return 2
        return run_routine(routine, live=live, config=config, runner=runner, out=out)
    except RoutineError as exc:
        err(f"error: {exc}")
        return 2
