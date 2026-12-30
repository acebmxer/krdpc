import pytest
from test_launcher import fake_xfreerdp, wait_for

from krdpc import sessionwindow
from krdpc.launcher import Launcher
from krdpc.preferences import PreferencesStore
from krdpc.profile import Profile
from krdpc.sessionwindow import (
    SdlWindowEvents,
    SessionWindow,
    layout_size,
    opening_window,
    place_session_window,
    read_session_window,
    window_arguments,
)


def profile(**kwargs):
    return Profile(id="dev", name="Dev", server="10.0.0.5", **kwargs)


def test_a_normal_window_is_asked_for_by_size():
    assert window_arguments(profile(), SessionWindow(1280, 800), [], SCREEN) == ["/size:1280x800"]


def test_a_maximized_window_opens_maximized():
    window = SessionWindow(1920, 1050, maximized=True)
    assert window_arguments(profile(), window, [], SCREEN) == ["+workarea"]


def test_a_maximized_window_with_no_earlier_size_still_opens_maximized():
    assert window_arguments(profile(), SessionWindow(0, 0, maximized=True), [], SCREEN) == [
        "+workarea"
    ]


def test_nothing_remembered_adds_nothing():
    assert window_arguments(profile(), None, [], SCREEN) == []


def test_a_tiny_window_is_not_remembered():
    assert window_arguments(profile(), SessionWindow(40, 30), [], SCREEN) == []


@pytest.mark.parametrize(
    "settings",
    [
        {"resolution_mode": "fixed"},
        {"fullscreen": True},
        {"maximize": True},
        {"multimon": True},
    ],
)
def test_a_computer_whose_settings_choose_the_size_keeps_it(settings):
    assert window_arguments(profile(**settings), SessionWindow(1280, 800), [], SCREEN) == []


@pytest.mark.parametrize("option", ["/size:800x600", "/w:800", "/h:600", "+workarea", "/f"])
def test_a_size_in_the_extra_arguments_is_kept(option):
    assert window_arguments(profile(), SessionWindow(1280, 800), [option], SCREEN) == []


def test_another_option_starting_with_f_does_not_count_as_full_screen():
    assert window_arguments(profile(), SessionWindow(1280, 800), ["/fonts"], SCREEN) == [
        "/size:1280x800"
    ]


def test_the_size_is_stored_per_computer(tmp_path):
    prefs = PreferencesStore(tmp_path)
    assert prefs.session_window("dev") is None
    prefs.save_session_window("dev", SessionWindow(1280, 800))
    prefs.save_session_window("other", SessionWindow(900, 700))
    assert prefs.session_window("dev") == SessionWindow(1280, 800)
    assert PreferencesStore(tmp_path).session_window("other") == SessionWindow(900, 700)


def test_maximizing_keeps_the_size_from_before(tmp_path):
    prefs = PreferencesStore(tmp_path)
    prefs.save_session_window("dev", SessionWindow(1280, 800))
    prefs.save_session_window("dev", SessionWindow(1920, 1050, maximized=True))
    assert prefs.session_window("dev") == SessionWindow(1280, 800, maximized=True)
    prefs.save_session_window("dev", SessionWindow(1000, 700))
    assert prefs.session_window("dev") == SessionWindow(1000, 700)


def test_a_forgotten_computer_has_no_size(tmp_path):
    prefs = PreferencesStore(tmp_path)
    prefs.save_session_window("dev", SessionWindow(1280, 800))
    prefs.forget_session_window("dev")
    assert prefs.session_window("dev") is None


def test_a_damaged_stored_size_is_ignored(tmp_path):
    (tmp_path / "krdpc.conf").write_text("[sessions]\ndev\\width=wide\ndev\\height=2\n")
    assert PreferencesStore(tmp_path).session_window("dev") is None


# ---- the launcher -------------------------------------------------------------------------


def launcher_with(store, tmp_path, remembered, seen, body="exit 0"):
    kept = []
    launcher = Launcher(
        store,
        find_executable=lambda _name: fake_xfreerdp(tmp_path, body),
        remembering_windows=lambda: True,
        recall_window=lambda _profile: remembered,
        remember_window=lambda prof, window: kept.append((prof.id, window)),
        read_window=lambda _pid: seen,
    )
    return launcher, kept


def test_the_remembered_size_is_given_to_xfreerdp(qapp, store, tmp_path):
    computer = store.save(Profile(name="Dev", server="10.0.0.5", extra_arguments="/cert:ignore"))
    launcher, _ = launcher_with(store, tmp_path, SessionWindow(1280, 800), None)
    launcher.connect_to(computer)
    wait_for(lambda: launcher.active_count() == 0)
    lines = (tmp_path / "stdin").read_text().split()
    assert "/size:1280x800" in lines
    assert lines.index("/size:1280x800") < lines.index("/cert:ignore")


