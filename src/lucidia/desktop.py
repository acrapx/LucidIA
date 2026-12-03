# Opening a file of the stack page in the reader's text editor, on this machine (the dashboard listens on 127.0.0.1
# only). The default *text editor*, not the default application of the file's type: a script could be run, a .md
# opened by a notes app, a .ts by nothing at all. A folder opens in the file manager. LUCIDIA_EDITOR overrides the
# editor (a command: `code`, `kate`, `gnome-text-editor`...), the path is added after it.
import os
import shlex
import subprocess
import sys
from pathlib import Path

EDITOR_VAR = "LUCIDIA_EDITOR"


class NoEditor(RuntimeError):
    """No text editor found on this machine."""


# Editors that open a file at a line with `-g path:line` (VS Code and its forks). The others open it at the top.
GOTO_EDITORS = {"code", "code-insiders", "codium", "cursor"}


def open_path(path: Path, line: int | None = None) -> str:
    """Open `path` (checked by the caller) without waiting for it, at `line` when the editor takes one. Returns what
    opened it, for the page to say."""
    command, name = _command(path, line)
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return name


def _command(path: Path, line: int | None = None) -> tuple[list[str], str]:
    override = os.environ.get(EDITOR_VAR)
    if override and path.is_file():
        command = shlex.split(override)
        if line and Path(command[0]).name in GOTO_EDITORS:
            return [*command, "-g", f"{path}:{line}"], f"{override}, line {line}"
        return [*command, str(path)], override
    if sys.platform == "darwin":
        return (["open", "-t", str(path)], "your default text editor") if path.is_file() else (["open", str(path)], "Finder")
    if sys.platform == "win32":
        return (["notepad", str(path)], "Notepad") if path.is_file() else (["explorer", str(path)], "the Explorer")
    if path.is_dir():
        return ["xdg-open", str(path)], "your file manager"
    desktop = _text_editor()
    if desktop is None:
        raise NoEditor(f"No default text editor found (xdg-mime, text/plain). Set {EDITOR_VAR}, e.g. {EDITOR_VAR}=code.")
    return ["gio", "launch", str(desktop), str(path)], desktop.stem


def _text_editor() -> Path | None:
    """The desktop file of the default application for plain text (Linux, freedesktop)."""
    try:
        name = subprocess.run(["xdg-mime", "query", "default", "text/plain"], capture_output=True, text=True,
                              timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    if not name:
        return None
    home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    dirs = [home, *(os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")]
    return next((Path(d) / "applications" / name for d in dirs if d and (Path(d) / "applications" / name).is_file()), None)
