"""Named routines (src/waji/routines.py): store, placeholders, running, trigger, CLI.
No step ever starts a process: the runner is injected."""

from __future__ import annotations

import json
import sys

import pytest

from waji import routines as rt
from waji.cli import main
from waji.routines import (
    MAX_STEP_CHARS,
    MAX_STEPS,
    Routine,
    RoutineError,
    RoutineStore,
    normalize_name,
    parse_assignments,
    parse_routine_request,
    run_from_task,
    run_routine,
    step_command,
)


@pytest.fixture
def store(tmp_path):
    return RoutineStore.in_data_dir(tmp_path)


class Runner:
    def __init__(self, codes=None):
        self.codes = dict(codes or {})
        self.cmds = []

    def __call__(self, cmd):
        self.cmds.append(cmd)
        return self.codes.get(len(self.cmds), 0)

    @property
    def tasks(self):
        return [c[c.index("--text") + 1] for c in self.cmds]


# ---------------------------------------------------------------- store
@pytest.mark.parametrize(
    "raw, slug",
    [("morning", "morning"), ("Morning", "morning"), ("Morning Report", "morning-report"), ("a_b--c", "a-b-c")],
)
def test_names_are_case_insensitive_slugs(raw, slug):
    assert normalize_name(raw) == slug


@pytest.mark.parametrize("raw", ["", "   ", "x" * 41, "morning!", "café"])
def test_bad_names_are_refused(raw):
    with pytest.raises(RoutineError):
        normalize_name(raw)


def test_add_get_list_remove_round_trip(store):
    r = store.add("Morning", ["open my calendar", "  check   my inbox "], description="start the day")
    assert r.steps == ["open my calendar", "check my inbox"]
    assert store.get("MORNING").steps == r.steps
    assert [x.name for x in store.all()] == ["morning"]
    data = json.loads(store.path.read_text(encoding="utf-8"))
    assert data["version"] == 1 and data["routines"][0]["description"] == "start the day"
    assert not list(store.path.parent.glob("*.tmp"))
    assert store.remove("morning").name == "morning"
    assert store.remove("morning") is None and store.all() == []


def test_store_validation(store):
    with pytest.raises(RoutineError, match="at least one step"):
        store.add("x", ["  ", ""])
    with pytest.raises(RoutineError, match=f"limit is {MAX_STEPS}"):
        store.add("x", [f"step {i}" for i in range(MAX_STEPS + 1)])
    with pytest.raises(RoutineError, match=f"limit is {MAX_STEP_CHARS}"):
        store.add("x", ["a" * (MAX_STEP_CHARS + 1)])
    with pytest.raises(RoutineError, match="cannot run routines"):
        store.add("x", ["run routine other"])
    with pytest.raises(RoutineError, match="no step uses"):
        store.add("x", ["hello"], defaults={"client": "Acme"})
    store.add("x", ["one"])
    with pytest.raises(RoutineError, match="already exists"):
        store.add("X", ["two"])
    assert store.add("x", ["two"], replace=True).steps == ["two"]
    assert len(store.all()) == 1


def test_a_broken_file_is_reported_and_bad_entries_skipped(store):
    store.path.write_text("{not json", encoding="utf-8")
    with pytest.raises(RoutineError, match="not valid JSON"):
        store.all()
    store.path.write_text(json.dumps({"routines": [{"name": "ok", "steps": ["a"]}, {"name": "bad"}, 3]}))
    assert [r.name for r in store.all()] == ["ok"]


# ---------------------------------------------------------------- variables
def test_placeholders_fill_from_values_then_defaults():
    r = Routine(
        "invoice", ["open {app}", "bill {client} {amount} dollars", "email {client}"], defaults={"app": "Pages"}
    )
    assert r.variables == ["app", "client", "amount"]
    assert r.fill({"client": "Acme", "amount": "500"}) == ["open Pages", "bill Acme 500 dollars", "email Acme"]
    assert r.fill({"client": "A", "amount": "1", "app": "Numbers"})[0] == "open Numbers"


def test_missing_variables_are_all_named():
    r = Routine("invoice", ["bill {client} {amount}"])
    with pytest.raises(RoutineError) as exc:
        r.fill({})
    assert "client, amount" in str(exc.value) and "--set client=..." in str(exc.value)