def test_the_last_size_seen_is_kept_when_the_session_ends(qapp, store, tmp_path):
    computer = store.save(Profile(name="Dev", server="10.0.0.5"))
    seen = SessionWindow(1111, 777)
    launcher, kept = launcher_with(store, tmp_path, None, seen, body="sleep 1")
    launcher.connect_to(computer)
    wait_for(lambda: launcher.active_count() == 0)
    assert kept == [(computer.id, seen)]


def test_a_session_with_no_window_keeps_nothing(qapp, store, tmp_path):
    computer = store.save(Profile(name="Dev", server="10.0.0.5"))
    launcher, kept = launcher_with(store, tmp_path, None, None, body="sleep 1")
    launcher.connect_to(computer)
    wait_for(lambda: launcher.active_count() == 0)
    assert kept == []


def test_nothing_is_read_or_given_when_remembering_is_off(qapp, store, tmp_path):
    computer = store.save(Profile(name="Dev", server="10.0.0.5"))
    reads = []
    launcher = Launcher(
        store,
        find_executable=lambda _name: fake_xfreerdp(tmp_path, "sleep 1"),
        remembering_windows=lambda: False,
        recall_window=lambda _profile: SessionWindow(1280, 800),
        read_window=lambda pid: reads.append(pid),
    )
    launcher.connect_to(computer)
    wait_for(lambda: launcher.active_count() == 0)
    assert "/size:1280x800" not in (tmp_path / "stdin").read_text()
    assert reads == []


LAYOUT = (
    "[16:28:01:748] [31:0000001f] [DEBUG][com.freerdp.channels.disp.client] - "
    "[disp_send_display_control_monitor_layout_pdu]: \t0 : Flags: 0x00000001 "
    "Left/Top: (0,0) W/H={w}x{h})"
)


def fake_sdl(tmp_path, body):
    script = tmp_path / "sdl-freerdp"
    script.write_text(f'#!/bin/sh\ncat > "{tmp_path}/stdin"\n{body}\n')
    script.chmod(0o755)
    return str(script)


def sdl_launcher(store, tmp_path, body, remembered=None, **kwargs):
    kept = []
    launcher = Launcher(
        store,
        find_executable=lambda name: fake_sdl(tmp_path, body) if name == "sdl-freerdp" else None,
        has_x11_display=lambda: False,
        remembering_windows=lambda: True,
        recall_window=lambda _profile: remembered,
        remember_window=lambda prof, window: kept.append(window),
        **{"sdl_takes_window_size": lambda _path: True, **kwargs},
    )
    return launcher, kept


def test_the_size_in_an_sdl_log_line_is_read():
    assert layout_size(LAYOUT.format(w=1200, h=800)) == SessionWindow(1200, 800)
    assert layout_size("[INFO] something else W/H=1x1") is None


def test_the_sdl_client_is_asked_for_its_sizes_and_the_remembered_size(qapp, store, tmp_path):
    computer = store.save(Profile(name="Dev", server="10.0.0.5", extra_arguments="/cert:ignore"))
    launcher, _ = sdl_launcher(store, tmp_path, "exit 0", SessionWindow(1280, 800))
    launcher.connect_to(computer)
    wait_for(lambda: launcher.active_count() == 0)
    lines = (tmp_path / "stdin").read_text().split()
    assert "/size:1280x800" in lines and "/log-level:DEBUG" in lines
    assert lines.index("/log-level:DEBUG") < lines.index("/cert:ignore")


def test_the_last_size_the_sdl_client_asked_for_is_kept(qapp, store, tmp_path):
    computer = store.save(Profile(name="Dev", server="10.0.0.5"))
    body = f"echo '{LAYOUT.format(w=1024, h=768)}'; echo '{LAYOUT.format(w=1500, h=900)}'"
    launcher, kept = sdl_launcher(store, tmp_path, body)
    launcher.connect_to(computer)
    wait_for(lambda: launcher.active_count() == 0)
    assert kept == [SessionWindow(1500, 900)]


def test_a_size_line_cut_in_two_is_still_read(qapp, store, tmp_path):
    computer = store.save(Profile(name="Dev", server="10.0.0.5"))
    line = LAYOUT.format(w=1500, h=900)
    body = f"printf '%s' '{line[:40]}'; sleep 0.5; printf '%s\\n' '{line[40:]}'"
    launcher, kept = sdl_launcher(store, tmp_path, body)
    launcher.connect_to(computer)
    wait_for(lambda: launcher.active_count() == 0)
    assert kept == [SessionWindow(1500, 900)]


