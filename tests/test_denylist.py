import pytest

from desktop_hands import denylist as dl
from desktop_hands.denylist import (REDACTED, REFUSE_NO_CAPTURE, Config, ConfigError, Denylist,
                                    load_config)
from desktop_hands.windows import list_windows
from tests.fakes import FakeWin32, FakeWindow

EXPLORER = dict(process="explorer.exe", class_name="CabinetWClass", pid=900)
# A confidential folder name, as a user would add it in config.toml.
PRIVATE = Config(no_capture_patterns=dl.NO_CAPTURE_PATTERNS + ("private-folder",))


def _deny(windows, explorer=None, config=None):
    api = FakeWin32(windows, explorer=explorer)
    return api, Denylist(api, config or PRIVATE)


def test_folder_names_come_from_config_not_the_code():
    window = [FakeWindow(1, title="notes - private-folder - Notepad", process="notepad.exe")]
    assert not _deny(window, config=Config())[1].is_confidential(1, {})
    assert _deny(window)[1].is_confidential(1, {})


# --- NO-CAPTURE detection -----------------------------------------------------------------

@pytest.mark.parametrize("process", ["KeePass.exe", "KeePassXC.exe", "Bitwarden.exe", "1Password.exe"])
def test_password_manager_processes(process):
    _, d = _deny([FakeWindow(1, title="Vault", process=process)])
    assert d.is_confidential(1, {})


@pytest.mark.parametrize("title", [
    "Passwords - Personal - Microsoft Edge",          # browser password pages
    "Contraseñas - Personal - Microsoft Edge",        # Spanish UI
    "Wallet - Personal - Microsoft Edge",
    "Google Password Manager - Google Chrome",
    "Database.kdbx - KeePass",                        # matched by title even without the process
    "My Vault | Bitwarden", "LastPass", "Dashlane", "NordPass", "Proton Pass", "Enpass",
    "RoboForm", "Keeper Password Manager",
    "notes - private-folder - Visual Studio Code",
])
def test_confidential_titles(title):
    _, d = _deny([FakeWindow(1, title=title, process="msedge.exe")])
    assert d.is_confidential(1, {})


def test_ordinary_window_is_not_confidential():
    _, d = _deny([FakeWindow(1, title="Weather - Bing - Microsoft Edge", process="msedge.exe")])
    assert not d.is_confidential(1, {})


def test_explorer_matched_by_real_path_not_title():
    # The title shows only the last folder; the path reveals the confidential parent.
    url = "file:///D:/work/x/projects/private-folder/sub"
    _, d = _deny([FakeWindow(1, title="sub", **EXPLORER)], explorer={1: [url]})
    assert d.is_confidential(1, d.explorer_paths())


def test_explorer_ordinary_path_is_not_confidential():
    _, d = _deny([FakeWindow(1, title="Downloads", **EXPLORER)],
                 explorer={1: ["file:///C:/Users/x/Downloads"]})
    assert not d.is_confidential(1, d.explorer_paths())


def test_explorer_any_confidential_tab_counts():
    tabs = ["file:///C:/Users/x/Downloads", "file:///D:/a/private-folder"]
    _, d = _deny([FakeWindow(1, title="Downloads", **EXPLORER)], explorer={1: tabs})
    assert d.is_confidential(1, d.explorer_paths())


@pytest.mark.parametrize("explorer", [
    {1: [""]},           # Home / This PC: no file path, but lists recent files
    {1: ["shell:::{X}"]},
    {},                  # window not listed by the Shell
])
def test_explorer_unknown_location_fails_closed(explorer):
    _, d = _deny([FakeWindow(1, title="Home", **EXPLORER)], explorer=explorer)
    assert d.is_confidential(1, d.explorer_paths())


def test_explorer_shell_failure_fails_closed():
    api, d = _deny([FakeWindow(1, title="Downloads", **EXPLORER)],
                   explorer={1: ["file:///C:/Users/x/Downloads"]})
    api.shell_fails = True
    assert d.explorer_paths() is None
    assert d.is_confidential(1, None)


def test_config_patterns_apply_to_titles_and_paths():
    config = Config(no_capture_patterns=dl.NO_CAPTURE_PATTERNS + ("mybank",))
    _, d = _deny([FakeWindow(1, title="MyBank Online - Edge", process="msedge.exe"),
                  FakeWindow(2, title="2026", **EXPLORER)],
                 explorer={2: ["file:///D:/MyBank/2026"]}, config=config)
    assert d.is_confidential(1, d.explorer_paths()) and d.is_confidential(2, d.explorer_paths())


# --- screenshot refusal -------------------------------------------------------------------

def test_screenshot_refused_while_confidential_visible():
    _, d = _deny([FakeWindow(1, title="Weather"), FakeWindow(2, title="x", process="KeePassXC.exe")])
    assert d.no_capture_refusal() == REFUSE_NO_CAPTURE


@pytest.mark.parametrize("state", [{"minimized": True}, {"visible": False}, {"cloaked": True}])
def test_hidden_confidential_window_does_not_block(state):
    _, d = _deny([FakeWindow(1, title="Weather"),
                  FakeWindow(2, title="x", process="KeePass.exe", **state)])
    assert d.no_capture_refusal() is None


def test_untitled_or_tool_password_window_still_blocks():
    _, d = _deny([FakeWindow(2, title="", process="Bitwarden.exe", tool=True)])
    assert d.no_capture_refusal() == REFUSE_NO_CAPTURE


