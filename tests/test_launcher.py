import time

import pytest
from PySide6.QtCore import QCoreApplication
from test_certificate import CHANGED_OUTPUT

from krdpc.launcher import Launcher, explain_exit, sdl_takes_window_size
from krdpc.profile import Profile
from krdpc.sessionwindow import SessionWindow


def wait_for(condition, seconds=10):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        QCoreApplication.processEvents()
        time.sleep(0.01)


def fake_xfreerdp(tmp_path, body="exit 0"):
    script = tmp_path / "fake-xfreerdp"
    script.write_text(
        f'#!/bin/sh\necho "$@" > "{tmp_path}/args"\ncat > "{tmp_path}/stdin"\n{body}\n'
    )
    script.chmod(0o755)
    return str(script)


@pytest.fixture
def events():
    return {"started": [], "ended": [], "failed": [], "certificates": [], "rejected": []}


def make_launcher(store, find, events):
    launcher = Launcher(store, find_executable=find)
    launcher.started.connect(events["started"].append)
    launcher.ended.connect(events["ended"].append)
    launcher.failed.connect(lambda pid, msg: events["failed"].append((pid, msg)))
    launcher.certificate_untrusted.connect(lambda pid, info: events["certificates"].append(info))
    launcher.login_rejected.connect(events["rejected"].append)
    return launcher


def saved(store, **kwargs):
    return store.save(Profile(name="Dev", server="10.0.0.5", **kwargs))


def test_missing_xfreerdp_is_a_plain_message(qapp, store, events):
    launcher = make_launcher(store, lambda _name: None, events)
    launcher.connect_to(saved(store))
    assert events["failed"][0][1].startswith("xfreerdp was not found")
    assert launcher.active_count() == 0


def test_xfreerdp3_is_preferred_over_xfreerdp(qapp, store, tmp_path, events):
    asked = []

    def find(name):
        asked.append(name)
        return {"xfreerdp3": fake_xfreerdp(tmp_path), "xfreerdp": "/usr/bin/false"}[name]

    launcher = make_launcher(store, find, events)
    launcher.connect_to(saved(store))
    wait_for(lambda: events["ended"])
    assert asked[0] == "xfreerdp3"
    assert (tmp_path / "args").exists()  # the fake one ran, not /usr/bin/false


def test_plain_xfreerdp_is_used_when_there_is_no_xfreerdp3(qapp, store, tmp_path, events):
    launcher = make_launcher(
        store,
        lambda name: fake_xfreerdp(tmp_path) if name == "xfreerdp" else None,
        events,
    )
    launcher.connect_to(saved(store))
    wait_for(lambda: events["ended"])
    assert events["failed"] == []


def test_successful_connection(qapp, store, tmp_path, events):
    profile = saved(store, username="nick")
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path), events)
    launcher.connect_to(profile)
    wait_for(lambda: events["ended"])
    assert events["started"] == [profile.id] and events["failed"] == []
    assert "/args-from:stdin" in (tmp_path / "args").read_text()
    assert "/v:10.0.0.5" in (tmp_path / "stdin").read_text()
    assert store.get(profile.id).last_used != ""
    assert launcher.active_count() == 0


def test_the_password_goes_through_the_pipe_and_not_the_arguments(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path), events)
    profile = saved(store, username="nick", gateway_server="gw")
    launcher.connect_to(profile, "s3cret", "gwpass")
    wait_for(lambda: events["ended"])
    piped = (tmp_path / "stdin").read_text().splitlines()
    assert "/p:s3cret" in piped
    assert "/gateway:g:gw,p:gwpass" in piped
    assert "/u:nick" in piped
    argv = (tmp_path / "args").read_text()
    assert "s3cret" not in argv and "gwpass" not in argv
    assert argv.split() == ["/args-from:stdin"]


def test_a_password_with_a_line_break_never_starts_anything(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path), events)
    launcher.connect_to(saved(store), "a\nb")
    assert "line break" in events["failed"][0][1]
    assert not (tmp_path / "args").exists()


CERTIFICATE_OUTPUT = """echo 'Certificate details for 192.0.2.10:3389 (RDP-Server):'
echo '        Subject:     C = XX, O = Example'
echo '        Issuer:      C = XX, O = Example'
echo '        Valid from:  Jul 27 21:49:36 2026 GMT'
echo '        Valid to:    Jul 28 21:49:36 2026 GMT'
echo '        Thumbprint:  ab:cd:ef:01:23:45:67:89:ab:cd:ef:01:23:45:67:89:ab:cd:ef:01:23:45:67:89:ab:cd:ef:01:23:45:67:89'
exit 143"""  # noqa: E501