def test_the_debug_output_is_not_part_of_a_failure_message(qapp, store, tmp_path):
    computer = store.save(Profile(name="Dev", server="10.0.0.5"))
    body = f"echo '{LAYOUT.format(w=1024, h=768)}'; echo 'the real problem'; exit 131"
    launcher, _ = sdl_launcher(store, tmp_path, body)
    failures = []
    launcher.failed.connect(lambda _id, message: failures.append(message))
    launcher.connect_to(computer)
    wait_for(lambda: failures)
    assert "the real problem" in failures[0] and "DEBUG" not in failures[0]


def test_logging_the_user_chose_is_left_alone(qapp, store, tmp_path):
    computer = store.save(Profile(name="Dev", server="10.0.0.5", extra_arguments="/log-level:INFO"))
    launcher, _ = sdl_launcher(store, tmp_path, "exit 0", SessionWindow(1280, 800))
    launcher.connect_to(computer)
    wait_for(lambda: launcher.active_count() == 0)
    lines = (tmp_path / "stdin").read_text().split()
    assert "/log-level:DEBUG" not in lines and "/size:1280x800" in lines


def test_the_sdl_client_is_left_alone_when_remembering_is_off(qapp, store, tmp_path):
    computer = store.save(Profile(name="Dev", server="10.0.0.5"))
    launcher = Launcher(
        store,
        find_executable=lambda name: (
            fake_sdl(tmp_path, "exit 0") if name == "sdl-freerdp" else None
        ),
        has_x11_display=lambda: False,
        recall_window=lambda _profile: SessionWindow(1280, 800),
    )
    launcher.connect_to(computer)
    wait_for(lambda: launcher.active_count() == 0)
    text = (tmp_path / "stdin").read_text()
    assert "/size:1280x800" not in text and "/log-level" not in text


# ---- a chosen resolution: the window has a size of its own (#38) ----------------------------


def fixed(width=1920, height=1080, **kwargs):
    return profile(
        resolution_mode="fixed", resolution_width=width, resolution_height=height, **kwargs
    )


SCREEN = [(1920, 1080)]


def test_a_chosen_resolution_opens_at_the_remembered_window_size():
    left = SessionWindow(1358, 835)
    assert opening_window(fixed(), left, [], SCREEN) == left


def test_a_maximized_window_keeps_the_size_to_go_back_to():
    left = SessionWindow(1358, 835, maximized=True)
    assert opening_window(fixed(), left, [], SCREEN) == left
    assert opening_window(fixed(maximize=True), SessionWindow(1358, 835), [], SCREEN) == left


@pytest.mark.parametrize("left", [None, SessionWindow(1920, 1080), SessionWindow(2560, 1300)])
def test_a_window_that_does_not_fit_on_the_screen_is_made_smaller_in_the_same_shape(left):
    assert opening_window(fixed(), left, [], SCREEN) == SessionWindow(1728, 972)


def test_a_resolution_that_fits_opens_at_its_own_size():
    assert opening_window(fixed(1280, 720), None, [], SCREEN) == SessionWindow(1280, 720)
    assert opening_window(fixed(), None, [], []) == SessionWindow(1920, 1080)  # no screen known


@pytest.mark.parametrize(
    ("left", "screens"),
    [
        (SessionWindow(2000, 1200), [(1920, 1080), (2560, 1440)]),  # fits on the other one
        (SessionWindow(3000, 1000), [(1920, 1080), (1920, 1080)]),  # made to span both
    ],
)
def test_a_remembered_window_may_use_the_other_screens(left, screens):
    assert opening_window(fixed(), left, [], screens) == left


def test_a_window_dragged_to_fill_the_screen_reopens_at_that_size_not_maximized():
    left = SessionWindow(1920, 1056)
    assert opening_window(fixed(), left, [], SCREEN) == left


@pytest.mark.parametrize(
    ("computer", "extra"),
    [
        (profile(), []),
        (fixed(multimon=True), []),
        (fixed(fullscreen=True), []),
        (fixed(), ["/f"]),
        (fixed(), ["/size:800x600"]),
        (fixed(), ["/dynamic-resolution"]),
    ],
)
def test_other_windows_are_left_to_freerdp(computer, extra):
    assert opening_window(computer, SessionWindow(1358, 835), extra, SCREEN) is None


