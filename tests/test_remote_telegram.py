from __future__ import annotations

import sys

import pytest

from waji.cli import build_parser
from waji.remote import telegram as tg
from waji.remote.telegram import TelegramError, TelegramRemote, cmd_remote

TOKEN = "123456789:AAFakeSecretTokenValue_abcdefghijklmno"
OWNER = 1111
STRANGER = 2222


class FakeAPI:
    def __init__(self, updates=None):
        self.sent: list[tuple[int, str]] = []
        self.photos: list[tuple[int, bytes, str]] = []
        self.batches = list(updates or [])
        self.offsets: list = []

    def get_updates(self, offset, timeout=30):
        self.offsets.append(offset)
        if not self.batches:
            raise KeyboardInterrupt
        batch = self.batches.pop(0)
        if isinstance(batch, Exception):
            raise batch
        return batch

    def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))

    def send_photo(self, chat_id, data, filename="screen.jpg", caption=""):
        self.photos.append((chat_id, data, caption))


class FakeProc:
    def __init__(self, lines=(), code=0):
        self.stdout = [f"{line}\n" for line in lines]
        self.code = code
        self.terminated = False

    def terminate(self):
        self.terminated = True
        self.code = -15

    def wait(self):
        return self.code


def msg(chat, text, uid=1):
    return {"update_id": uid, "message": {"chat": {"id": chat}, "text": text}}


def make(live=False, procs=None, **kw):
    api = FakeAPI()
    launched: list[list[str]] = []
    watchers: list = []
    procs = list(procs or [])

    def spawn(argv):
        launched.append(argv)
        return procs.pop(0) if procs else FakeProc()

    logs: list[str] = []
    remote = TelegramRemote(
        api,
        {OWNER},
        live=live,
        token=TOKEN,
        spawn=spawn,
        screenshot=lambda: (b"JPEGDATA", "screen.jpg"),
        start_thread=watchers.append,
        sleep=lambda s: None,
        out=logs.append,
        **kw,
    )
    return remote, api, launched, watchers, logs


def texts(api, chat=OWNER):
    return [t for c, t in api.sent if c == chat]


def test_unknown_chat_gets_one_reply_with_its_id_and_nothing_runs():
    remote, api, launched, _, _ = make()
    remote.handle_update(msg(STRANGER, "delete everything"))
    remote.handle_update(msg(STRANGER, "/shot"))
    assert launched == []
    assert api.photos == []
    replies = texts(api, STRANGER)
    assert len(replies) == 1
    assert str(STRANGER) in replies[0] and "Not allowed" in replies[0]


def test_task_launches_dry_run_argv():
    remote, api, launched, _, _ = make()
    remote.handle_update(msg(OWNER, "open the Downloads folder"))
    assert launched == [[sys.executable, "-m", "waji", "run", "--text", "open the Downloads folder"]]
    assert any("started (dry run)" in t for t in texts(api))


def test_live_task_argv():
    remote, _, launched, _, _ = make(live=True)
    remote.handle_update(msg(OWNER, "check mail"))
    assert launched == [[sys.executable, "-m", "waji", "run", "--text", "check mail", "--live", "--yes-live"]]


def test_task_text_is_one_argument_not_flags():
    remote, _, launched, _, _ = make()
    remote.handle_update(msg(OWNER, "--live do it"))
    assert launched[0][-2:] == ["--text", "--live do it"]
    assert "--yes-live" not in launched[0]


def test_busy_while_running_then_free_after_finish():
    remote, api, launched, watchers, _ = make(procs=[FakeProc(["step 1", "all done"], 0)])
    remote.handle_update(msg(OWNER, "first"))
    remote.handle_update(msg(OWNER, "second"))
    assert len(launched) == 1
    assert texts(api)[-1] == "busy, send /stop first"
    watchers[0]()  # the task ends
    report = texts(api)[-1]
    assert report.startswith("done: first") and "all done" in report
    assert api.photos and api.photos[-1][1] == b"JPEGDATA"
    remote.handle_update(msg(OWNER, "second"))
    assert len(launched) == 2


def test_output_tail_is_last_twenty_lines():
    lines = [f"line {i}" for i in range(50)]
    remote, api, _, watchers, _ = make(procs=[FakeProc(lines, 0)])
    remote.handle_update(msg(OWNER, "long"))
    watchers[0]()
    report = texts(api)[-1]
    assert "line 49" in report and "line 30" in report and "line 29" not in report


def test_stop_terminates_and_reports_stopped():
    proc = FakeProc(["working"])
    remote, api, _, watchers, _ = make(procs=[proc])
    remote.handle_update(msg(OWNER, "/stop"))
    assert texts(api)[-1] == "nothing is running"
    remote.handle_update(msg(OWNER, "long job"))
    remote.handle_update(msg(OWNER, "/stop"))
    assert proc.terminated
    watchers[0]()
    assert any(t.startswith("stopped: long job") for t in texts(api))
    assert not remote.busy


