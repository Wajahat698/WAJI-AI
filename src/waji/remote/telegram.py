"""Phone remote over Telegram: `waji remote telegram`.

A long-polling Telegram bot that lets the owner send Waji a task from their
phone. The bot token comes from WAJI_TELEGRAM_TOKEN only (never argv, never
printed). Only chats listed in WAJI_TELEGRAM_CHATS (comma-separated ids) or
given with --allow may use it; any other chat gets one short reply showing its
id, so the owner can add it, and is otherwise ignored.

From an allowed chat, plain text is a task. It runs as
`python -m waji run --text <task>`, a dry run unless the remote was started
with --live. One task at a time. When it ends the bot sends back the last
lines of its output and a screenshot. Commands: /status, /stop, /shot, /help.

Messages that arrived while the remote was not running are dropped at start,
so an old message never starts a task by surprise.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Callable, Iterable
from pathlib import Path

TOKEN_ENV = "WAJI_TELEGRAM_TOKEN"
CHATS_ENV = "WAJI_TELEGRAM_CHATS"
API_BASE = "https://api.telegram.org"
POLL_TIMEOUT_S = 30
HTTP_TIMEOUT_S = 15
TAIL_LINES = 20
MAX_MESSAGE_CHARS = 3900  # Telegram's limit is 4096
MAX_TASK_CHARS = 2000
BACKOFF_START_S = 1.0
BACKOFF_MAX_S = 30.0
MARK = "[redacted]"

HELP = (
    "Send me a task in plain words and Waji runs it on the computer.\n"
    "/status - idle or running, and the current task\n"
    "/stop - stop the running task\n"
    "/shot - a screenshot of the screen now\n"
    "/help - this message"
)


class TelegramError(RuntimeError):
    """A failed Bot API call. The message never contains the bot token."""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


class RemoteSetupError(RuntimeError):
    """The remote cannot start (no token, no allowed chats, bad ids)."""


class ScreenshotUnavailable(RuntimeError):
    pass


def redact_token(text: str, token: str | None) -> str:
    """Remove the bot token (and its numeric-id-free secret half) from text."""
    text = str(text)
    if token:
        text = text.replace(token, MARK)
        _, _, secret = token.partition(":")
        if len(secret) >= 8:
            text = text.replace(secret, MARK)
    return text


# ---------------------------------------------------------------- HTTP layer
class TelegramAPI:
    """The few Bot API calls the remote needs, over urllib. Tests replace this
    with a fake that has the same methods."""

    def __init__(self, token: str, base: str = API_BASE):
        if not token:
            raise RemoteSetupError(f"no bot token: set {TOKEN_ENV}")
        self._token = token
        self._base = base.rstrip("/")

    def _url(self, method: str) -> str:
        return f"{self._base}/bot{self._token}/{method}"

    def _send(self, req: urllib.request.Request, timeout: float):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = json.loads(exc.read() or b"{}").get("description", "")
            except Exception:
                pass
            msg = f"Telegram API error {exc.code}" + (f": {detail}" if detail else "")
            raise TelegramError(redact_token(msg, self._token), exc.code) from None
        except (urllib.error.URLError, OSError, ValueError) as exc:
            reason = getattr(exc, "reason", exc)
            raise TelegramError(redact_token(f"network error: {reason}", self._token)) from None
        try:
            data = json.loads(body)
        except ValueError:
            raise TelegramError("Telegram API returned a reply that is not JSON") from None
        if not data.get("ok"):
            msg = f"Telegram API error: {data.get('description', 'unknown')}"
            raise TelegramError(redact_token(msg, self._token), data.get("error_code"))
        return data.get("result")

    def call(self, method: str, params: dict | None = None, timeout: float = HTTP_TIMEOUT_S):
        body = json.dumps(params or {}).encode()
        req = urllib.request.Request(
            self._url(method), data=body, headers={"Content-Type": "application/json"}, method="POST"
        )
        return self._send(req, timeout)

    def get_updates(self, offset: int | None, timeout: int = POLL_TIMEOUT_S) -> list[dict]:
        params: dict = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        return self.call("getUpdates", params, timeout=timeout + HTTP_TIMEOUT_S) or []

    def send_message(self, chat_id: int, text: str) -> None:
        self.call("sendMessage", {"chat_id": chat_id, "text": text[:MAX_MESSAGE_CHARS]})

    def send_photo(self, chat_id: int, data: bytes, filename: str = "screen.jpg", caption: str = "") -> None:
        body, content_type = encode_multipart(
            {"chat_id": str(chat_id), "caption": caption[:1000]}, "photo", filename, data
        )
        req = urllib.request.Request(
            self._url("sendPhoto"), data=body, headers={"Content-Type": content_type}, method="POST"
        )
        self._send(req, 60)


def encode_multipart(fields: dict[str, str], file_field: str, filename: str, data: bytes) -> tuple[bytes, str]:
    """A multipart/form-data body with text fields and one file."""
    boundary = "waji" + secrets.token_hex(16)
    lines: list[bytes] = []
    for name, value in fields.items():
        if value == "":
            continue
        lines += [
            f"--{boundary}".encode(),
            f'Content-Disposition: form-data; name="{name}"'.encode(),
            b"",
            str(value).encode("utf-8"),
        ]
    ctype = "image/png" if filename.lower().endswith(".png") else "image/jpeg"
    lines += [
        f"--{boundary}".encode(),
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"'.encode(),
        f"Content-Type: {ctype}".encode(),
        b"",
        data,
        f"--{boundary}--".encode(),
        b"",
    ]
    return b"\r\n".join(lines), f"multipart/form-data; boundary={boundary}"


# ---------------------------------------------------------------- screenshot
def take_screenshot() -> tuple[bytes, str]:
    """(image bytes, file name) of the main display. Uses Waji's own capture
    backend, then `screencapture` on macOS; raises ScreenshotUnavailable."""
    try:
        from ..capture.backends import make_backend
        from ..capture.displays import pick_display
        from ..capture.gate import encode_jpeg

        img = make_backend("auto").grab(pick_display(1), 1920)
        return encode_jpeg(img, 80), "screen.jpg"
    except Exception as exc:
        first = f"{type(exc).__name__}: {exc}"
    if sys.platform == "darwin":
        fd, name = tempfile.mkstemp(suffix=".jpg", prefix="waji-shot-")
        os.close(fd)
        path = Path(name)
        try:
            subprocess.run(["screencapture", "-x", "-t", "jpg", str(path)], capture_output=True, timeout=20)
            data = path.read_bytes()
            if data:
                return data, "screen.jpg"
        except Exception:
            pass
        finally:
            path.unlink(missing_ok=True)
    raise ScreenshotUnavailable(f"no screenshot on this computer ({first[:200]})")


# ---------------------------------------------------------------- processes
def spawn_task(argv: list[str]):
    """Start a task subprocess with stdout+stderr merged, text lines."""
    env = {k: v for k, v in os.environ.items() if k != TOKEN_ENV}
    return subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


def task_argv(task: str, live: bool = False, config: str | None = None) -> list[str]:
    cmd = [sys.executable, "-m", "waji", "run"]
    if config:
        cmd += ["--config", config]
    cmd += ["--text", task]
    if live:
        cmd += ["--live", "--yes-live"]
    return cmd


def parse_chat_ids(values: Iterable[str]) -> set[int]:
    ids: set[int] = set()
    for value in values:
        for part in str(value).split(","):
            part = part.strip()
            if not part:
                continue
            try:
                ids.add(int(part))
            except ValueError:
                raise RemoteSetupError(f"not a chat id: {part!r} (chat ids are whole numbers)") from None
    return ids


def _start_thread(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, name="waji-remote-task", daemon=True).start()


# ---------------------------------------------------------------- the bot
class TelegramRemote:
    def __init__(
        self,
        api,
        allowed: set[int],
        *,
        live: bool = False,
        token: str | None = None,
        config: str | None = None,
        spawn: Callable[[list[str]], object] = spawn_task,
        screenshot: Callable[[], tuple[bytes, str]] = take_screenshot,
        start_thread: Callable[[Callable[[], None]], None] = _start_thread,
        sleep: Callable[[float], None] = time.sleep,
        out: Callable[[str], None] = print,
    ):
        self.api = api
        self.allowed = set(allowed)
        self.live = live
        self.config = config
        self._token = token
        self._spawn = spawn
        self._screenshot = screenshot
        self._start_thread = start_thread
        self._sleep = sleep
        self._out = out
        self._lock = threading.Lock()
        self._proc = None
        self._task: str | None = None
        self._chat: int | None = None
        self._started = 0.0
        self._stopped = False
        self._told: set[int] = set()
        self.offset: int | None = None

    # -- output helpers (every line is scrubbed of the token)
    def log(self, text: str) -> None:
        self._out(redact_token(text, self._token))

    def reply(self, chat_id: int, text: str) -> None:
        try:
            self.api.send_message(chat_id, redact_token(text, self._token))
        except TelegramError as exc:
            self.log(f"could not send a message: {exc}")

    def send_shot(self, chat_id: int, caption: str = "") -> None:
        try:
            data, name = self._screenshot()
        except ScreenshotUnavailable as exc:
            self.reply(chat_id, f"(screenshot skipped: {exc})")
            return
        except Exception as exc:
            self.reply(chat_id, f"(screenshot skipped: {type(exc).__name__})")
            return
        try:
            self.api.send_photo(chat_id, data, name, caption)
        except TelegramError as exc:
            self.log(f"could not send a screenshot: {exc}")

    # -- state
    @property
    def busy(self) -> bool:
        with self._lock:
            return self._proc is not None

    def status_text(self) -> str:
        with self._lock:
            if self._proc is None:
                return "idle" + (" (LIVE mode)" if self.live else " (dry run mode)")
            secs = int(time.monotonic() - self._started)
            return f"running for {secs // 60}m {secs % 60}s: {self._task}"

    # -- updates
    def handle_update(self, update: dict) -> None:
        msg = update.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        text = msg.get("text")
        if chat_id is None or not isinstance(text, str):
            return
        if chat_id not in self.allowed:
            if chat_id not in self._told:
                self._told.add(chat_id)
                self.reply(
                    chat_id,
                    f"Not allowed. This chat's id is {chat_id}. To allow it, add it to {CHATS_ENV} "
                    f"or start the remote with --allow {chat_id}.",
                )
                self.log(f"ignored a message from chat {chat_id} (not allowed)")
            return
        text = text.strip()
        if not text:
            return
        if text.startswith("/"):
            command = text.split()[0].split("@")[0].lower()
            match command:
                case "/start" | "/help":
                    self.reply(chat_id, HELP)
                case "/status":
                    self.reply(chat_id, self.status_text())
                case "/stop":
                    self.stop(chat_id)
                case "/shot":
                    self.send_shot(chat_id)
                case _:
                    self.reply(chat_id, f"unknown command {command}\n\n{HELP}")
            return
        self.start_task(chat_id, text)

    def start_task(self, chat_id: int, task: str) -> None:
        if len(task) > MAX_TASK_CHARS:
            self.reply(chat_id, f"that task is too long (up to {MAX_TASK_CHARS} characters)")
            return
        with self._lock:
            if self._proc is not None:
                busy = True
            else:
                busy = False
                argv = task_argv(task, self.live, self.config)
                try:
                    proc = self._spawn(argv)
                except Exception as exc:
                    proc = None
                    error = f"could not start the task: {type(exc).__name__}: {exc}"
                if proc is not None:
                    self._proc, self._task, self._chat = proc, task, chat_id
                    self._started = time.monotonic()
                    self._stopped = False
        if busy:
            self.reply(chat_id, "busy, send /stop first")
            return
        if proc is None:
            self.reply(chat_id, error)
            return
        mode = "LIVE" if self.live else "dry run"
        self.log(f"task from chat {chat_id} ({mode}): {task}")
        self.reply(chat_id, f"started ({mode}): {task}")
        self._start_thread(lambda: self._watch(proc))

    def stop(self, chat_id: int) -> None:
        with self._lock:
            proc = self._proc
            if proc is not None:
                self._stopped = True
        if proc is None:
            self.reply(chat_id, "nothing is running")
            return
        try:
            proc.terminate()
        except Exception as exc:
            self.reply(chat_id, f"could not stop it: {type(exc).__name__}")
            return
        self.reply(chat_id, "stopping the task")

    def _watch(self, proc) -> None:
        """Read the task's output until it exits, then report back."""
        tail: deque[str] = deque(maxlen=TAIL_LINES)
        try:
            for line in proc.stdout or ():
                tail.append(line.rstrip("\n"))
        except Exception:
            pass
        try:
            code = proc.wait()
        except Exception:
            code = None
        with self._lock:
            task, chat_id, stopped = self._task, self._chat, self._stopped
            self._proc = self._task = self._chat = None
        if chat_id is None:
            return
        from ..redact import redact

        output = redact(redact_token("\n".join(tail), self._token)).strip()
        if stopped:
            head = "stopped"
        elif code == 0:
            head = "done"
        else:
            head = f"finished with exit code {code}"
        body = f"{head}: {task}"
        if output:
            room = MAX_MESSAGE_CHARS - len(body) - 4
            body += "\n\n" + (output[-room:] if room > 0 else "")
        self.log(f"task {head}")
        self.reply(chat_id, body)
        self.send_shot(chat_id, caption=f"screen after: {task}"[:200])

    # -- polling
    def skip_backlog(self) -> None:
        """Drop messages sent while the remote was not running."""
        updates = self.api.get_updates(-1, timeout=0)
        if updates:
            self.offset = max(u.get("update_id", 0) for u in updates) + 1

    def poll_once(self) -> None:
        updates = self.api.get_updates(self.offset, timeout=POLL_TIMEOUT_S)
        for update in updates:
            uid = update.get("update_id")
            if isinstance(uid, int):
                self.offset = max(self.offset or 0, uid + 1)
            try:
                self.handle_update(update)
            except Exception as exc:
                self.log(f"error handling a message: {type(exc).__name__}: {exc}")

    def run_forever(self, should_stop: Callable[[], bool] = lambda: False) -> int:
        delay = BACKOFF_START_S
        skipped = False
        while not should_stop():
            try:
                if not skipped:
                    self.skip_backlog()
                    skipped = True
                self.poll_once()
                delay = BACKOFF_START_S
            except TelegramError as exc:
                if exc.code == 401:
                    self.log(f"the bot token was rejected ({exc}); check {TOKEN_ENV}")
                    return 2
                self.log(f"{exc}; retrying in {delay:.0f}s")
                self._sleep(delay)
                delay = min(delay * 2, BACKOFF_MAX_S)
        return 0

    def shutdown(self) -> None:
        with self._lock:
            proc = self._proc
            self._stopped = True
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass


