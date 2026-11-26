"""Denylists: NO-CAPTURE (password managers, confidential windows) and NO-INPUT.

Contract: docs/spec-safety.md, "Denylists". Pure logic over an `api` object, plus the stdlib-only
`config.toml` loader. Matching is by process and window class, never by a localized title alone;
title patterns only ever *add* protection (NO-CAPTURE), they never allow anything.
Refusal strings never quote a title or path: that would leak what NO-CAPTURE hides.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

CONFIG_PATH = Path.home() / ".desktop-hands" / "config.toml"
REDACTED = "[redacted]"
REFUSE_NO_CAPTURE = ("NO-CAPTURE: a password manager or confidential window is visible; "
                     "ask the user to minimize or close it")

# Password managers by process (lowercase). Others: `[no_capture] processes` in config.toml.
NO_CAPTURE_PROCESSES = frozenset({"keepass.exe", "keepassxc.exe", "bitwarden.exe", "1password.exe"})

# Case-insensitive substrings of window titles and Explorer paths. They catch browser password
# pages (no separate process) and password managers missing from the process list. Your own
# confidential folder or document names go in `[no_capture] patterns` in config.toml, never here.
NO_CAPTURE_PATTERNS = (
    "password", "contraseña", "wallet",
    "keepass", "bitwarden", "1password", "lastpass", "dashlane", "nordpass", "proton pass",
    "enpass", "roboform", "keeper",
)

# NO-INPUT by process (lowercase) → rule name.
NO_INPUT_PROCESSES = {
    "powershell.exe": "terminal", "pwsh.exe": "terminal", "cmd.exe": "terminal",
    "windowsterminal.exe": "terminal", "openconsole.exe": "terminal", "conhost.exe": "terminal",
    "code.exe": "VS Code", "code - insiders.exe": "VS Code",
    # The whole Explorer process: file windows, desktop, taskbar and the Run dialog.
    "explorer.exe": "Explorer/shell",
    "taskmgr.exe": "Task Manager",
    "startmenuexperiencehost.exe": "Start/search", "searchhost.exe": "Start/search",
    "searchapp.exe": "Start/search", "shellexperiencehost.exe": "Start/search",
}
# NO-INPUT by window class → rule name. Belt and braces for the process list.
NO_INPUT_CLASSES = {
    "ConsoleWindowClass": "terminal", "CASCADIA_HOSTING_WINDOW_CLASS": "terminal",
    "CabinetWClass": "Explorer/shell", "ExploreWClass": "Explorer/shell",
    "Shell_TrayWnd": "taskbar", "Shell_SecondaryTrayWnd": "taskbar",
    "Progman": "desktop", "WorkerW": "desktop",
    "TaskManagerWindow": "Task Manager",
}
EXPLORER_CLASSES = frozenset({"CabinetWClass", "ExploreWClass"})


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    no_capture_processes: frozenset[str] = NO_CAPTURE_PROCESSES
    no_capture_patterns: tuple[str, ...] = NO_CAPTURE_PATTERNS
    no_input_processes: dict[str, str] = field(default_factory=lambda: dict(NO_INPUT_PROCESSES))


_ALLOWED_KEYS = {"no_capture": {"patterns", "processes"}, "no_input": {"processes"}}


def load_config(path: Path = CONFIG_PATH) -> Config:
    """Defaults plus `config.toml` additions. Missing file = defaults. Anything malformed or
    unknown raises ConfigError (fail closed: a typo must not silently drop a protection)."""
    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return Config()
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"unreadable {path} ({exc})") from exc

    extra: dict[tuple[str, str], list[str]] = {}
    for section, body in data.items():
        if section not in _ALLOWED_KEYS or not isinstance(body, dict):
            raise ConfigError(f"{path}: unknown section [{section}]")
        for key, value in body.items():
            if key not in _ALLOWED_KEYS[section]:
                raise ConfigError(f"{path}: unknown key '{key}' in [{section}]")
            if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
                raise ConfigError(f"{path}: [{section}] {key} must be a list of non-empty strings")
            extra[(section, key)] = [v.strip().lower() for v in value]

    no_input = dict(NO_INPUT_PROCESSES)
    no_input.update({p: "config.toml" for p in extra.get(("no_input", "processes"), [])})
    return Config(
        no_capture_processes=NO_CAPTURE_PROCESSES | set(extra.get(("no_capture", "processes"), [])),
        no_capture_patterns=NO_CAPTURE_PATTERNS + tuple(extra.get(("no_capture", "patterns"), [])),
        no_input_processes=no_input,
    )


def _file_path(location_url: str) -> str:
    """`file:///D:/a%20b` → `d:/a b` (lowercase). Non-file or empty locations → ''."""
    if not location_url.lower().startswith("file:"):
        return ""
    return unquote(location_url[len("file:"):].lstrip("/")).lower()


class Denylist:
    def __init__(self, api, config: Config) -> None:
        self.api = api
        self.config = config

    def _matches(self, text: str) -> bool:
        text = text.lower()
        return any(p in text for p in self.config.no_capture_patterns)

    def explorer_paths(self) -> dict[int, list[str]] | None:
        """HWND → real paths of its tabs (lowercase; '' when not a file location). None if the
        Shell can't be read."""
        locations = self.api.explorer_locations()
        if locations is None:
            return None
        return {hwnd: [_file_path(u) for u in urls] for hwnd, urls in locations.items()}

    def is_confidential(self, hwnd: int, explorer: dict[int, list[str]] | None) -> bool:
        pid = self.api.pid(hwnd)
        process = (self.api.process_name(pid) or "").lower()
        if process in self.config.no_capture_processes:
            return True
        if self._matches(self.api.title(hwnd)):
            return True
        if self.api.class_name(hwnd) in EXPLORER_CLASSES:
            # Real path, not the title (the title shows only the last folder). Fail closed when
            # the Shell can't be read, the window isn't listed, or a tab has no file path (Home
            # and This PC list recent files).
            if explorer is None or hwnd not in explorer:
                return True
            return any(path == "" or self._matches(path) for path in explorer[hwnd])
        return False

    def no_capture_refusal(self) -> str | None:
        """Refuse captures while a confidential window is visible (not minimized) anywhere."""
        explorer = self.explorer_paths()
        api = self.api
        for hwnd in api.top_level_windows():
            if not api.is_visible(hwnd) or api.is_cloaked(hwnd) or api.is_minimized(hwnd):
                continue
            if self.is_confidential(hwnd, explorer):
                return REFUSE_NO_CAPTURE
        return None

    def no_input_refusal(self, hwnd: int) -> str | None:
        """Part of rule 5. Matched by process and class; an unreadable process fails closed."""
        rule = NO_INPUT_CLASSES.get(self.api.class_name(hwnd))
        if rule:
            return f"NO-INPUT: {rule}"
        process = self.api.process_name(self.api.pid(hwnd))
        if process is None:
            return "NO-INPUT: target process can't be identified"
        rule = self.config.no_input_processes.get(process.lower())
        if rule:
            return f"NO-INPUT: {rule} ({process})"
        # Every NO-CAPTURE window is NO-INPUT too (2026-11-21). Explorer windows never get
        # here (refused by class above), so no Shell lookup is needed: pass an empty map.
        if self.is_confidential(hwnd, {}):
            return "NO-INPUT: password manager or confidential window"
        return None