def test_refusal_never_quotes_the_title():
    _, d = _deny([FakeWindow(2, title="Passwords - secret.example", process="msedge.exe")])
    assert "secret" not in d.no_capture_refusal()


# --- list_windows redaction ---------------------------------------------------------------

def test_list_windows_redacts_confidential_titles():
    api, d = _deny([
        FakeWindow(1, title="Weather - Microsoft Edge", process="msedge.exe"),
        FakeWindow(2, title="Database.kdbx - KeePassXC", process="KeePassXC.exe", minimized=True),
        FakeWindow(3, title="sub", **EXPLORER),
    ], explorer={3: ["file:///D:/x/private-folder/sub"]})
    rows = {w["id"]: w for w in list_windows(api, d)}
    assert rows[1]["title"] == "Weather - Microsoft Edge" and rows[1]["no_capture"] is False
    assert rows[2]["title"] == REDACTED and rows[2]["no_capture"] is True  # even minimized
    assert rows[3]["title"] == REDACTED and rows[3]["no_capture"] is True
    assert rows[2]["process"] == "KeePassXC.exe"  # Claude still knows what is there


# --- NO-INPUT -----------------------------------------------------------------------------

@pytest.mark.parametrize("process,rule", sorted(dl.NO_INPUT_PROCESSES.items()))
def test_every_no_input_process(process, rule):
    _, d = _deny([FakeWindow(1, process=process.upper(), class_name="AnyClass")])
    assert d.no_input_refusal(1) == f"NO-INPUT: {rule} ({process.upper()})"


@pytest.mark.parametrize("class_name,rule", sorted(dl.NO_INPUT_CLASSES.items()))
def test_every_no_input_class(class_name, rule):
    _, d = _deny([FakeWindow(1, process="anything.exe", class_name=class_name)])
    assert d.no_input_refusal(1) == f"NO-INPUT: {rule}"


@pytest.mark.parametrize("process", ["msedge.exe", "notepad.exe"])
def test_demo_apps_accept_input(process):
    _, d = _deny([FakeWindow(1, process=process, class_name="Chrome_WidgetWin_1")])
    assert d.no_input_refusal(1) is None


def test_localized_title_alone_never_matches_no_input():
    _, d = _deny([FakeWindow(1, title="Administrador de tareas", process="notepad.exe")])
    assert d.no_input_refusal(1) is None


def test_unreadable_process_fails_closed():
    _, d = _deny([FakeWindow(1, process=None)])
    assert d.no_input_refusal(1) == "NO-INPUT: target process can't be identified"


@pytest.mark.parametrize("window", [
    FakeWindow(1, title="Database.kdbx", process="KeePass.exe"),
    FakeWindow(1, title="Vault", process="KeePassXC.exe"),
    FakeWindow(1, title="Contraseñas - Personal - Microsoft Edge", process="msedge.exe"),
    FakeWindow(1, title="x - private-folder - Notepad", process="notepad.exe"),
])
def test_no_capture_windows_are_no_input(window):
    _, d = _deny([window])
    assert d.no_input_refusal(1) == "NO-INPUT: password manager or confidential window"


def test_config_password_manager_is_no_input():
    config = Config(no_capture_processes=dl.NO_CAPTURE_PROCESSES | {"enpass.exe"})
    _, d = _deny([FakeWindow(1, title="Enpass", process="Enpass.exe")], config=config)
    assert d.no_input_refusal(1) == "NO-INPUT: password manager or confidential window"


def test_run_dialog_is_no_input():
    # The Run dialog is a #32770 dialog owned by explorer.exe.
    _, d = _deny([FakeWindow(1, process="explorer.exe", class_name="#32770")])
    assert d.no_input_refusal(1).startswith("NO-INPUT: Explorer/shell")


# --- config.toml --------------------------------------------------------------------------

def test_missing_config_gives_defaults(tmp_path):
    assert load_config(tmp_path / "nope.toml") == Config()


def test_config_adds_to_defaults(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[no_capture]\npatterns = ["MyBank"]\nprocesses = ["Enpass.exe"]\n'
                    '[no_input]\nprocesses = ["Slack.exe"]\n', encoding="utf-8-sig")
    c = load_config(path)
    assert "mybank" in c.no_capture_patterns and "password" in c.no_capture_patterns
    assert {"enpass.exe", "keepass.exe"} <= c.no_capture_processes
    assert c.no_input_processes["slack.exe"] == "config.toml"
    assert c.no_input_processes["explorer.exe"] == "Explorer/shell"  # defaults can't be removed


@pytest.mark.parametrize("text", [
    "not toml [",
    "[no_captur]\npatterns = ['x']\n",               # typo'd section
    "[no_capture]\npattern = ['x']\n",               # typo'd key
    "[no_capture]\npatterns = 'x'\n",                # not a list
    "[no_capture]\npatterns = ['']\n",               # empty pattern would match everything
    "[no_capture]\nprocesses = [1]\n",
    "no_capture = 3\n",
])
def test_malformed_config_fails_closed(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_server_refuses_to_start_on_bad_config(tmp_path, monkeypatch):
    from desktop_hands import server, settings_check

    path = tmp_path / "config.toml"
    path.write_text("[no_capture]\npattern = ['x']\n", encoding="utf-8")
    monkeypatch.setattr(settings_check, "settings_files", lambda *a, **k: [])
    monkeypatch.setattr(server, "load_config", lambda: load_config(path))
    with pytest.raises(SystemExit, match="unknown key 'pattern'"):
        server.main()