def test_a_value_cannot_turn_a_step_into_a_routine_request():
    with pytest.raises(RoutineError, match="cannot run routines"):
        Routine("x", ["{what}"]).fill({"what": "run routine x"})


def test_parse_assignments():
    assert parse_assignments(["client=Acme Ltd", "x=a=b", "e="]) == {"client": "Acme Ltd", "x": "a=b", "e": ""}
    for bad in (["client"], ["=x"], ["9x=1"]):
        with pytest.raises(RoutineError):
            parse_assignments(bad)


# ---------------------------------------------------------------- running
def test_steps_run_in_order_as_dry_runs():
    runner, lines = Runner(), []
    r = Routine("morning", ["open my calendar", "check my inbox", "read the news"])
    assert run_routine(r, runner=runner, out=lines.append) == 0
    assert runner.tasks == ["open my calendar", "check my inbox", "read the news"]
    assert runner.cmds[0] == [sys.executable, "-m", "waji", "run", "--text", "open my calendar"]
    assert "step 2/3: check my inbox" in lines and lines[-1] == "routine morning: all 3 steps done"


def test_stops_at_the_first_failing_step():
    runner, lines = Runner({2: 3}), []
    r = Routine("m", ["a", "b", "c", "d"])
    assert run_routine(r, runner=runner, out=lines.append) == 3
    assert runner.tasks == ["a", "b"]
    assert "step 2/4 failed (exit code 3)" in lines
    assert any("2 steps not run" in line and "--keep-going" in line for line in lines)


def test_keep_going_runs_every_step_and_still_fails():
    runner, lines = Runner({1: 1, 3: 2}), []
    assert run_routine(Routine("m", ["a", "b", "c"]), keep_going=True, runner=runner, out=lines.append) == 1
    assert runner.tasks == ["a", "b", "c"]
    assert "1/3 steps done" in lines[-1] and "step 1 (exit code 1)" in lines[-1] and "step 3" in lines[-1]


def test_live_and_config_reach_every_step():
    runner = Runner()
    run_routine(Routine("m", ["a", "b"]), live=True, config="/x/waji.toml", runner=runner, out=lambda _l: None)
    for cmd, task in zip(runner.cmds, "ab", strict=True):
        assert cmd[3:] == ["run", "--config", "/x/waji.toml", "--text", task, "--live", "--yes-live"]
    assert "--live" not in step_command("a")


def test_missing_variables_run_nothing():
    runner = Runner()
    with pytest.raises(RoutineError):
        run_routine(Routine("m", ["a", "{b}"]), runner=runner, out=lambda _l: None)
    assert runner.cmds == []


def test_default_runner_marks_the_depth(monkeypatch):
    seen = {}

    def fake_run(cmd, env):
        seen.update(env)
        return type("P", (), {"returncode": 0})()

    monkeypatch.setattr(rt.subprocess, "run", fake_run)
    monkeypatch.delenv(rt.DEPTH_ENV, raising=False)
    assert rt._run_step(["x"]) == 0 and seen[rt.DEPTH_ENV] == "1"


# ---------------------------------------------------------------- the trigger
@pytest.mark.parametrize(
    "text, name",
    [
        ("run routine morning", "morning"),
        ("Run routine Morning.", "morning"),
        ("please start the routine called morning report", "morning-report"),
        ("hey waji, run routine invoice", "invoice"),
        ("run my morning routine", "morning"),
        ("do the weekly-report routine!", "weekly-report"),
        ("routine morning chalao", "morning"),
        ("Routine morning chala do", "morning"),
        ("morning routine chalao", "morning"),
        ("meri morning routine shuru karo", "morning"),
    ],
)
def test_parse_routine_request(text, name):
    assert parse_routine_request(text) == name


@pytest.mark.parametrize(
    "text",
    ["", "open safari", "run the tests", "routine", "run routine", "do the routine", "check my morning routine notes"],
)
def test_ordinary_tasks_are_not_routine_requests(text):
    assert parse_routine_request(text) is None


