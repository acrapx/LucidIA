# Generic control of one background process: its run file (pid, options, command), starting it detached, stopping
# it, telling whether it is alive and still the same program, port checks, the end of its log. Knows no service.
import json
import os
import signal
import socket
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

START_MARK = "--- lucidia start "  # line written in the log before each start: the tail of a run begins after it


#### [Run] ####
@dataclass
class Run:
    """What a run file holds. `options` is None for a file written by an older LucidIA (the pid only)."""
    pid: int
    options: dict | None = None
    started_at: str | None = None  # ISO 8601, UTC
    argv: list[str] = field(default_factory=list)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


#### [read_run] ####
def read_run(path: Path) -> Run | None:
    """The run file, None when there is none or it cannot be read. A bare pid (older LucidIA) is read too."""
    try:
        text = path.read_text().strip()
        mtime = path.stat().st_mtime
    except (FileNotFoundError, OSError):
        return None
    if text.startswith("{"):
        try:
            data = json.loads(text)
            return Run(int(data["pid"]), data.get("options"), data.get("started_at"), data.get("argv") or [])
        except (ValueError, KeyError, TypeError):
            return None
    try:  # the file of an older LucidIA: written at start, so its date is the start
        return Run(int(text), None, datetime.fromtimestamp(mtime, timezone.utc).isoformat(timespec="seconds"))
    except ValueError:
        return None


#### [write_run] ####
def write_run(path: Path, run: Run) -> None:
    """Write the run file at once (a reader never sees half of it)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"pid": run.pid, "started_at": run.started_at, "options": run.options, "argv": run.argv}))
    tmp.replace(path)


#### [remove_run] ####
def remove_run(path: Path, pid: int | None = None) -> None:
    """Delete the run file. With `pid`: only while it still names that process (a newer start keeps its file)."""
    if pid is not None:
        run = read_run(path)
        if run is None or run.pid != pid:
            return
    path.unlink(missing_ok=True)


#### [alive] ####
def alive(pid: int) -> bool:
    """Is the process there. A child of this process that has exited is reaped here, so it never lingers as a zombie
    (which the system still reports as there)."""
    try:
        done, _ = os.waitpid(pid, os.WNOHANG)
        if done:
            return False
    except ChildProcessError:  # not a child of this process: the usual case
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # there, owned by someone else
        return True
    return True


#### [command_args] ####
def command_args(pid: int) -> list[str] | None:
    """The arguments of a running process, None when they cannot be read (gone, a zombie, not allowed). Exact on
    Linux; elsewhere split on spaces (`ps` joins them), enough to recognize a program by its file names."""
    if Path("/proc/self").exists():  # Linux: NUL between arguments, so a path with spaces stays whole
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return None
        return [a.decode(errors="replace") for a in raw.split(b"\0") if a] or None
    try:  # macOS, BSD
        out = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.split() or None


#### [rotate] ####
LOG_LIMIT = 10 * 1024 * 1024  # bytes: a log bigger than this when its program starts is moved aside


def rotate(log_file: Path, limit: int = LOG_LIMIT) -> bool:
    """Move a log grown past `limit` to <name>.1, the previous .1 dropped: two files at most per program. True when moved."""
    try:
        if log_file.stat().st_size <= limit:
            return False
    except FileNotFoundError:
        return False
    log_file.replace(log_file.with_name(log_file.name + ".1"))
    return True


#### [spawn] ####
def spawn(argv: list[str], log_file: Path) -> int:
    """Start `argv` in the background, in a session of its own: it outlives whoever started it (the dashboard can
    restart itself, a proxy started from the dashboard keeps running when the dashboard stops). Its output is appended
    to `log_file`, after a start line; a log grown too big is moved aside first (rotate). Return its pid."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    rotate(log_file)
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}  # output written to the log live, not on exit
    with open(log_file, "ab") as log:
        log.write(f"\n{START_MARK}{now_iso()}: {' '.join(argv)}\n".encode())
        log.flush()
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True, close_fds=True, env=env)
    return proc.pid


#### [terminate] ####
def terminate(pid: int, timeout: float) -> None:
    """SIGTERM (a clean stop), then SIGKILL if it is still there after `timeout` seconds."""
    for sig, wait in ((signal.SIGTERM, timeout), (signal.SIGKILL, 2.0)):
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            return
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if not alive(pid):
                return
            time.sleep(0.1)


#### [listening] ####
def listening(host: str, port: int, timeout: float = 0.5) -> bool:
    """Does something accept connections on host:port. A listener on every interface is reached on 127.0.0.1."""
    if host in ("", "0.0.0.0", "::"):
        host = "127.0.0.1"
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


#### [log_tail] ####
def log_tail(path: Path, lines: int = 8) -> list[str]:
    """The last lines a run printed: after the last start line of the log, at most `lines`."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 64 * 1024))
            text = f.read().decode(errors="replace")
    except OSError:
        return []
    start = text.rfind(START_MARK)
    if start >= 0:
        text = text[text.find("\n", start) + 1:]
    return [line for line in text.splitlines() if line.strip()][-lines:]