def test_an_untrusted_certificate_is_reported_instead_of_a_failure(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, CERTIFICATE_OUTPUT), events)
    profile = saved(store)
    launcher.connect_to(profile)
    wait_for(lambda: events["certificates"])
    assert events["certificates"][0].thumbprint == "abcdef0123456789" * 4
    assert events["failed"] == []


def test_a_certificate_question_nobody_can_answer_is_asked_by_krdpc(qapp, store, tmp_path, events):
    # xfreerdp 3.34 prints the question and then waits, never exiting by itself.
    body = (
        f"cat <<'EOF'\n{CHANGED_OUTPUT}Do you trust the above certificate? (Y/T/N) \nEOF\nsleep 30"
    )
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, body), events)
    launcher.connect_to(saved(store))
    wait_for(lambda: events["certificates"], seconds=5)
    assert events["certificates"][0].changed is True
    wait_for(lambda: launcher.active_count() == 0, seconds=5)
    assert events["failed"] == [] and events["ended"] == []


def test_a_refused_sign_in_is_reported(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, "exit 134"), events)
    profile = saved(store)
    launcher.connect_to(profile, "wrong")
    wait_for(lambda: events["failed"])
    assert events["rejected"] == [profile.id]
    assert "Sign-in failed" in events["failed"][0][1]


KRDP_REFUSAL = """echo 'Terminate with (null) due to ERROR_INFO ERRINFO_RPC_INITIATED_DISCONNECT [0x00000001]'
exit 1"""  # noqa: E501


def test_krdp_ending_the_session_at_once_counts_as_a_refused_sign_in(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, KRDP_REFUSAL), events)
    profile = saved(store)
    launcher.connect_to(profile, "wrong")
    wait_for(lambda: events["failed"])
    assert events["rejected"] == [profile.id]
    assert "password may be wrong" in events["failed"][0][1]


def test_a_late_disconnect_by_the_server_is_not_a_refused_sign_in(
    qapp, store, tmp_path, events, monkeypatch
):
    monkeypatch.setattr("krdpc.launcher._SIGN_IN_SECONDS", -1)
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, KRDP_REFUSAL), events)
    launcher.connect_to(saved(store), "right")
    wait_for(lambda: events["failed"])
    assert events["rejected"] == []
    assert "disconnected" in events["failed"][0][1]


def test_a_plain_disconnect_is_not_a_refused_sign_in(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, "exit 1"), events)
    launcher.connect_to(saved(store), "right")
    wait_for(lambda: events["failed"])
    assert events["rejected"] == []


def test_other_failures_are_not_sign_in_refusals(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, "exit 131"), events)
    launcher.connect_to(saved(store))
    wait_for(lambda: events["failed"])
    assert events["rejected"] == []


SDL_WINDOW_CLOSED = """echo '[INFO][com.freerdp.client.common] - [client_auto_reconnect_ex]: Network disconnect!'
exit 145"""  # noqa: E501


def test_closing_the_sdl_window_ends_the_session_quietly(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, SDL_WINDOW_CLOSED), events)
    profile = saved(store)
    launcher.connect_to(profile)
    wait_for(lambda: events["ended"] or events["failed"])
    assert events["ended"] == [profile.id]
    assert events["failed"] == []


def test_a_cancel_before_the_session_started_is_still_reported(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, "exit 145"), events)
    launcher.connect_to(saved(store))
    wait_for(lambda: events["ended"] or events["failed"])
    assert events["ended"] == []
    assert "cancelled" in events["failed"][0][1]


def test_normal_exit_codes_do_not_complain(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, "exit 11"), events)
    launcher.connect_to(saved(store))
    wait_for(lambda: events["ended"] or events["failed"])
    assert events["failed"] == []


def test_failure_explains_the_code_and_shows_the_output(qapp, store, tmp_path, events):
    body = 'echo "connect failed: no route" >&2\nexit 131'
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, body), events)
    profile = saved(store)
    launcher.connect_to(profile)
    wait_for(lambda: events["failed"])
    pid, message = events["failed"][0]
    assert pid == profile.id
    assert "Could not connect" in message
    assert "connect failed: no route" in message
    assert events["ended"] == []


def test_a_crash_is_reported(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, "kill -9 $$"), events)
    launcher.connect_to(saved(store))
    wait_for(lambda: events["failed"])
    assert "stopped unexpectedly" in events["failed"][0][1]


def test_bad_extra_arguments_never_start_anything(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path), events)
    launcher.connect_to(saved(store, extra_arguments='"oops'))
    assert "extra arguments" in events["failed"][0][1]
    assert not (tmp_path / "args").exists()