def test_status_idle_and_running():
    remote, api, _, _, _ = make()
    remote.handle_update(msg(OWNER, "/status"))
    assert texts(api)[-1].startswith("idle")
    remote.handle_update(msg(OWNER, "check the build"))
    remote.handle_update(msg(OWNER, "/status"))
    assert texts(api)[-1].startswith("running") and "check the build" in texts(api)[-1]


def test_shot_and_help():
    remote, api, _, _, _ = make()
    remote.handle_update(msg(OWNER, "/shot"))
    assert api.photos == [(OWNER, b"JPEGDATA", "")]
    remote.handle_update(msg(OWNER, "/help@waji_bot"))
    assert "/status" in texts(api)[-1]


def test_shot_unavailable_is_a_note():
    remote, api, _, _, _ = make()

    def no_shot():
        raise tg.ScreenshotUnavailable("no screen here")

    remote._screenshot = no_shot
    remote.handle_update(msg(OWNER, "/shot"))
    assert api.photos == []
    assert "screenshot skipped" in texts(api)[-1]


def test_offset_tracking_and_backlog_skipped():
    remote, api, launched, _, _ = make()
    api.batches = [[msg(OWNER, "old task", uid=7)], [msg(OWNER, "/status", uid=8)]]
    with pytest.raises(KeyboardInterrupt):
        remote.run_forever()
    assert launched == []  # the backlog message did not run
    assert api.offsets[:3] == [-1, 8, 9]


def test_network_errors_back_off():
    remote, api, _, _, logs = make()
    delays = []
    remote._sleep = delays.append
    api.batches = [[], TelegramError("network error: x"), TelegramError("network error: y"), []]
    with pytest.raises(KeyboardInterrupt):
        remote.run_forever()
    assert delays == [1.0, 2.0]


def test_token_never_in_output():
    remote, api, _, watchers, logs = make(procs=[FakeProc([f"leaked {TOKEN}"], 1)])
    remote.handle_update(msg(OWNER, "x"))
    watchers[0]()
    secret = TOKEN.split(":", 1)[1]
    everything = " ".join(t for _, t in api.sent) + " ".join(logs)
    assert TOKEN not in everything and secret not in everything


def test_http_errors_redact_token(monkeypatch):
    import urllib.error

    def boom(req, timeout):
        raise urllib.error.URLError(f"cannot reach {req.full_url}")

    monkeypatch.setattr(tg.urllib.request, "urlopen", boom)
    api = tg.TelegramAPI(TOKEN)
    with pytest.raises(TelegramError) as info:
        api.send_message(OWNER, "hi")
    assert TOKEN not in str(info.value)
    assert TOKEN.split(":", 1)[1] not in str(info.value)


def test_multipart_body():
    body, ctype = tg.encode_multipart({"chat_id": "5"}, "photo", "screen.jpg", b"\xff\xd8DATA")
    boundary = ctype.split("boundary=")[1]
    assert body.startswith(f"--{boundary}".encode())
    assert b'name="photo"; filename="screen.jpg"' in body and b"\xff\xd8DATA" in body
    assert body.endswith(f"--{boundary}--\r\n".encode())


def _args(*argv):
    return build_parser().parse_args(["remote", "telegram", *argv])


def test_refuses_without_allowlist():
    errs, made = [], []
    code = cmd_remote(_args(), env={tg.TOKEN_ENV: TOKEN}, api_factory=made.append, out=errs.append, err=errs.append)
    assert code == 2 and made == []
    text = "\n".join(errs)
    assert "refusing to start" in text and "--find-id" in text and "/start" in text
    assert TOKEN not in text


def test_refuses_without_token():
    errs = []
    code = cmd_remote(_args("--allow", "5"), env={}, out=errs.append, err=errs.append)
    assert code == 2 and "@BotFather" in errs[0]


def test_bad_chat_id():
    errs = []
    code = cmd_remote(_args(), env={tg.TOKEN_ENV: TOKEN, tg.CHATS_ENV: "12,abc"}, out=errs.append, err=errs.append)
    assert code == 2 and "abc" in errs[0]


def test_cli_starts_with_env_and_allow_and_live_warning():
    lines = []
    api = FakeAPI()  # no batches: first poll raises KeyboardInterrupt
    code = cmd_remote(
        _args("--allow", "9", "--live"),
        env={tg.TOKEN_ENV: TOKEN, tg.CHATS_ENV: "7, 8"},
        api_factory=lambda token: api,
        out=lines.append,
        err=lines.append,
    )
    text = "\n".join(lines)
    assert code == 0
    assert "7, 8, 9" in text and "LIVE" in text and "warning" in text
    assert TOKEN not in text


def test_token_is_not_a_cli_argument():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["remote", "telegram", "--token", TOKEN])
