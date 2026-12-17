from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta

import pytest

from waji import schedule as sch
from waji.cli import main
from waji.schedule import ALL_DAYS, WEEKDAYS, Rule, ScheduleError, ScheduleStore, parse_when

# 2026-12-14 is a Monday.
MON = datetime(2026, 12, 14)


def at(day_offset: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    return MON + timedelta(days=day_offset, hours=hour, minutes=minute, seconds=second)


# ---------------------------------------------------------------- parsing
@pytest.mark.parametrize(
    "text, rule",
    [
        ("every day at 9", Rule("daily", 9, 0, ALL_DAYS)),
        ("every day at 9:30", Rule("daily", 9, 30, ALL_DAYS)),
        ("daily at 18:45", Rule("daily", 18, 45, ALL_DAYS)),
        ("every weekday at 9am", Rule("daily", 9, 0, WEEKDAYS)),
        ("every monday at 8:15pm", Rule("daily", 20, 15, (0,))),
        ("every mon,wed,fri at 7", Rule("daily", 7, 0, (0, 2, 4))),
        ("Every Mon, Wed and Fri at 7", Rule("daily", 7, 0, (0, 2, 4))),
        ("every weekend at 10", Rule("daily", 10, 0, (5, 6))),
        ("every day at 12am", Rule("daily", 0, 0, ALL_DAYS)),
        ("every day at 12pm", Rule("daily", 12, 0, ALL_DAYS)),
        ("at 14:00", Rule("daily", 14, 0, ALL_DAYS)),
        ("  AT   14:00 ", Rule("daily", 14, 0, ALL_DAYS)),
        ("every hour", Rule("interval", minutes=60)),
        ("every 2 hours", Rule("interval", minutes=120)),
        ("every 30 minutes", Rule("interval", minutes=30)),
        ("every 5 minutes", Rule("interval", minutes=5)),
    ],
)
def test_parses_good_phrases(text, rule):
    assert parse_when(text) == rule


@pytest.mark.parametrize(
    "text",
    [
        "",
        "tomorrow",
        "every day",
        "every day at 25",
        "every day at 9:75",
        "every day at 13pm",
        "every funday at 9",
        "at noon",
        "every 4 minutes",
        "every minute",
        "every 0 minutes",
        "9am every day",
    ],
)
def test_rejects_bad_phrases_with_examples(text):
    with pytest.raises(ValueError) as exc:
        parse_when(text)
    msg = str(exc.value)
    assert "every day at 9" in msg or "shortest interval is 5 minutes" in msg


def test_describe_round_trips():
    for text in ["every day at 09:30", "every weekday at 09:00", "every mon,wed,fri at 07:00", "every hour"]:
        rule = parse_when(text)
        assert parse_when(rule.describe()) == rule


# ---------------------------------------------------------------- is_due
def test_daily_fires_once_per_slot():
    rule = parse_when("every day at 9")
    assert not rule.is_due(at(0, 8, 0), at(0, 8, 59))  # before the slot
    assert rule.is_due(at(0, 8, 0), at(0, 9, 0, 20))
    assert not rule.is_due(at(0, 9, 0, 20), at(0, 9, 1, 20))  # same slot twice
    assert not rule.is_due(at(0, 9, 0, 20), at(0, 23, 59))
    assert rule.is_due(at(0, 9, 0, 20), at(1, 9, 0, 30))  # next day's slot


def test_never_run_fires_at_a_recent_slot():
    assert parse_when("at 9").is_due(None, at(0, 9, 1))


def test_weekday_filter():
    rule = parse_when("every weekday at 9")
    assert rule.is_due(at(3, 8), at(4, 9, 0, 30))  # Friday
    assert not rule.is_due(at(4, 9), at(5, 9, 0, 30))  # Saturday
    assert not rule.is_due(at(4, 9), at(6, 9, 0, 30))  # Sunday
    assert rule.is_due(at(4, 9), at(7, 9, 0, 30))  # next Monday
    mwf = parse_when("every mon,wed,fri at 7")
    assert not mwf.is_due(at(0, 7), at(1, 7, 1))  # Tuesday


def test_missed_slot_within_two_hours_fires_once_on_wake():
    rule = parse_when("every day at 9")
    assert rule.is_due(at(-1, 9), at(0, 10, 55))
    assert not rule.is_due(at(0, 10, 55), at(0, 10, 56))


def test_missed_slot_after_two_hours_is_skipped():
    rule = parse_when("every day at 9")
    assert not rule.is_due(at(-1, 9), at(0, 11, 1))
    assert not rule.is_due(at(-1, 9), at(0, 18))
    assert rule.is_due(at(-1, 9), at(1, 9, 0, 10))  # back on track tomorrow


def test_interval():
    rule = parse_when("every 30 minutes")
    assert rule.is_due(None, at(0, 9))
    assert not rule.is_due(at(0, 9), at(0, 9, 10))
    assert rule.is_due(at(0, 9), at(0, 9, 29, 45))  # a tick a few seconds early still counts
    assert rule.is_due(at(0, 9), at(0, 15))  # slept for hours: fires once
    assert not rule.is_due(at(0, 15), at(0, 15, 1))


# ---------------------------------------------------------------- store
@pytest.fixture
def store(tmp_path):
    return ScheduleStore.in_data_dir(tmp_path / "data")


def test_store_add_list_remove(store):
    a = store.add("every day at 9", "check my inbox")
    b = store.add("every hour", "tidy the desktop", live=True)
    assert len(a["id"]) == 6 and a["id"] != b["id"]
    assert a["live"] is False and b["live"] is True and a["last_run"] is None and a["created"]
    assert [s["id"] for s in store.all()] == [a["id"], b["id"]]
    assert store.remove(a["id"])["task"] == "check my inbox"
    assert store.remove(a["id"]) is None
    assert [s["id"] for s in store.all()] == [b["id"]]
    data = json.loads(store.path.read_text())
    assert data["schedules"][0]["when"] == "every hour"
    assert not list(store.path.parent.glob("*.tmp"))


def test_store_refuses_bad_input_and_caps(store):
    with pytest.raises(ScheduleError):
        store.add("whenever", "x")
    with pytest.raises(ScheduleError):
        store.add("every day at 9", "   ")
    with pytest.raises(ScheduleError, match="2000"):
        store.add("every day at 9", "x" * 2001)
    store.add("every day at 9", "x" * 2000)
    for i in range(sch.MAX_SCHEDULES - 1):
        store.add("every hour", f"task {i}")
    with pytest.raises(ScheduleError, match="50"):
        store.add("every hour", "one too many")
    assert len(store.all()) == 50


def test_store_reports_a_broken_file(store):
    store.path.parent.mkdir(parents=True)
    store.path.write_text("{not json")
    with pytest.raises(ScheduleError, match="not valid JSON"):
        store.all()


# ---------------------------------------------------------------- tick
def test_tick_runs_due_tasks_and_records_last_run(store):
    created = at(0, 8)
    due_one = store.add("every day at 9", "check my inbox", now=created)
    store.add("every day at 17", "write the daily report", now=created)
    live_one = store.add("every weekday at 9", "draft replies", live=True, now=created)
    calls = []

    def runner(cmd):
        calls.append(cmd)
        return 0

    now = at(0, 9, 0, 30)
    results = sch.tick(store, now=now, runner=runner, out=lambda _line: None)
    assert [e["id"] for e, _ in results] == [due_one["id"], live_one["id"]]
    assert calls[0] == [sys.executable, "-m", "waji", "run", "--text", "check my inbox"]
    assert calls[1] == [sys.executable, "-m", "waji", "run", "--text", "draft replies", "--live", "--yes-live"]
    stored = {s["id"]: s for s in store.all()}
    assert stored[due_one["id"]]["last_run"] == now.isoformat()
    assert stored[due_one["id"]]["last_exit"] == 0
    # A minute later nothing is due: the slot already ran.
    assert sch.tick(store, now=at(0, 9, 1, 30), runner=runner, out=lambda _line: None) == []
    assert len(calls) == 2


def test_a_schedule_added_after_todays_slot_waits_for_tomorrow(store):
    store.add("every day at 9", "check my inbox", now=at(0, 9, 30))
    calls = []
    sch.tick(store, now=at(0, 9, 31), runner=lambda c: calls.append(c) or 0, out=lambda _line: None)
    assert calls == []
    sch.tick(store, now=at(1, 9, 0, 5), runner=lambda c: calls.append(c) or 0, out=lambda _line: None)
    assert len(calls) == 1


def test_task_command_passes_the_config():
    cmd = sch.task_command({"task": "hi", "live": False}, config="/x/waji.toml")
    assert cmd[-4:] == ["--config", "/x/waji.toml", "--text", "hi"]


# ---------------------------------------------------------------- CLI
@pytest.fixture
def cli(tmp_path, capsys):
    cfg = tmp_path / "config.toml"
    cfg.write_text(f"data_dir = '{tmp_path / 'data'}'\n", encoding="utf-8")

    def run(*argv):
        code = main(["schedule", "--config", str(cfg), *argv])
        out = capsys.readouterr()
        return code, out.out, out.err

    return run


def test_cli_add_list_remove(cli):
    code, out, err = cli("add", "every weekday at 9am", "check my inbox")
    assert code == 0 and "every weekday at 09:00" in out and "dry run" in out and not err
    sid = out.split()[1].rstrip(":")
    code, out, err = cli("add", "every hour", "tidy up", "--live")
    assert code == 0 and "LIVE" in err and "unattended" in err
    code, out, _ = cli("list")
    assert sid in out and "check my inbox" in out and "last run: never" in out
    code, out, _ = cli("list", "--json")
    data = json.loads(out)
    assert data["ok"] and [s["live"] for s in data["schedules"]] == [False, True]
    assert cli("remove", sid)[0] == 0
    assert cli("remove", sid)[0] == 1
    code, _, err = cli("add", "sometimes", "x")
    assert code == 2 and "every day at 9" in err


def test_cli_tick_uses_the_runner(cli, monkeypatch, tmp_path):
    store = ScheduleStore.in_data_dir(tmp_path / "data")
    store.add("every 30 minutes", "check the build", now=datetime.now() - timedelta(hours=1))
    calls = []
    monkeypatch.setattr(sch, "_run_task", lambda cmd, env=None: calls.append(cmd) or 0)
    code, out, _ = cli("tick")
    assert code == 0 and "check the build" in out
    assert calls and calls[0][calls[0].index("--text") + 1] == "check the build"
    assert "--live" not in calls[0]
    assert store.all()[0]["last_run"]


def test_install_off_macos_prints_the_cron_line(cli, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sch, "_launchctl", lambda *a: pytest.fail("launchctl must not run"))
    code, out, _ = cli("install")
    assert code == 0
    assert "* * * * * " in out and "-m waji schedule --config" in out and out.rstrip().endswith("tick")
    assert cli("uninstall")[0] == 0


def test_install_on_macos_writes_and_loads_the_plist(cli, monkeypatch, tmp_path):
    import plistlib

    plist = tmp_path / "LaunchAgents" / "ai.waji.schedule.plist"
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sch, "PLIST_PATH", plist)
    calls = []
    monkeypatch.setattr(sch, "_launchctl", lambda *a: calls.append(a) or 0)
    code, out, _ = cli("install")
    assert code == 0 and str(plist) in out
    data = plistlib.loads(plist.read_bytes())
    assert data["Label"] == "ai.waji.schedule" and data["StartInterval"] == 60
    assert data["ProgramArguments"][:4] == [sys.executable, "-m", "waji", "schedule"]
    assert data["ProgramArguments"][-1] == "tick"
    assert ("load", "-w", str(plist)) in calls
    code, out, _ = cli("uninstall")
    assert code == 0 and not plist.exists() and ("unload", "-w", str(plist)) in calls


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_env_file_is_loaded_only_when_private(tmp_path):
    from waji.schedule import load_env_file

    f = tmp_path / "schedule.env"
    f.write_text('# keys\nOPENAI_API_KEY=sk-test\nexport GEMINI_API_KEY="g-test"\nnot a line\n')
    f.chmod(0o600)
    assert load_env_file(tmp_path, out=lambda _: None) == {"OPENAI_API_KEY": "sk-test", "GEMINI_API_KEY": "g-test"}
    f.chmod(0o644)
    said = []
    assert load_env_file(tmp_path, out=said.append) == {}
    assert "chmod 600" in said[0]


def test_no_env_file_means_no_extra_keys(tmp_path):
    from waji.schedule import load_env_file

    assert load_env_file(tmp_path) == {}