# What FreeRDP 3.33.1 prints when it cannot parse an option (exit 22, 23 or 24).
_UNKNOWN_OPTION = (
    "[21:32:25:930] [4:00000004] [ERROR][com.winpr.commandline] - [CommandLineParseArgumentsA]:"
    " Failed at index 2 [<censored>]: Unexpected keyword"
)
_BAD_VALUE = (
    "[21:32:25:966] [10:0000000a] [ERROR][com.freerdp.client.common.cmdline] -"
    " [parse_command_line]: Command line parsing failed at 'sec' value 'bogus' [-1002]"
)
_USAGE = "\nxfreerdp - A Free Remote Desktop Protocol Implementation\nSee www.freerdp.com for more"


@pytest.mark.parametrize(
    ("printed", "code", "shown"),
    [
        (_UNKNOWN_OPTION + _USAGE, 23, "Unexpected keyword"),
        (_UNKNOWN_OPTION + _USAGE, 24, "Unexpected keyword"),
        (_BAD_VALUE + _USAGE, 22, "value 'bogus'"),
        (_USAGE, 255, None),
    ],
)
def test_an_option_freerdp_cannot_parse_is_reported_as_one(
    qapp, store, tmp_path, events, printed, code, shown
):
    (tmp_path / "printed").write_text(printed + "\n")
    body = f'cat "{tmp_path}/printed" >&2\nexit {code}'
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, body), events)
    launcher.connect_to(saved(store, extra_arguments="/bogus-option"))
    wait_for(lambda: events["failed"])
    message = events["failed"][0][1]
    assert message.startswith("FreeRDP did not understand one of the options.")
    assert "licensing" not in message
    assert "Free Remote Desktop Protocol Implementation" not in message
    if shown:
        assert shown in message
    else:
        assert (
            message == "FreeRDP did not understand one of the options. Check the extra arguments."
        )


def test_a_licensing_error_is_still_reported_as_one(qapp, store, tmp_path, events):
    body = 'echo "[ERROR][com.freerdp.core.license] - license failed" >&2\nexit 24'
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, body), events)
    launcher.connect_to(saved(store))
    wait_for(lambda: events["failed"])
    assert "licensing problem" in events["failed"][0][1]


def test_before_command_runs_first(qapp, store, tmp_path, events):
    marker = tmp_path / "before"
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path), events)
    launcher.connect_to(saved(store, before_command=f"touch {marker}"))
    wait_for(lambda: events["ended"])
    assert marker.exists()


def test_failing_before_command_stops_the_connection(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path), events)
    launcher.connect_to(saved(store, before_command="echo nope; exit 3"))
    wait_for(lambda: events["failed"])
    assert "before connecting failed" in events["failed"][0][1]
    assert "nope" in events["failed"][0][1]
    assert not (tmp_path / "args").exists()
    assert events["started"] == []


def test_after_command_runs_when_the_session_ends(qapp, store, tmp_path, events):
    marker = tmp_path / "after"
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path), events)
    launcher.connect_to(saved(store, after_command=f"touch {marker}"))
    wait_for(lambda: events["ended"])
    wait_for(marker.exists)


def test_stop_all_ends_open_connections(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, "sleep 30"), events)
    launcher.connect_to(saved(store))
    wait_for(lambda: events["started"])
    assert launcher.active_count() == 1
    launcher.stop_all()
    wait_for(lambda: launcher.active_count() == 0)


def test_stopping_everything_is_not_a_failure(qapp, store, tmp_path, events):
    launcher = make_launcher(store, lambda _n: fake_xfreerdp(tmp_path, "sleep 30"), events)
    profile = saved(store)
    launcher.connect_to(profile)
    wait_for(lambda: events["started"])
    assert launcher.active_count_for(profile.id) == 1
    launcher.stop_all()
    wait_for(lambda: launcher.active_count() == 0)
    assert events["failed"] == []


def test_explain_exit():
    assert "Could not connect" in explain_exit(131)
    assert "cancelled" in explain_exit(145)
    assert "licensing" in explain_exit(20)
    assert explain_exit(250) == "xfreerdp stopped with code 250."


def fake_program(tmp_path, name):
    folder = tmp_path / name
    folder.mkdir()
    return fake_xfreerdp(folder)


def test_without_an_x11_display_the_sdl_client_is_used(qapp, store, tmp_path, events):
    """Under WSL with Xwayland down, xfreerdp cannot open a window; FreeRDP's SDL client can."""
    programs = {"xfreerdp": fake_program(tmp_path, "x"), "sdl-freerdp": fake_program(tmp_path, "s")}
    launcher = Launcher(store, find_executable=programs.get, has_x11_display=lambda: False)
    launcher.ended.connect(events["ended"].append)
    launcher.connect_to(saved(store))
    wait_for(lambda: events["ended"])
    assert (tmp_path / "s" / "args").exists()
    assert not (tmp_path / "x" / "args").exists()


