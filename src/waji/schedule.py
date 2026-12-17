"""Scheduled tasks: run an agent task on a timetable.

`waji schedule add "every weekday at 9" "check my inbox and draft replies"`
stores the task in <data_dir>/schedules.json. `waji schedule tick` runs every
task that is due, once, as `python -m waji run --text <task>`, which is a dry
run unless the schedule was added with --live. A background job (launchd on
macOS, cron elsewhere: `waji schedule install`) calls tick every minute.

Times are local wall-clock times. A slot fires at most once. If the computer
was asleep at a slot, the task still runs on wake when that is within
MISSED_GRACE of the slot, and is skipped otherwise.
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import secrets
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows: no overlap lock for tick
    fcntl = None

FILE_NAME = "schedules.json"
LOCK_NAME = "schedules.tick.lock"
LOG_NAME = "schedule.log"
MAX_SCHEDULES = 50
MAX_TASK_CHARS = 2000
MIN_INTERVAL_MINUTES = 5
MISSED_GRACE = timedelta(hours=2)
# launchd and cron wake about once a minute, never exactly on the second, so
# an interval counts as done this much early instead of drifting a minute a run.
INTERVAL_SLACK = timedelta(seconds=30)
TASK_TIMEOUT_S = 30 * 60

LABEL = "ai.waji.schedule"
PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"

EXAMPLES = (
    '"every day at 9", "every day at 9:30", "daily at 18:45", "every weekday at 9am", '
    '"every monday at 8:15pm", "every mon,wed,fri at 7", "every hour", "every 30 minutes", "at 14:00"'
)

_DAYS = {
    "mon": 0,
    "monday": 0,
    "tue": 1,
    "tues": 1,
    "tuesday": 1,
    "wed": 2,
    "wednesday": 2,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "thursday": 3,
    "fri": 4,
    "friday": 4,
    "sat": 5,
    "saturday": 5,
    "sun": 6,
    "sunday": 6,
}
_DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ALL_DAYS = (0, 1, 2, 3, 4, 5, 6)
WEEKDAYS = (0, 1, 2, 3, 4)


class ScheduleError(ValueError):
    pass


@dataclass(frozen=True)
class Rule:
    """Either a time of day on some days of the week (kind "daily"), or a
    fixed number of minutes between runs (kind "interval")."""

    kind: str
    hour: int = 0
    minute: int = 0
    days: tuple[int, ...] = ALL_DAYS  # datetime.weekday(): Monday is 0
    minutes: int = 0

    def last_slot(self, now: datetime) -> datetime | None:
        """The latest daily slot at or before now (None for intervals)."""
        if self.kind != "daily":
            return None
        for back in range(8):
            day: date = now.date() - timedelta(days=back)
            slot = datetime.combine(day, time(self.hour, self.minute))
            if day.weekday() in self.days and slot <= now:
                return slot
        return None

    def is_due(self, last_run: datetime | None, now: datetime) -> bool:
        if self.kind == "interval":
            return last_run is None or now - last_run >= timedelta(minutes=self.minutes) - INTERVAL_SLACK
        slot = self.last_slot(now)
        if slot is None or now - slot > MISSED_GRACE:
            return False  # no slot yet, or slept through it for too long: wait for the next one
        return last_run is None or last_run < slot

    def describe(self) -> str:
        if self.kind == "interval":
            if self.minutes % 60 == 0:
                hours = self.minutes // 60
                return "every hour" if hours == 1 else f"every {hours} hours"
            return f"every {self.minutes} minutes"
        at = f"{self.hour:02d}:{self.minute:02d}"
        if self.days == ALL_DAYS:
            return f"every day at {at}"
        if self.days == WEEKDAYS:
            return f"every weekday at {at}"
        if self.days == (5, 6):
            return f"every weekend at {at}"
        return f"every {','.join(_DAY_NAMES[d] for d in self.days)} at {at}"


def _bad(text: str) -> ScheduleError:
    return ScheduleError(f"cannot read the time {text!r}. Try one of: {EXAMPLES}")


_TIME = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$")


def _parse_time(text: str, original: str) -> tuple[int, int]:
    m = _TIME.match(text.strip())
    if not m:
        raise _bad(original)
    hour, minute, half = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if half:
        if not 1 <= hour <= 12:
            raise _bad(original)
        hour = hour % 12 + (12 if half == "pm" else 0)
    if hour > 23 or minute > 59:
        raise _bad(original)
    return hour, minute


def _parse_days(text: str, original: str) -> tuple[int, ...]:
    text = text.strip()
    if text in ("day", "days"):
        return ALL_DAYS
    if text in ("weekday", "weekdays"):
        return WEEKDAYS
    if text in ("weekend", "weekends"):
        return (5, 6)
    days = set()
    for part in re.split(r"\s*(?:,|\band\b)\s*", text):
        part = part.strip()
        name = part[:-1] if part.endswith("s") and part[:-1] in _DAYS else part
        if name not in _DAYS:
            raise _bad(original)
        days.add(_DAYS[name])
    return tuple(sorted(days))


def parse_when(text: str) -> Rule:
    """Read a timetable phrase. Raises ScheduleError (a ValueError) with
    examples for anything it does not understand."""
    original = text
    t = " ".join(str(text).lower().split())
    if not t:
        raise _bad(original)
    m = re.fullmatch(r"every (?:(\d+) )?(minute|minutes|min|mins|hour|hours|hr|hrs)", t)
    if m:
        count = int(m.group(1) or 1)
        minutes = count * (60 if m.group(2).startswith("h") else 1)
        if minutes < MIN_INTERVAL_MINUTES:
            raise ScheduleError(f"the shortest interval is {MIN_INTERVAL_MINUTES} minutes, got {original!r}")
        return Rule(kind="interval", minutes=minutes)
    m = re.fullmatch(r"(?:daily )?at (.+)", t)
    if m:
        hour, minute = _parse_time(m.group(1), original)
        return Rule(kind="daily", hour=hour, minute=minute)
    m = re.fullmatch(r"every (.+?) at (.+)", t)
    if m:
        days = _parse_days(m.group(1), original)
        hour, minute = _parse_time(m.group(2), original)
        return Rule(kind="daily", hour=hour, minute=minute, days=days)
    raise _bad(original)


# ---------------------------------------------------------------- the store
def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _stamp(when: datetime) -> str:
    return when.replace(microsecond=0).isoformat()


def _read_stamp(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


class ScheduleStore:
    """The schedules in one JSON file, written atomically (temp file in the
    same folder, then os.replace) so a crash never leaves half a file."""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    @classmethod
    def in_data_dir(cls, data_dir: str | Path) -> ScheduleStore:
        return cls(Path(data_dir).expanduser() / FILE_NAME)

    def all(self) -> list[dict]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError as exc:
            raise ScheduleError(f"cannot read {self.path}: {exc}") from None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ScheduleError(f"{self.path} is not valid JSON ({exc}); fix or delete it") from None
        items = data.get("schedules") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ScheduleError(f"{self.path} has no schedules list; fix or delete it")
        return [s for s in items if isinstance(s, dict) and s.get("id")]

    def _save(self, items: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:  # mkstemp makes it 0600
                json.dump({"version": 1, "schedules": items}, fh, indent=2, ensure_ascii=False)
                fh.write("\n")
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def add(self, when: str, task: str, live: bool = False, now: datetime | None = None) -> dict:
        when = " ".join(str(when).split())
        parse_when(when)  # refuse it now, not at 9:00 tomorrow
        task = str(task).strip()
        if not task:
            raise ScheduleError("the task is empty")
        if len(task) > MAX_TASK_CHARS:
            raise ScheduleError(f"the task is {len(task)} characters; the limit is {MAX_TASK_CHARS}")
        items = self.all()
        if len(items) >= MAX_SCHEDULES:
            raise ScheduleError(f"there are already {MAX_SCHEDULES} schedules; remove one first")
        taken = {s["id"] for s in items}
        sid = secrets.token_hex(3)
        while sid in taken:
            sid = secrets.token_hex(3)
        entry = {
            "id": sid,
            "when": when,
            "task": task,
            "live": bool(live),
            "created": _stamp(now or _now()),
            "last_run": None,
        }
        items.append(entry)
        self._save(items)
        return entry

    def remove(self, sid: str) -> dict | None:
        items = self.all()
        sid = sid.strip().lower()
        kept = [s for s in items if str(s["id"]).lower() != sid]
        if len(kept) == len(items):
            return None
        self._save(kept)
        return next(s for s in items if str(s["id"]).lower() == sid)

    def update(self, sid: str, **fields) -> None:
        """Change fields of one schedule, reading the file again first so a
        schedule added or removed meanwhile is kept as it is."""
        items = self.all()
        for s in items:
            if s["id"] == sid:
                s.update(fields)
                self._save(items)
                return


# ---------------------------------------------------------------- running
def task_command(entry: dict, config: str | None = None) -> list[str]:
    """The command one scheduled task runs: a dry run unless it is live."""
    cmd = [sys.executable, "-m", "waji", "run"]
    if config:
        cmd += ["--config", config]
    cmd += ["--text", str(entry["task"])]
    if entry.get("live"):
        cmd += ["--live", "--yes-live"]
    return cmd


ENV_FILE = "schedule.env"
_ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def load_env_file(data_dir: Path, out: Callable[[str], None] = print) -> dict[str, str]:
    """KEY=VALUE lines from <data_dir>/schedule.env, for the background job,
    which does not see the keys exported in your shell. The file must be
    readable by you alone (chmod 600); otherwise it is ignored."""
    path = Path(data_dir) / ENV_FILE
    if not path.is_file():
        return {}
    if os.name == "posix" and path.stat().st_mode & 0o077:
        out(f"ignoring {path}: other users can read it (run: chmod 600 {path})")
        return {}
    env: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _ENV_LINE.match(line)
        if m:
            value = m[2]
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            env[m[1]] = value
    return env


def _run_task(cmd: list[str], env: dict[str, str] | None = None) -> int:
    try:
        full = {**os.environ, **env} if env else None
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, timeout=TASK_TIMEOUT_S, env=full).returncode
    except subprocess.TimeoutExpired:
        return 124


@contextmanager
def _tick_lock(data_dir: Path) -> Iterator[bool]:
    """True when no other tick is running (a long task can outlast a minute
    under cron, which starts the next tick anyway)."""
    if fcntl is None:
        yield True
        return
    data_dir.mkdir(parents=True, exist_ok=True)
    with open(data_dir / LOCK_NAME, "a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def due(entries: list[dict], now: datetime) -> list[dict]:
    """The entries due now. A schedule that never ran counts from when it was
    added, so adding "every day at 9" at 9:30 waits for tomorrow."""
    out = []
    for s in entries:
        try:
            rule = parse_when(s.get("when", ""))
        except ScheduleError:
            continue
        since = _read_stamp(s.get("last_run")) or _read_stamp(s.get("created"))
        if rule.is_due(since, now):
            out.append(s)
    return out


def tick(
    store: ScheduleStore,
    now: datetime | None = None,
    runner: Callable[[list[str]], int] | None = None,
    config: str | None = None,
    out: Callable[[str], None] = print,
) -> list[tuple[dict, int]]:
    """Run every due task once. last_run is written before a task starts, so
    a crash or a slow task can never make one slot fire twice."""
    now = now or _now()
    if runner is None:
        extra = load_env_file(store.path.parent, out)

        def runner(cmd: list[str]) -> int:
            return _run_task(cmd, extra)

    results = []
    with _tick_lock(store.path.parent) as free:
        if not free:
            out("another schedule tick is still running; skipping this one")
            return []
        for entry in due(store.all(), now):
            store.update(entry["id"], last_run=_stamp(now))
            cmd = task_command(entry, config)
            mode = "LIVE" if entry.get("live") else "dry run"
            out(f"[{_stamp(now)}] {entry['id']} ({mode}): {entry['task']}")
            code = runner(cmd)
            store.update(entry["id"], last_exit=code)
            out(f"[{_stamp(_now())}] {entry['id']} finished with exit code {code}")
            results.append((entry, code))
    return results


# ---------------------------------------------------------------- background job
def tick_argv(config: str | None = None) -> list[str]:
    argv = [sys.executable, "-m", "waji", "schedule"]
    if config:
        argv += ["--config", config]
    return argv + ["tick"]


def cron_line(config: str | None = None) -> str:
    import shlex

    return "* * * * * " + " ".join(shlex.quote(a) for a in tick_argv(config))


def plist_bytes(data_dir: str | Path, config: str | None = None) -> bytes:
    log = str(Path(data_dir).expanduser() / LOG_NAME)
    return plistlib.dumps(
        {
            "Label": LABEL,
            "ProgramArguments": tick_argv(config),
            "StartInterval": 60,
            "RunAtLoad": True,
            "StandardOutPath": log,
            "StandardErrorPath": log,
        }
    )


def _launchctl(*args: str) -> int:
    return subprocess.run(["launchctl", *args], capture_output=True).returncode


def install(data_dir: str | Path, config: str | None = None, out: Callable[[str], None] = print) -> int:
    if sys.platform != "darwin":
        out("Add this line to your crontab (crontab -e) to check the schedules every minute:")
        out(cron_line(config))
        return 0
    Path(data_dir).expanduser().mkdir(parents=True, exist_ok=True)
    PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    PLIST_PATH.write_bytes(plist_bytes(data_dir, config))
    _launchctl("unload", str(PLIST_PATH))  # an older copy, if any
    code = _launchctl("load", "-w", str(PLIST_PATH))
    out(f"wrote {PLIST_PATH}")
    out(f"it runs every 60 seconds: {' '.join(tick_argv(config))}")
    out(f"output goes to {Path(data_dir).expanduser() / LOG_NAME}")
    if code != 0:
        out(f"launchctl load failed (exit {code}); load it by hand: launchctl load -w {PLIST_PATH}")
        return 1
    out("loaded with launchctl")
    return 0


def uninstall(out: Callable[[str], None] = print) -> int:
    if sys.platform != "darwin":
        out("Remove this line from your crontab (crontab -e):")
        out(cron_line())
        return 0
    if not PLIST_PATH.exists():
        out(f"nothing to remove: {PLIST_PATH} does not exist")
        return 0
    _launchctl("unload", "-w", str(PLIST_PATH))
    PLIST_PATH.unlink()
    out(f"unloaded and removed {PLIST_PATH}")
    return 0