# ---------------------------------------------------------------- CLI
NO_ALLOWLIST = (
    "refusing to start: no chats are allowed to use the remote.\n"
    "To find your chat id, run: waji remote telegram --find-id\n"
    "then send /start to your bot. It replies with your chat id and does nothing else.\n"
    f"Then allow it: export {CHATS_ENV}=<id>  (or pass --allow <id>)"
)


def add_parser(sub) -> None:
    r = sub.add_parser("remote", help="control Waji from your phone (Telegram)")
    rsub = r.add_subparsers(dest="remote_cmd", required=True)
    t = rsub.add_parser(
        "telegram",
        help=f"run a Telegram bot that takes tasks from allowed chats (token in {TOKEN_ENV})",
    )
    t.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="ID",
        help=f"a chat id that may send tasks (repeatable; also {CHATS_ENV}=id1,id2)",
    )
    t.add_argument("--live", action="store_true", help="tasks really control the computer (default: dry run)")
    t.add_argument("--find-id", action="store_true", help="only reply to each chat with its id; run nothing")
    t.add_argument("--config", help="TOML config path passed to each task")
    t.set_defaults(func=cmd_remote)


def cmd_remote(args, *, env=None, api_factory=TelegramAPI, out=print, err=None) -> int:
    env = os.environ if env is None else env
    err = err or (lambda line: print(line, file=sys.stderr))
    token = (env.get(TOKEN_ENV) or "").strip()
    if not token:
        err(
            f"error: no bot token. Create a bot with @BotFather in Telegram, then: export {TOKEN_ENV}=<token>\n"
            "(the token is read from the environment only, never from the command line)"
        )
        return 2
    try:
        allowed = parse_chat_ids([env.get(CHATS_ENV, ""), *args.allow])
    except RemoteSetupError as exc:
        err(f"error: {exc}")
        return 2
    if args.find_id:
        allowed = set()
    elif not allowed:
        err(NO_ALLOWLIST)
        return 2
    try:
        api = api_factory(token)
    except RemoteSetupError as exc:
        err(f"error: {redact_token(str(exc), token)}")
        return 2
    config = str(Path(args.config).expanduser().resolve()) if getattr(args, "config", None) else None
    remote = TelegramRemote(api, allowed, live=args.live and not args.find_id, token=token, config=config, out=out)
    if args.find_id:
        out("find-id mode: send /start to your bot; it replies with your chat id. Ctrl-C to quit.")
    else:
        mode = "LIVE" if remote.live else "dry run"
        out(f"Telegram remote running ({mode}); allowed chats: {', '.join(str(i) for i in sorted(allowed))}")
        if remote.live:
            err(
                "warning: LIVE mode. Tasks sent from your phone will control this computer's mouse and "
                "keyboard with no one here to confirm. Anyone holding an allowed chat can do this. "
                "Press Esc twice at the computer to stop a task, or send /stop."
            )
        else:
            out("tasks run as dry runs (they print what they would do); add --live to act")
        out("Ctrl-C to quit.")
    try:
        return remote.run_forever()
    except KeyboardInterrupt:
        out("stopping the remote")
        return 0
    finally:
        remote.shutdown()