def test_sdl_freerdp3_is_preferred_over_sdl_freerdp(qapp, store, tmp_path, events):
    asked = []

    def find(name):
        asked.append(name)
        return fake_xfreerdp(tmp_path) if name == "sdl-freerdp3" else None

    launcher = Launcher(store, find_executable=find, has_x11_display=lambda: False)
    launcher.ended.connect(events["ended"].append)
    launcher.connect_to(saved(store))
    wait_for(lambda: events["ended"])
    assert asked == ["sdl-freerdp3"]


def test_with_an_x11_display_xfreerdp_stays_first(qapp, store, tmp_path, events):
    programs = {"xfreerdp": fake_program(tmp_path, "x"), "sdl-freerdp": fake_program(tmp_path, "s")}
    launcher = Launcher(store, find_executable=programs.get, has_x11_display=lambda: True)
    launcher.ended.connect(events["ended"].append)
    launcher.connect_to(saved(store))
    wait_for(lambda: events["ended"])
    assert (tmp_path / "x" / "args").exists()
    assert not (tmp_path / "s" / "args").exists()


def test_the_sdl_client_is_used_when_it_is_the_only_one_installed(qapp, store, tmp_path, events):
    launcher = Launcher(
        store,
        find_executable={"sdl-freerdp3": fake_xfreerdp(tmp_path)}.get,
        has_x11_display=lambda: True,
    )
    launcher.ended.connect(events["ended"].append)
    launcher.connect_to(saved(store))
    wait_for(lambda: events["ended"])
    assert (tmp_path / "args").exists()


def test_no_x11_display_and_no_sdl_client_is_a_plain_message(qapp, store, tmp_path, events):
    launcher = Launcher(
        store,
        find_executable={"xfreerdp": fake_xfreerdp(tmp_path)}.get,
        has_x11_display=lambda: False,
    )
    launcher.failed.connect(lambda pid, msg: events["failed"].append(msg))
    launcher.connect_to(saved(store))
    assert "no X11 display" in events["failed"][0]
    assert "freerdp3-sdl" in events["failed"][0]
    assert not (tmp_path / "args").exists()


def test_messages_name_the_program_that_ran(qapp, store, tmp_path, events):
    script = tmp_path / "sdl-freerdp"
    script.write_text("#!/bin/sh\ncat > /dev/null\nexit 250\n")
    script.chmod(0o755)
    launcher = Launcher(
        store, find_executable={"sdl-freerdp": str(script)}.get, has_x11_display=lambda: False
    )
    launcher.failed.connect(lambda pid, msg: events["failed"].append(msg))
    launcher.connect_to(saved(store))
    wait_for(lambda: events["failed"])
    assert events["failed"][0].startswith("sdl-freerdp stopped with code 250.")


def test_x11_display_check(tmp_path, monkeypatch):
    import socket

    from krdpc import launcher

    assert not launcher.x11_display_available({})
    assert not launcher.x11_display_available({"DISPLAY": "nonsense"})
    assert launcher.x11_display_available({"DISPLAY": "remotehost:10.0"})
    # A local display counts only if its socket answers.
    sockets = tmp_path / "x11"
    sockets.mkdir()
    real_connect = socket.socket.connect

    def connect(self, address):
        if isinstance(address, str) and address.startswith("/tmp/.X11-unix/"):
            address = str(sockets / address.rsplit("/", 1)[1])
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    assert not launcher.x11_display_available({"DISPLAY": ":7"})
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sockets / "X7"))
    server.listen()
    try:
        assert launcher.x11_display_available({"DISPLAY": ":7"})
        assert launcher.x11_display_available({"DISPLAY": "unix:7.0"})
    finally:
        server.close()


def named_program(tmp_path, name):
    """A stand-in FreeRDP program called `name` that records the graphics setting it got."""
    script = tmp_path / name
    script.write_text(
        f'#!/bin/sh\ncat > /dev/null\necho "[${{LIBGL_ALWAYS_SOFTWARE-unset}}]" > "{tmp_path}/gl"\n'
    )
    script.chmod(0o755)
    return str(script)


def run_and_read_gl(store, tmp_path, events, name, under_wsl, has_x11):
    launcher = Launcher(
        store,
        find_executable={name: named_program(tmp_path, name)}.get,
        has_x11_display=lambda: has_x11,
        under_wsl=lambda: under_wsl,
    )
    launcher.ended.connect(events["ended"].append)
    launcher.connect_to(saved(store))
    wait_for(lambda: events["ended"])
    return (tmp_path / "gl").read_text().strip()


def test_sdl_client_under_wsl_gets_software_rendering(qapp, store, tmp_path, events, monkeypatch):
    """With WSL's GPU driver the SDL client crashes when it draws (#15)."""
    monkeypatch.delenv("LIBGL_ALWAYS_SOFTWARE", raising=False)
    got = run_and_read_gl(store, tmp_path, events, "sdl-freerdp", under_wsl=True, has_x11=False)
    assert got == "[1]"