def test_run_from_task(store, tmp_path, monkeypatch):
    monkeypatch.delenv(rt.DEPTH_ENV, raising=False)
    store.add("morning", ["open my calendar", "check my inbox"])
    runner, errors = Runner(), []
    quiet = dict(runner=runner, out=lambda _l: None, err=errors.append)
    assert run_from_task("open safari", tmp_path, **quiet) is None
    assert run_from_task("routine morning chalao", tmp_path, live=True, **quiet) == 0
    assert runner.tasks == ["open my calendar", "check my inbox"] and "--live" in runner.cmds[0]
    # a natural form naming no routine stays an ordinary task; an explicit one is an error
    assert run_from_task("run my backup routine", tmp_path, **quiet) is None
    assert run_from_task("run routine backup", tmp_path, **quiet) == 2
    assert "no routine named backup" in errors[-1] and "morning" in errors[-1]
    monkeypatch.setenv(rt.DEPTH_ENV, "1")
    assert run_from_task("run routine morning", tmp_path, **quiet) == 2 and "inside a routine" in errors[-1]
    assert len(runner.cmds) == 2


# ---------------------------------------------------------------- CLI
@pytest.fixture
def cli(tmp_path, capsys, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text(f"data_dir = '{tmp_path / 'data'}'\n", encoding="utf-8")
    runner = Runner()
    monkeypatch.setattr(rt, "_run_step", runner)
    monkeypatch.delenv(rt.DEPTH_ENV, raising=False)

    def run(*argv, cmd="routine"):
        code = main([cmd, "--config", str(cfg), *argv])
        out = capsys.readouterr()
        return code, out.out, out.err

    run.runner = runner
    run.config = str(cfg.resolve())
    return run


def test_cli_add_list_show_remove(cli):
    code, out, err = cli("add", "Morning", "open my calendar", "check my inbox", "--description", "start the day")
    assert code == 0 and "saved routine morning: 2 steps" in out and not err
    code, out, _ = cli("add", "invoice", "bill {client} {amount}", "--default", "amount=500")
    assert code == 0 and "placeholders: client, amount" in out
    code, out, _ = cli("list")
    assert "morning  (2 steps)  start the day" in out and "invoice" in out
    data = json.loads(cli("list", "--json")[1])
    assert data["ok"] and data["routines"][1]["variables"] == ["client", "amount"]
    code, out, _ = cli("show", "invoice")
    assert "1. bill {client} {amount}" in out and "{amount} (default: 500)" in out and "{client} (needs --set)" in out
    assert cli("remove", "MORNING")[0] == 0
    assert cli("show", "morning")[0] == 1
    code, _, err = cli("add", "x", "run routine y")
    assert code == 2 and "cannot run routines" in err


def test_cli_run_with_variables(cli):
    cli("add", "invoice", "open Pages", "bill {client} {amount}")
    code, _, err = cli("run", "invoice")
    assert code == 2 and "client, amount" in err and cli.runner.cmds == []
    code, out, _ = cli("run", "invoice", "--set", "client=Acme", "--set", "amount=500")
    assert code == 0 and "step 2/2: bill Acme 500" in out
    assert cli.runner.tasks == ["open Pages", "bill Acme 500"]
    assert cli.runner.cmds[0][4:6] == ["--config", cli.config] and "--live" not in cli.runner.cmds[0]
    assert cli("run", "nope")[0] == 1


def test_cli_run_live_keep_going(cli):
    cli("add", "m", "a", "b")
    cli.runner.codes = {1: 4}
    code, out, _ = cli("run", "m")
    assert code == 4 and cli.runner.tasks == ["a"]
    cli.runner.cmds.clear()
    code, out, _ = cli("run", "m", "--live", "--yes-live", "--keep-going")
    assert code == 1 and cli.runner.tasks == ["a", "b"]
    assert all(c[-2:] == ["--live", "--yes-live"] for c in cli.runner.cmds)


def test_cli_live_needs_confirmation(cli, monkeypatch):
    from waji.safety import terminal

    cli("add", "m", "a")
    monkeypatch.setattr(terminal, "ask_line", lambda _prompt: "no")
    code, out, _ = cli("run", "m", "--live")
    assert code == 2 and "aborted" in out and cli.runner.cmds == []


def test_waji_run_text_runs_a_routine(cli):
    """The schedule runs `waji run --text "run routine morning"`: the same hook."""
    cli("add", "morning", "open my calendar", "check my inbox")
    code, out, _ = cli("--text", "run routine morning", cmd="run")
    assert code == 0 and "step 1/2: open my calendar" in out
    assert cli.runner.tasks == ["open my calendar", "check my inbox"]
    code, _, err = cli("--text", "routine evening chalao", cmd="run")
    assert code == 2 and "no routine named evening" in err