def event(name, width, height, scale=1):
    pixels = f"51x72-{width * scale}x{height * scale}"
    return (
        "[14:17:55:344] [181:000000b5] [DEBUG][com.freerdp.client.SDL] - "
        f"[winpr_LogOutputFunction]: [SDL_LOG_CATEGORY_APPLICATION] SDL_EVENT_WINDOW_{name}: [4] "
        f"{pixels} {{-51x72-{width}x{height}}}{{scale=1.000000,orientation=LANDSCAPE}}"
    )


def seen(*lines):
    events = SdlWindowEvents()
    for line in lines:
        events.read(line)
    return events.window()


def test_the_sdl_windows_events_give_its_size_and_state():
    assert seen("[DEBUG] something else") is None
    shown, smaller = event("SHOWN", 1728, 972), event("RESIZED", 1358, 835, scale=2)
    assert seen(shown, smaller) == SessionWindow(1358, 835)
    maximized = [event("MAXIMIZED", 1358, 835), event("RESIZED", 1920, 1059)]
    assert seen(shown, *maximized) == SessionWindow(1920, 1059, maximized=True)
    restored = [event("RESTORED", 1920, 1059), event("RESIZED", 1358, 835)]
    assert seen(shown, *maximized, *restored) == SessionWindow(1358, 835)


def test_full_screen_is_not_a_size_to_go_back_to():
    full = [event("ENTER_FULLSCREEN", 1358, 835), event("RESIZED", 1920, 1080)]
    assert seen(event("RESIZED", 1358, 835), *full) == SessionWindow(1358, 835)
    left = [event("LEAVE_FULLSCREEN", 1920, 1080), event("RESIZED", 1000, 700)]
    assert seen(event("RESIZED", 1358, 835), *full, *left) == SessionWindow(1000, 700)


def test_full_screen_from_a_maximized_window_goes_back_to_maximized():
    maximized = [event("MAXIMIZED", 1920, 1059), event("RESIZED", 1920, 1059)]
    full = [event("RESTORED", 1920, 1080), event("ENTER_FULLSCREEN", 1920, 1080)]
    assert seen(*maximized, *full) == SessionWindow(1920, 1059, maximized=True)
    left = [event("LEAVE_FULLSCREEN", 1358, 835), event("RESIZED", 1358, 835)]
    assert seen(*maximized, *full, *left) == SessionWindow(1358, 835)


@pytest.mark.parametrize("computer", [profile(), fixed()])
@pytest.mark.parametrize("maximized", [False, True])
def test_only_a_really_maximized_sdl_window_is_kept_as_maximized(
    qapp, store, tmp_path, computer, maximized
):
    """Dragged as wide as the screen is not maximized, also under WSL (#38)."""
    lines = [event("SHOWN", 1358, 835), event("RESIZED", 1920, 1056)]
    if maximized:
        lines.insert(1, event("MAXIMIZED", 1358, 835))
    lines.append(LAYOUT.format(w=1920, h=1056))
    body = "\n".join(f"echo '{line}'" for line in lines)
    launcher, kept = sdl_launcher(
        store, tmp_path, body, under_wsl=lambda: True, screens=lambda: [(1920, 1080, 1.0)]
    )
    launcher.connect_to(store.save(computer))
    wait_for(lambda: launcher.active_count() == 0)
    assert kept == [SessionWindow(1920, 1056, maximized)]


def test_an_sdl_client_that_takes_no_window_size_keeps_the_resolution(qapp, store, tmp_path):
    computer = store.save(fixed())
    launcher, _ = sdl_launcher(
        store,
        tmp_path,
        "exit 0",
        SessionWindow(1358, 835),
        sdl_takes_window_size=lambda _path: False,
    )
    launcher.connect_to(computer)
    wait_for(lambda: launcher.active_count() == 0)
    lines = (tmp_path / "stdin").read_text().split()
    assert "/size:1920x1080" in lines and "/smart-sizing" in lines


def test_the_sdl_client_reopens_as_left_at_the_chosen_resolution(qapp, store, tmp_path):
    computer = store.save(fixed(extra_arguments="/cert:ignore"))
    body = f"echo '{event('SHOWN', 1358, 835)}'; echo '{event('RESIZED', 1111, 777)}'"
    launcher, kept = sdl_launcher(store, tmp_path, body, SessionWindow(1358, 835))
    launcher.connect_to(computer)
    wait_for(lambda: launcher.active_count() == 0)
    lines = (tmp_path / "stdin").read_text().split()
    assert "/size:1358x835" in lines and "/smart-sizing:1920x1080" in lines
    assert "+workarea" not in lines and lines[-1] == "/cert:ignore"
    assert kept == [SessionWindow(1111, 777)]