def test_sdl_client_outside_wsl_is_left_alone(qapp, store, tmp_path, events, monkeypatch):
    monkeypatch.delenv("LIBGL_ALWAYS_SOFTWARE", raising=False)
    got = run_and_read_gl(store, tmp_path, events, "sdl-freerdp", under_wsl=False, has_x11=False)
    assert got == "[unset]"


def test_xfreerdp_under_wsl_is_left_alone(qapp, store, tmp_path, events, monkeypatch):
    monkeypatch.delenv("LIBGL_ALWAYS_SOFTWARE", raising=False)
    got = run_and_read_gl(store, tmp_path, events, "xfreerdp", under_wsl=True, has_x11=True)
    assert got == "[unset]"


def test_a_graphics_setting_the_user_made_is_kept(qapp, store, tmp_path, events, monkeypatch):
    monkeypatch.setenv("LIBGL_ALWAYS_SOFTWARE", "0")
    got = run_and_read_gl(store, tmp_path, events, "sdl-freerdp3", under_wsl=True, has_x11=False)
    assert got == "[0]"


def test_running_under_wsl_check(tmp_path):
    from krdpc.launcher import running_under_wsl

    missing = str(tmp_path / "none")
    microsoft = tmp_path / "osrelease"
    microsoft.write_text("6.6.87.2-microsoft-standard-WSL2\n")
    plain = tmp_path / "plain"
    plain.write_text("6.12.0-fedora\n")
    assert running_under_wsl({"WSL_DISTRO_NAME": "Fedora"}, missing)
    assert running_under_wsl({}, str(microsoft))
    assert not running_under_wsl({}, str(plain))
    assert not running_under_wsl({}, missing)


def run_and_read_arguments(store, tmp_path, events, name, under_wsl, has_x11, **profile):
    """The arguments a stand-in FreeRDP program called `name` received through the pipe."""
    script = tmp_path / name
    script.write_text(f'#!/bin/sh\ncat > "{tmp_path}/stdin"\n')
    script.chmod(0o755)
    launcher = Launcher(
        store,
        find_executable={name: str(script)}.get,
        has_x11_display=lambda: has_x11,
        under_wsl=lambda: under_wsl,
        sdl_takes_window_size=lambda _path: True,
    )
    launcher.ended.connect(events["ended"].append)
    launcher.connect_to(saved(store, **profile))
    wait_for(lambda: events["ended"])
    return (tmp_path / "stdin").read_text().split("\n")


def test_sdl_client_under_wsl_with_a_chosen_size_keeps_it(qapp, store, tmp_path, events):
    """WSL drops the SDL client when a window locked to its size is maximized (#16, #35)."""
    args = run_and_read_arguments(
        store, tmp_path, events, "sdl-freerdp", True, False, resolution_mode="fixed"
    )
    assert "/smart-sizing:1920x1080" in args  # the SDL client's resolution
    assert "/gfx:progressive" in args
    assert "/dynamic-resolution" not in args


def test_sdl_client_under_wsl_following_the_window_still_resizes(qapp, store, tmp_path, events):
    """Scaling would blur a picture the remote computer redraws at the window's size."""
    args = run_and_read_arguments(store, tmp_path, events, "sdl-freerdp", True, False)
    assert "/dynamic-resolution" in args
    assert not any(arg.startswith("/smart-sizing") for arg in args)


def test_sdl_client_under_wsl_following_the_window_avoids_h264(qapp, store, tmp_path, events):
    """H.264 at an odd window height is thrown away by FreeRDP: a black window (#16)."""
    args = run_and_read_arguments(store, tmp_path, events, "sdl-freerdp", True, False)
    assert "/gfx:progressive" in args


@pytest.mark.parametrize("extra", ["/gfx:AVC420", "-gfx"])
def test_sdl_client_under_wsl_keeps_a_graphics_option_the_user_chose(
    qapp, store, tmp_path, events, extra
):
    args = run_and_read_arguments(
        store, tmp_path, events, "sdl-freerdp", True, False, extra_arguments=extra
    )
    assert "/gfx:progressive" not in args
    assert args[-2] == extra


@pytest.mark.parametrize("mode", ["fixed", "dynamic"])
@pytest.mark.parametrize("setting", [{"fullscreen": True}, {"multimon": True}])
def test_sdl_client_under_wsl_in_full_screen_is_left_alone(
    qapp, store, tmp_path, events, setting, mode
):
    args = run_and_read_arguments(
        store, tmp_path, events, "sdl-freerdp", True, False, resolution_mode=mode, **setting
    )
    assert "/gfx:progressive" not in args


@pytest.mark.parametrize("extra", ["/dynamic-resolution", "/smart-sizing:1600x900"])
def test_sdl_client_under_wsl_keeps_a_size_option_the_user_chose(
    qapp, store, tmp_path, events, extra
):
    args = run_and_read_arguments(
        store,
        tmp_path,
        events,
        "sdl-freerdp3",
        True,
        False,
        resolution_mode="fixed",
        extra_arguments=extra,
    )
    assert "/smart-sizing" not in args  # nothing added
    assert args[-2] == extra  # last before the closing newline


def test_sdl_client_under_wsl_puts_its_option_before_the_extra_arguments(
    qapp, store, tmp_path, events
):
    args = run_and_read_arguments(
        store,
        tmp_path,
        events,
        "sdl-freerdp",
        True,
        False,
        resolution_mode="fixed",
        extra_arguments="/log-level:WARN",
    )
    assert args[-3:-1] == ["/gfx:progressive", "/log-level:WARN"]


@pytest.mark.parametrize(
    ("name", "under_wsl", "has_x11"),
    [
        ("sdl-freerdp", False, False),
        ("xfreerdp", True, True),
    ],
)
@pytest.mark.parametrize("mode", ["fixed", "dynamic"])
def test_options_are_unchanged_elsewhere(
    qapp, store, tmp_path, events, name, under_wsl, has_x11, mode
):
    args = run_and_read_arguments(
        store, tmp_path, events, name, under_wsl, has_x11, resolution_mode=mode
    )
    assert "/gfx:progressive" not in args


def test_wsl_sdl_environment_uses_the_packaged_window_frame(tmp_path):
    """The frame without the shadow is used under WSL when the package carries it (#28)."""
    from krdpc.launcher import wsl_sdl_environment

    (tmp_path / "libdecor-cairo.so").write_bytes(b"")
    got = wsl_sdl_environment(str(tmp_path), "x86_64")
    assert got["LIBDECOR_PLUGIN_DIR"] == str(tmp_path)
    assert got["LIBGL_ALWAYS_SOFTWARE"] == "1"


def test_wsl_sdl_environment_skips_the_window_frame_when_it_cannot_load(tmp_path):
    """No file (a source install) or another processor type: the normal frame stays."""
    from krdpc.launcher import wsl_sdl_environment

    assert "LIBDECOR_PLUGIN_DIR" not in wsl_sdl_environment(str(tmp_path), "x86_64")
    (tmp_path / "libdecor-cairo.so").write_bytes(b"")
    assert "LIBDECOR_PLUGIN_DIR" not in wsl_sdl_environment(str(tmp_path), "aarch64")