def test_a_warning_printed_in_the_middle_of_a_size_line_does_not_lose_it(qapp, store, tmp_path):
    """FreeRDP's debug lines are written in blocks, its warnings at once and separately."""
    computer = store.save(fixed())
    line = event("MAXIMIZED", 1358, 835)
    body = (
        f"echo '{event('SHOWN', 1358, 835)}'; printf '%s' '{line[:90]}'; sleep 0.3; "
        f"echo '[WARN] careful' >&2; sleep 0.3; printf '%s\\n' '{line[90:]}'; exit 131"
    )
    launcher, kept = sdl_launcher(store, tmp_path, body)
    failures = []
    launcher.failed.connect(lambda _id, message: failures.append(message))
    launcher.connect_to(computer)
    wait_for(lambda: failures)
    assert kept == [SessionWindow(1358, 835, maximized=True)]
    assert "[WARN] careful" in failures[0] and "DEBUG" not in failures[0]


def test_the_sdl_client_reopens_maximized_at_the_chosen_resolution(qapp, store, tmp_path):
    computer = store.save(fixed())
    left = SessionWindow(1358, 835, maximized=True)
    launcher, _ = sdl_launcher(store, tmp_path, "exit 0", left)
    launcher.connect_to(computer)
    wait_for(lambda: launcher.active_count() == 0)
    lines = (tmp_path / "stdin").read_text().split()
    assert {"+workarea", "/size:1358x835", "/smart-sizing:1920x1080"} <= set(lines)


def test_xfreerdp_keeps_the_resolution_and_its_window_is_placed(qapp, store, tmp_path):
    computer = store.save(fixed())
    placed = []
    launcher = Launcher(
        store,
        find_executable=lambda _name: fake_xfreerdp(tmp_path, "sleep 1"),
        remembering_windows=lambda: True,
        recall_window=lambda _profile: SessionWindow(1358, 835),
        read_window=lambda _pid: placed[-1] if placed else SessionWindow(1920, 1080),
        place_window=lambda _pid, window: placed.append(window),
        screens=lambda: [(1920, 1080, 1.0)],
    )
    launcher.connect_to(computer)
    wait_for(lambda: launcher.active_count() == 0)
    lines = (tmp_path / "stdin").read_text().split()
    assert "/size:1920x1080" in lines and "/smart-sizing" in lines
    assert placed == [SessionWindow(1358, 835)]


# ---- reading a real window ----------------------------------------------------------------


def test_without_a_display_there_is_no_window(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    assert read_session_window(1) is None
    assert place_session_window(1, SessionWindow(800, 600)) is False


def test_without_libx11_there_is_no_window(monkeypatch):
    monkeypatch.setattr(sessionwindow.ctypes.util, "find_library", lambda _name: None)
    assert read_session_window(1) is None
    assert place_session_window(1, SessionWindow(800, 600)) is False


def test_a_loader_failure_is_not_an_error(monkeypatch):
    def fail(_name):
        raise OSError("no such library")

    monkeypatch.setattr(sessionwindow.ctypes, "CDLL", fail)
    assert read_session_window(1) is None
    assert place_session_window(1, SessionWindow(800, 600)) is False


@pytest.mark.parametrize("resized", [True, False])
def test_the_size_before_maximizing_is_kept_for_the_next_time(qapp, store, tmp_path, resized):
    """So that un-maximizing a window that reopened maximized gives that size (#38)."""
    lines = [
        event("SHOWN", 1728, 972),
        event("RESIZED", 1358, 835),
        event("MAXIMIZED", 1358, 835),
        event("RESIZED", 1920, 1056),
    ]
    if not resized:
        del lines[1]
    body = "\n".join(f"echo '{line}'" for line in lines)
    launcher, kept = sdl_launcher(store, tmp_path, body)
    launcher.connect_to(store.save(fixed()))
    wait_for(lambda: launcher.active_count() == 0)
    maximized = SessionWindow(1920, 1056, maximized=True)
    assert kept == ([SessionWindow(1358, 835), maximized] if resized else [maximized])


def test_a_remembered_size_that_does_not_fit_on_the_screen_is_left_out():
    """An earlier krdpc could save a window as large as the screen (#39)."""
    assert window_arguments(profile(), SessionWindow(1920, 1080), [], SCREEN) == []
    assert window_arguments(profile(), SessionWindow(1920, 1056), [], SCREEN) == ["/size:1920x1056"]