def test_a_plugin_directory_the_user_set_is_kept(qapp, store, tmp_path, events, monkeypatch):
    from krdpc import launcher

    (tmp_path / "libdecor-cairo.so").write_bytes(b"")
    monkeypatch.setattr(launcher, "WINDOW_FRAME_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(launcher.platform, "machine", lambda: "x86_64")
    monkeypatch.setenv("LIBDECOR_PLUGIN_DIR", "/somewhere/else")
    script = tmp_path / "sdl-freerdp"
    script.write_text(
        f'#!/bin/sh\ncat > /dev/null\necho "$LIBDECOR_PLUGIN_DIR" > "{tmp_path}/dir"\n'
    )
    script.chmod(0o755)
    runner = Launcher(
        store,
        find_executable={"sdl-freerdp": str(script)}.get,
        has_x11_display=lambda: False,
        under_wsl=lambda: True,
    )
    runner.ended.connect(events["ended"].append)
    runner.connect_to(saved(store))
    wait_for(lambda: events["ended"])
    assert (tmp_path / "dir").read_text().strip() == "/somewhere/else"


@pytest.mark.parametrize(
    ("under_wsl", "workarea", "expected"),
    [(True, True, "Dev"), (True, False, ""), (False, True, "")],
)
def test_the_packaged_frame_is_asked_to_maximize_only_under_wsl(
    qapp, store, tmp_path, events, monkeypatch, under_wsl, workarea, expected
):
    """A computer that opens maximized tells the window frame to maximize it (#37)."""
    monkeypatch.delenv("KRDPC_MAXIMIZE", raising=False)
    script = tmp_path / "sdl-freerdp"
    script.write_text(f'#!/bin/sh\ncat > /dev/null\necho "$KRDPC_MAXIMIZE" > "{tmp_path}/max"\n')
    script.chmod(0o755)
    runner = Launcher(
        store,
        find_executable={"sdl-freerdp": str(script)}.get,
        has_x11_display=lambda: False,
        under_wsl=lambda: under_wsl,
    )
    runner.ended.connect(events["ended"].append)
    runner.connect_to(saved(store, maximize=workarea))
    wait_for(lambda: events["ended"])
    assert (tmp_path / "max").read_text().strip() == expected


@pytest.mark.parametrize(
    ("width", "under_wsl", "maximized"),
    [(1920, True, True), (1222, True, False), (1920, False, False)],
)
def test_an_sdl_window_as_wide_as_the_screen_is_remembered_as_maximized(
    qapp, store, tmp_path, events, width, under_wsl, maximized
):
    """FreeRDP before 3.22 logs only a size, so the screen's width says it was maximized (#37)."""
    line = (
        f"[DEBUG][disp] - [disp_send_display_control_monitor_layout_pdu]: 0: Flags W/H={width}x1008"
    )
    script = tmp_path / "sdl-freerdp"
    script.write_text(f"#!/bin/sh\ncat > /dev/null\necho '{line}'\n")
    script.chmod(0o755)
    kept = []
    runner = Launcher(
        store,
        find_executable={"sdl-freerdp": str(script)}.get,
        has_x11_display=lambda: False,
        under_wsl=lambda: under_wsl,
        remembering_windows=lambda: True,
        remember_window=lambda _profile, window: kept.append(window),
        screens=lambda: [(1920, 1080, 1.0)],
    )
    runner.ended.connect(events["ended"].append)
    runner.connect_to(saved(store))
    wait_for(lambda: events["ended"])
    assert kept == [SessionWindow(width, 1008, maximized)]


def placing(store, tmp_path, events, windows, **settings):
    """The windows xfreerdp's was asked to become, when it is seen as each of `windows` in turn."""
    asked = []
    views = iter(windows)
    launcher = Launcher(
        store,
        find_executable=lambda _name: fake_xfreerdp(tmp_path, "sleep 2"),
        read_window=lambda _pid: next(views, windows[-1]),
        place_window=lambda _pid, window: asked.append(window),
        screens=lambda: [(1920, 1080, 1.0)],
    )
    launcher.ended.connect(events["ended"].append)
    launcher.connect_to(saved(store, **settings))
    wait_for(lambda: events["ended"])
    return asked


FULL_SIZE, FITTED = SessionWindow(1920, 1080), SessionWindow(1728, 972)


def test_an_xfreerdp_window_is_given_its_size_until_it_keeps_it(qapp, store, tmp_path, events):
    """xfreerdp sizes the window to the resolution when it opens and again a little later (#38)."""
    windows = [None, FULL_SIZE, FITTED, FULL_SIZE, FITTED]
    asked = placing(store, tmp_path, events, windows, resolution_mode="fixed")
    assert asked == [FITTED, FITTED]


def test_an_xfreerdp_window_the_user_resizes_is_left_alone(qapp, store, tmp_path, events):
    windows = [FULL_SIZE, SessionWindow(1000, 700), FULL_SIZE]
    asked = placing(store, tmp_path, events, windows, resolution_mode="fixed")
    assert asked == [FITTED]


def test_an_xfreerdp_window_is_maximized_once_open(qapp, store, tmp_path, events):
    """xfreerdp ignores +workarea while it scales the picture (#35)."""
    windows = [None, FULL_SIZE, SessionWindow(1920, 1050, maximized=True), FITTED]
    asked = placing(store, tmp_path, events, windows, resolution_mode="fixed", maximize=True)
    assert asked == [SessionWindow(1728, 972, maximized=True)]


def test_a_window_the_desktop_maximizes_on_opening_gets_its_size(qapp, store, tmp_path, events):
    """KDE maximizes a new window as large as the screen (#39)."""
    maximized = SessionWindow(1920, 1052, maximized=True)
    windows = [None, maximized, maximized, FITTED, maximized, FITTED]
    asked = placing(store, tmp_path, events, windows, resolution_mode="fixed")
    assert asked == [FITTED, FITTED]  # and the user's maximizing later is left alone


def test_the_resolution_trimmed_by_the_desktop_is_not_the_users_size(qapp, store, tmp_path, events):
    """xfreerdp asks for the resolution again, and KDE makes that fit on the screen (#39)."""
    trimmed = SessionWindow(1912, 1044)
    windows = [SessionWindow(1920, 1052, maximized=True), FITTED, trimmed, FITTED]
    asked = placing(store, tmp_path, events, windows, resolution_mode="fixed")
    assert asked == [FITTED, FITTED]
    windows = [FITTED, SessionWindow(1800, 1000), trimmed]  # dragged there
    assert placing(store, tmp_path, events, windows, resolution_mode="fixed") == []


def test_a_window_the_desktop_maximizes_is_still_given_the_size_to_go_back_to(
    qapp, store, tmp_path, events
):
    maximized = SessionWindow(1920, 1052, maximized=True)
    asked = placing(store, tmp_path, events, [maximized], resolution_mode="fixed", maximize=True)
    assert asked == [SessionWindow(1728, 972, maximized=True)]


@pytest.mark.parametrize(
    ("settings", "remembered", "restored"),
    [
        ({}, SessionWindow(1358, 835, maximized=True), (1358, 835)),
        ({}, SessionWindow(0, 0, maximized=True), (1024, 768)),  # never resized
        ({}, SessionWindow(1920, 1080, maximized=True), (1024, 768)),  # does not fit
        ({"maximize": True}, None, (1024, 768)),
    ],
)
def test_an_xfreerdp_window_that_follows_the_size_is_maximized_once_open(
    qapp, store, tmp_path, events, settings, remembered, restored
):
    """+workarea only makes it as large as the screen (#39)."""
    asked, kept = [], []
    maximized = SessionWindow(1920, 1050, maximized=True)
    launcher = Launcher(
        store,
        find_executable=lambda _name: fake_xfreerdp(tmp_path, "sleep 2"),
        read_window=lambda _pid: maximized if asked else FULL_SIZE,
        place_window=lambda _pid, window: asked.append(window),
        remembering_windows=lambda: True,
        recall_window=lambda _profile: remembered,
        remember_window=lambda _profile, window: kept.append(window),
        screens=lambda: [(1920, 1080, 1.0)],
    )
    launcher.ended.connect(events["ended"].append)
    launcher.connect_to(saved(store, **settings))
    wait_for(lambda: events["ended"])
    assert asked == [SessionWindow(*restored, maximized=True)]
    assert kept == [maximized]  # the size it opened at is not one to go back to


@pytest.mark.parametrize(
    "settings",
    [
        {"resolution_mode": "fixed", "resolution_width": 1280, "resolution_height": 720},
        {"resolution_mode": "fixed", "fullscreen": True},
        {"maximize": True, "extra_arguments": "/size:800x600"},
        {},
    ],
)
def test_other_xfreerdp_windows_are_left_alone(qapp, store, tmp_path, events, settings):
    assert placing(store, tmp_path, events, [FULL_SIZE], **settings) == []


@pytest.mark.parametrize(
    ("answer", "able"),
    [
        ("This is FreeRDP version 3.34.2 (3.34.2)", True),
        ("This is FreeRDP version 3.23.0 (n/a)", True),
        ("This is FreeRDP version 3.15.0 (n/a)", False),
        ("something else", False),
    ],
)
def test_which_sdl_clients_take_a_window_size(tmp_path, answer, able):
    """An older one would change the remote desktop's resolution instead (#38)."""
    script = tmp_path / "sdl-freerdp"
    script.write_text(f'#!/bin/sh\n[ "$1" = /version ] && echo "{answer}"\n')
    script.chmod(0o755)
    assert sdl_takes_window_size(str(script)) is able
    assert not sdl_takes_window_size(str(tmp_path / "missing"))


@pytest.mark.parametrize(
    ("settings", "remembered", "expected"),
    [
        ({}, SessionWindow(1358, 835, maximized=True), "1358x835 Dev"),
        ({}, SessionWindow(0, 0, maximized=True), "1024x768 Dev"),  # never resized
        ({}, SessionWindow(1920, 1080, maximized=True), "1024x768 Dev"),  # does not fit
        ({"maximize": True}, None, "1024x768 Dev"),
        ({}, SessionWindow(1358, 835), ""),
        ({"resolution_mode": "fixed"}, SessionWindow(1358, 835, maximized=True), ""),
        ({"extra_arguments": "+workarea"}, None, ""),
    ],
)
@pytest.mark.parametrize("under_wsl", [True, False])
def test_the_packaged_frame_is_told_the_size_to_unmaximize_to(
    qapp, store, tmp_path, events, monkeypatch, settings, remembered, expected, under_wsl
):
    """By itself it would become as large as the whole screen (#38)."""
    monkeypatch.delenv("KRDPC_RESTORE", raising=False)
    script = tmp_path / "sdl-freerdp"
    script.write_text(f'#!/bin/sh\ncat > /dev/null\necho "$KRDPC_RESTORE" > "{tmp_path}/size"\n')
    script.chmod(0o755)
    runner = Launcher(
        store,
        find_executable={"sdl-freerdp": str(script)}.get,
        has_x11_display=lambda: False,
        under_wsl=lambda: under_wsl,
        remembering_windows=lambda: True,
        recall_window=lambda _profile: remembered,
        screens=lambda: [(1920, 1080, 1.0)],
        sdl_takes_window_size=lambda _path: True,
    )
    runner.ended.connect(events["ended"].append)
    runner.connect_to(saved(store, **settings))
    wait_for(lambda: events["ended"])
    assert (tmp_path / "size").read_text().strip() == (expected if under_wsl else "")
