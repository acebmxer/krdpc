"""Starting FreeRDP (`xfreerdp`, or its SDL client without X11) and reporting how it ended."""

import os
import platform
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
from collections import deque
from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from krdpc.certificate import CertificateInfo, parse_certificate
from krdpc.command import CommandError, build_command, scales_picture
from krdpc.profile import Profile
from krdpc.sessionwindow import (
    SDL_LOG_OPTION,
    SdlWindowEvents,
    SessionWindow,
    chooses_size,
    is_debug_line,
    layout_size,
    opening_window,
    place_session_window,
    read_session_window,
    sdl_log_arguments,
    sdl_opening_arguments,
    trimmed_to_screen,
    window_arguments,
    window_to_restore,
)
from krdpc.store import ProfileStore

# Exit codes that mean the session simply ended: 0 success, 2 logged off,
# 11 closed by the user (FreeRDP's XF_EXIT_CODE list; its SDL client uses the same numbers).
NORMAL_EXIT_CODES = frozenset({0, 2, 11})

_EXIT_MESSAGES = {
    1: "The remote computer disconnected.",
    3: "The session ended because it sat idle for too long.",
    5: "Another connection took over this session.",
    7: "The remote computer refused the connection.",
    9: "Your account is not allowed to connect remotely.",
    128: "FreeRDP did not understand one of the options. Check the extra arguments.",
    131: "Could not connect. Check the address and that the computer is switched on.",
    132: "Sign-in was refused. Check the username, domain and password.",
    133: "No security method both sides accept. Try another Security setting on the Advanced tab.",
    134: "Sign-in failed. Check the username, domain and password.",
    135: "That account is locked out.",
    137: "Could not connect. Check the address and that the computer is switched on.",
    139: "The address could not be looked up.",
    140: "The address could not be looked up.",
    141: "Could not connect. Check the address and that the computer is switched on.",
    143: "The secure (TLS) connection failed. Try ignoring certificate errors on the Advanced tab.",
    144: "That account does not have the rights to connect.",
    145: "The connection was cancelled before it finished.",
    147: "The connection to the remote computer broke while connecting.",
    148: "That password has expired.",
    149: "That password must be changed before you can sign in.",
    151: "That account is disabled.",
    154: "The password is wrong.",
    155: "Access was denied. Check the username and password.",
    157: "That account has expired.",
    159: "The username or password is missing.",
    160: "The remote computer is still starting up. Try again in a minute.",
    161: "The remote computer requires NLA. Set Security to NLA on the Advanced tab.",
}

_OPTIONS_NOT_UNDERSTOOD = _EXIT_MESSAGES[128]

# FreeRDP 3.33.1 stops with 22, 23, 24 or 255 when it cannot parse its options, codes that
# otherwise mean licensing or other errors, so that case is recognised by what it prints:
# an ERROR from its command-line parser, or its usage text, which nothing else prints.
_OPTION_ERROR = re.compile(
    r"^.*\[ERROR\]\[com\.(?:winpr\.commandline|freerdp\.client\.common\.cmdline)\]"
    r"(?: - )?(?P<what>.*)$",
    re.MULTILINE,
)
_USAGE_BANNER = re.compile(r"^\S+ - A Free Remote Desktop Protocol Implementation$", re.MULTILINE)

# FreeRDP's SDL client ends with 145 ("connection cancelled") when its window is closed during
# a session (xfreerdp ends with 0), after printing this line. 145 without the line is a real
# cancel and is still reported.
_WINDOW_CLOSED_CODE = 145
_NETWORK_DISCONNECT = "client_auto_reconnect_ex]: Network disconnect!"
# xfreerdp asks this on its input and, with no one to answer, waits until it is stopped.
_TRUST_PROMPT = "Do you trust the above certificate?"

# Exit codes for a refused sign-in: a remembered password that gets one is forgotten.
LOGIN_REFUSED_CODES = frozenset({132, 134, 154, 155})

# KDE's krdp server refuses a wrong password only after the sign-in step, by ending the session
# with "ERRINFO_RPC_INITIATED_DISCONNECT" (FreeRDP exit code 1, the same as any disconnect by the
# server). Seen within this many seconds of starting, it is taken as a refused sign-in.
_DISCONNECT_REASON = "ERRINFO_RPC_INITIATED_DISCONNECT"
_SIGN_IN_SECONDS = 30
_PASSWORD_MAYBE_WRONG = (
    "The remote computer ended the connection right after connecting. The password may be wrong."
)

# FreeRDP 3's program is `xfreerdp` on Fedora and Arch but `xfreerdp3` on Debian and Ubuntu,
# where plain `xfreerdp` may be FreeRDP 2, which krdpc does not support. The 3 name goes first.
XFREERDP_NAMES = ("xfreerdp3", "xfreerdp")

# FreeRDP 3's SDL client draws on Wayland as well as X11, and takes the same options and
# `/args-from:stdin`. It is used when there is no X11 display for xfreerdp: under WSL when
# Xwayland is not running, or a Wayland desktop without Xwayland. xfreerdp stays the first
# choice wherever X11 works, because krdpc reads its certificate prompt (the SDL client
# asks about certificates in its own window). Same naming as above: the 3 name first.
SDL_NAMES = ("sdl-freerdp3", "sdl-freerdp")

# Under WSL, Mesa drives the Windows GPU through its `d3d12` driver, and the SDL client crashes
# (segmentation fault) as soon as it draws its window. Software rendering avoids it, and a
# remote desktop window does not need the GPU.
_WSL_SDL_ENVIRONMENT = {"LIBGL_ALWAYS_SOFTWARE": "1"}

# The SDL client's window frame comes from libdecor, which draws a drop shadow around the
# window. Under WSL, WSLg never removes the shadow's Windows window when the window is
# maximized or resized, so a dark band stays behind (#28). The packages carry libdecor's own
# "cairo" frame with the shadow painted almost invisible (packaging/libdecor), and
# LIBDECOR_PLUGIN_DIR makes the SDL client use it. The file is built for x86_64, so it is
# used only there; elsewhere the normal frame stays.
#
# The same frame maximizes the window whose title `_MAXIMIZE_VARIABLE` names: the SDL client has
# no option that does, and a window merely as large as a maximized one does not fit (#37).
WINDOW_FRAME_DIRECTORY = "/usr/lib/krdpc/libdecor"
_MAXIMIZE_VARIABLE = "KRDPC_MAXIMIZE"
# With `+workarea` the client takes the whole screen as the size to un-maximize to, which cuts the
# bottom off (#38). The frame gives the window this size then: "<width>x<height> <title>". Opening
# at that size and maximizing at once is no way around it: a window that follows the size is
# locked until the remote computer is ready, and the display server ends a client that is then
# maximized at another size than the screen's.
_RESTORE_VARIABLE = "KRDPC_RESTORE"

# The first FreeRDP whose SDL client takes a window size apart from the resolution. For an older
# one (Debian 13 has 3.15) the same options would change the resolution.
_SDL_WINDOW_SIZE_SINCE = (3, 23)
_VERSION = re.compile(r"FreeRDP version (\d+)\.(\d+)")


def sdl_takes_window_size(executable: str) -> bool:
    """True if this SDL client can open a window at another size than the resolution."""
    try:
        answer = subprocess.run(
            [executable, "/version"],
            check=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    found = _VERSION.search(answer.stdout + answer.stderr)
    return bool(found) and (int(found[1]), int(found[2])) >= _SDL_WINDOW_SIZE_SINCE


def wsl_sdl_environment(
    directory: str = WINDOW_FRAME_DIRECTORY, machine: str = ""
) -> dict[str, str]:
    """The environment variables the SDL client needs under WSL (see above)."""
    environment = dict(_WSL_SDL_ENVIRONMENT)
    frame = os.path.join(directory, "libdecor-cairo.so")
    if (machine or platform.machine()) == "x86_64" and os.path.isfile(frame):
        environment["LIBDECOR_PLUGIN_DIR"] = directory
    return environment


def wsl_sdl_arguments(command: list[str], profile: Profile) -> list[str]:
    """`command` changed so the SDL client's picture survives a resized or maximized window.

    A remote screen that follows the window can get an odd size (1920x995 maximized), and so
    can one with a custom resolution. An H.264 picture of odd height decodes one row short, and
    FreeRDP 3.33 then throws every frame away ("avc420_decompress failure: -1015"): the window
    stays black. The progressive codec has no such limit, and KDE's krdp falls back to it when
    H.264 is not offered, so only it is offered (`/gfx:progressive`).

    Full screen is left alone (the screen's size is even), and so is a `/gfx` option in the
    extra arguments.
    """
    if profile.fullscreen or profile.multimon:
        return command
    split = len(command) - len(_extra_arguments(profile))
    own, extra = command[:split], command[split:]
    if any(arg.startswith(("/gfx", "-gfx", "+gfx")) for arg in extra):
        return command
    return [*own, "/gfx:progressive", *extra]


def remembered_window_arguments(
    command: list[str],
    profile: Profile,
    window: SessionWindow | None,
    sdl: bool,
    screens: list[tuple[int, int]],
) -> list[str]:
    """`command` with the options that open the window as it was last left (before the extras).

    For the SDL client, whose window cannot be read from outside, also the option that makes it
    print the sizes it asks for (`SDL_LOG_OPTION`)."""
    split = len(command) - len(_extra_arguments(profile))
    own, extra = command[:split], command[split:]
    log = sdl_log_arguments(extra) if sdl else []
    return [*own, *window_arguments(profile, window, extra, screens), *log, *extra]


def opening_window_arguments(
    command: list[str], profile: Profile, window: SessionWindow, sdl: bool
) -> list[str]:
    """`command` changed to open `window` while the remote desktop has the chosen resolution.

    Only the SDL client has options for its size; the launcher resizes xfreerdp's window."""
    split = len(command) - len(_extra_arguments(profile))
    own, extra = command[:split], command[split:]
    if sdl:
        own = sdl_opening_arguments(own, profile, window)
    if window.maximized and "+workarea" not in own:
        own.append("+workarea")  # under WSL the packaged window frame is told by this
    return [*own, *extra]


def follows_maximized(command: list[str], profile: Profile) -> bool:
    """True if krdpc opens the window maximized, with the remote desktop following its size."""
    extra = _extra_arguments(profile)
    return (
        "+workarea" in command[: len(command) - len(extra)]
        and profile.resolution_mode != "fixed"
        and not profile.multimon
        and not chooses_size(extra)
    )


def _window_title(command: list[str]) -> str:
    """The session window's title: the last `/t:` (or `/title:`) on the command line."""
    titles = [a.partition(":")[2] for a in command if a.startswith(("/t:", "/title:"))]
    return titles[-1] if titles else ""


def _extra_arguments(profile: Profile) -> list[str]:
    """The profile's extra arguments as `build_command` adds them (last on the line)."""
    return shlex.split(profile.extra_arguments) if profile.extra_arguments.strip() else []


_MISSING = (
    "xfreerdp was not found. Install the freerdp package, "
    "or set where it is in Preferences, then try again."
)
_NO_DISPLAY = (
    "There is no X11 display for xfreerdp, and FreeRDP's SDL client, which works without "
    "one, was not found. Install it (Fedora and Arch: package freerdp; Debian and Ubuntu: "
    "package freerdp3-sdl), then try again."
)
_TAIL_LINES = 12
_PLACING_SECONDS = 15  # how long after opening xfreerdp's window is given its size again
_OUTPUT_LIMIT = 200_000  # characters of xfreerdp output kept, to find the certificate in


def x11_display_available(environ=os.environ) -> bool:
    """True if `$DISPLAY` names an X11 display that answers.

    A local display (`:0`, `unix:0.0`) is checked by connecting to its socket, as an X11
    program would; a remote one (`host:0`) is trusted as set. Under WSL, `DISPLAY=:0` is set
    even when Xwayland has crashed and its socket is gone.
    """
    display = environ.get("DISPLAY", "").strip()
    host, _colon, number = display.rpartition(":")
    number = number.split(".")[0]
    if not display or not number.isdigit():
        return False
    if host not in ("", "unix"):
        return True
    path = f"/tmp/.X11-unix/X{number}"
    for address in (path, "\0" + path):  # the socket file, then Linux's abstract socket
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(1)
            try:
                probe.connect(address)
            except OSError:
                continue
            return True
    return False


def running_under_wsl(environ=os.environ, osrelease: str = "/proc/sys/kernel/osrelease") -> bool:
    """True inside Windows Subsystem for Linux."""
    if environ.get("WSL_DISTRO_NAME") or environ.get("WSL_INTEROP"):
        return True
    try:
        with open(osrelease) as handle:
            return "microsoft" in handle.read().lower()
    except OSError:
        return False


def explain_exit(code: int, program: str = "xfreerdp") -> str:
    """A plain sentence for a FreeRDP exit code that is not a normal end."""
    if code in _EXIT_MESSAGES:
        return _EXIT_MESSAGES[code]
    if 16 <= code <= 26:
        return "The remote computer reported a licensing problem."
    if 32 <= code <= 127:
        return "The remote computer reported a problem."
    return f"{program} stopped with code {code}."


def option_errors(output: str) -> list[str] | None:
    """What FreeRDP said about options it could not parse, or None if it parsed them all.

    An empty list means it printed only its usage text."""
    if not (_OPTION_ERROR.search(output) or _USAGE_BANNER.search(output)):
        return None
    return [match["what"].strip() for match in _OPTION_ERROR.finditer(output)]


def _program(run: "_Run") -> str:
    """The FreeRDP program's name, as messages show it."""
    return os.path.basename(run.process.program()) or "FreeRDP"


def _ended_during_sign_in(run: "_Run") -> bool:
    """True if the server ended the session soon after starting, as krdp does for a wrong password."""
    return _DISCONNECT_REASON in run.text and time.monotonic() - run.started_at <= _SIGN_IN_SECONDS


class _Run:
    """One connection: its profile, its process and the last lines it printed."""

    def __init__(self, profile: Profile, process: QProcess) -> None:
        self.profile = profile
        self.process = process
        self.tail: deque[str] = deque(maxlen=_TAIL_LINES)
        self.partial = ""
        self.text = ""
        self.started_at = time.monotonic()
        self.window: SessionWindow | None = None  # the last size seen while it ran
        self.watcher: QTimer | None = None
        self.placer: QTimer | None = None
        self.events = SdlWindowEvents()
        self.reads_sizes = False  # the SDL client was asked to log its window sizes
        self.unfinished = ""  # the start of a log line whose end has not arrived
        self.certificate: CertificateInfo | None = None  # the one it stopped to ask about
        self.resized: SessionWindow | None = None  # the last size the user gave it, not maximized
        self._opened: SessionWindow | None = None

    def saw(self, window: SessionWindow) -> None:
        """Note how the session window is now."""
        self.window = window
        if window.maximized or (self.placer is not None and self.placer.isActive()):
            return  # not a size from the user
        if self._opened is None:
            self._opened = window
        if self.resized is not None or window != self._opened:
            self.resized = window


class Launcher(QObject):
    """Starts connections. Signals carry the profile id.

    A finished QProcess is left owned by the launcher rather than scheduled for
    deletion: deleting it from inside its own `finished` signal crashed Qt when
    the launcher was torn down soon after. It is a few kilobytes per connection.
    """

    started = Signal(str)
    ended = Signal(str)
    failed = Signal(str, str)  # profile id, what went wrong
    certificate_untrusted = Signal(str, object)  # profile id, CertificateInfo
    login_rejected = Signal(str)  # profile id: the remote computer refused the sign-in

    def __init__(
        self,
        store: ProfileStore,
        find_executable: Callable[[str], str | None] = shutil.which,
        parent: QObject | None = None,
        has_x11_display: Callable[[], bool] = lambda: True,
        under_wsl: Callable[[], bool] = lambda: False,
        remembering_windows: Callable[[], bool] = lambda: False,
        recall_window: Callable[[Profile], SessionWindow | None] = lambda _profile: None,
        remember_window: Callable[[Profile, SessionWindow], None] = lambda _profile, _window: None,
        read_window: Callable[[int], SessionWindow | None] = read_session_window,
        place_window: Callable[[int, SessionWindow], object] = place_session_window,
        screens: Callable[[], list[tuple[int, int, float]]] = list,
        sdl_takes_window_size: Callable[[str], bool] = sdl_takes_window_size,
    ) -> None:
        """`has_x11_display` decides between xfreerdp and the SDL client, and `under_wsl`
        whether the SDL client needs software rendering and the options of
        `wsl_sdl_arguments`; the app passes `x11_display_available` and `running_under_wsl`.

        While `remembering_windows()` is true, an xfreerdp window's size is read as the session
        runs (`read_window`, given the process id), handed to `remember_window` when it ends and
        asked back from `recall_window` for the next connection.

        `place_window`, also given the process id, sizes and maximizes an xfreerdp window whose
        picture is scaled, which xfreerdp cannot do.

        `screens` gives the width, height and scale of each screen, the main one first. A
        window opened at a chosen resolution is kept within them. `sdl_takes_window_size` says
        whether the SDL client at this path can open one at another size than the resolution."""
        super().__init__(parent)
        self._store = store
        self._find = find_executable
        self._has_x11_display = has_x11_display
        self._under_wsl = under_wsl
        self._remembering_windows = remembering_windows
        self._recall_window = recall_window
        self._remember_window = remember_window
        self._read_window = read_window
        self._place_window = place_window
        self._screens = screens
        self._sdl_takes_window_size = sdl_takes_window_size
        self._runs: list[_Run] = []
        self._stopping = False

    def active_count(self) -> int:
        return len(self._runs)

    def active_count_for(self, profile_id: str) -> int:
        """How many connections to this computer are open or still starting."""
        return sum(1 for run in self._runs if run.profile.id == profile_id)

    def stop_all(self) -> None:
        """End every connection. What follows is not reported as a failure."""
        self._stopping = True
        for run in list(self._runs):
            run.process.terminate()
            run.process.waitForFinished(2000)

    def connect_to(self, profile: Profile, password: str = "", gateway_password: str = "") -> None:
        """Start a connection. The passwords go to FreeRDP through a pipe, never its arguments."""
        if self._has_x11_display():
            # xfreerdp first; the SDL client if only that is installed.
            names, missing = XFREERDP_NAMES + SDL_NAMES, _MISSING
        else:
            names, missing = SDL_NAMES, _NO_DISPLAY
        executable = next((found for name in names if (found := self._find(name))), None)
        if executable is None:
            self.failed.emit(profile.id, missing)
            return
        try:
            command = build_command(profile, executable, password, gateway_password or None)
        except CommandError as error:
            self.failed.emit(profile.id, str(error))
            return
        sdl = os.path.basename(executable) in SDL_NAMES
        if sdl and self._under_wsl():
            command = wsl_sdl_arguments(command, profile)
        remembered = None
        screens = self._screen_sizes(sdl)
        if self._remembering_windows():
            remembered = self._recall_window(profile)
            command = remembered_window_arguments(command, profile, remembered, sdl, screens)
        window = self._opening_window(profile, remembered, sdl)
        if window is not None and (not sdl or self._sdl_takes_window_size(executable)):
            command = opening_window_arguments(command, profile, window, sdl)
        restored = None
        if follows_maximized(command, profile):
            restored = window_to_restore(remembered, screens)
            if not sdl:
                window = replace(restored, maximized=True)
        elif not sdl and window_arguments(profile, remembered, _extra_arguments(profile), screens):
            window = remembered
        if profile.before_command:
            self._run_before(profile, command, window, restored)
        else:
            self._start(profile, command, window, restored)

    def _opening_window(
        self, profile: Profile, remembered: SessionWindow | None, sdl: bool
    ) -> SessionWindow | None:
        """`opening_window` for the screens there are, in the units of the FreeRDP program."""
        extra = _extra_arguments(profile)
        return opening_window(profile, remembered, extra, self._screen_sizes(sdl))

    def _screen_sizes(self, sdl: bool) -> list[tuple[int, int]]:
        # An X11 window is sized in the screen's own pixels, the SDL client's in scaled ones.
        return [
            (w, h) if sdl else (round(w * scale), round(h * scale))
            for w, h, scale in self._screens()
        ]

    # ---- the before command ----------------------------------------------

    def _run_before(
        self,
        profile: Profile,
        command: list[str],
        window: SessionWindow | None,
        restored: SessionWindow | None,
    ) -> None:
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)

        def done(code: int, status: QProcess.ExitStatus) -> None:
            output = bytes(process.readAll()).decode(errors="replace").strip()
            if status == QProcess.ExitStatus.NormalExit and code == 0:
                self._start(profile, command, window, restored)
            else:
                self.failed.emit(
                    profile.id,
                    f"The command to run before connecting failed (code {code}).\n{output}".strip(),
                )

        process.finished.connect(done)
        process.start("/bin/sh", ["-c", profile.before_command])

    # ---- FreeRDP ----------------------------------------------------------

    def _start(
        self,
        profile: Profile,
        command: list[str],
        window: SessionWindow | None,
        restored: SessionWindow | None,
    ) -> None:
        """Run FreeRDP. `window` is what xfreerdp's window is made once it is open, or None;
        `restored` is what the packaged frame makes of a maximized one of the SDL client when it
        is un-maximized, or None."""
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        if os.path.basename(command[0]) in SDL_NAMES and self._under_wsl():
            environment = QProcessEnvironment.systemEnvironment()
            for name, value in wsl_sdl_environment().items():
                if not environment.contains(name):  # a value the user set is kept
                    environment.insert(name, value)
            if "+workarea" in command:
                environment.insert(_MAXIMIZE_VARIABLE, _window_title(command))
            if restored is not None:
                size = f"{restored.width}x{restored.height}"
                environment.insert(_RESTORE_VARIABLE, f"{size} {_window_title(command)}")
            process.setProcessEnvironment(environment)
        run = _Run(profile, process)
        run.reads_sizes = SDL_LOG_OPTION in command
        if run.reads_sizes:
            # FreeRDP prints warnings and errors apart from its debug lines. Read as one they
            # end up inside each other, and a size line cut that way is lost.
            process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
            process.readyReadStandardError.connect(lambda: self._read(run))
        process.readyRead.connect(lambda: self._read(run))
        process.finished.connect(lambda code, status: self._finished(run, code, status))
        process.errorOccurred.connect(lambda error: self._error(run, error))
        self._runs.append(run)
        # The arguments, password included, are read from the pipe: one per line.
        process.start(command[0], ["/args-from:stdin"])
        if process.waitForStarted(5000):
            process.write(("\n".join(command[1:]) + "\n").encode())
            process.closeWriteChannel()
            if os.path.basename(command[0]) not in SDL_NAMES:
                if self._remembering_windows():
                    self._watch_window(run)
                if window is not None:
                    self._place_when_open(run, window)
            try:
                self._store.touch_last_used(profile.id)
            except (KeyError, OSError, ValueError):
                pass  # the list's "Last used" is a convenience, never a reason to fail
            self.started.emit(profile.id)

    def _watch_window(self, run: _Run) -> None:
        """Note the session window's size twice a second, so the last one is known at the end."""

        def look() -> None:
            window = self._read_window(run.process.processId())
            if window is not None:
                run.saw(window)

        run.watcher = QTimer(self)
        run.watcher.setInterval(500)
        run.watcher.timeout.connect(look)
        run.watcher.start()

    def _place_when_open(self, run: _Run, window: SessionWindow) -> None:
        """Give the session window its size, or maximize it, once it is there.

        While it scales the picture, xfreerdp opens the window at the remote desktop's
        resolution whatever its options say, and ignores `+workarea`. It also gives the window
        that size once more when the session starts, so this goes on for a while, but never
        against a size the user gives it. For a computer that follows the window size,
        `+workarea` only makes the window as large as the screen, not maximized (#39).

        KDE's window manager maximizes a new window that is as large as the screen, and makes up
        a size to go back to. That is undone when it was so from the start."""
        size = window.width, window.height
        its_own = set()  # the sizes xfreerdp gives the window
        resolution = run.profile.resolution_width, run.profile.resolution_height
        fixed = run.profile.resolution_mode == "fixed"
        if fixed:
            its_own.add(resolution)
        if size in its_own and not window.maximized:
            return
        until = 0.0
        by_desktop = False  # maximized by the desktop when it opened, not by the user
        last = size

        def attempt() -> None:
            nonlocal until, by_desktop, last
            now = self._read_window(run.process.processId())
            if now is None:
                return  # not open yet, or in full screen
            if not until:
                until = time.monotonic() + _PLACING_SECONDS
                its_own.add((now.width, now.height))  # a desktop may have kept it on the screen
                by_desktop = now.maximized
            if by_desktop and now.maximized and time.monotonic() <= until:
                self._place_window(run.process.processId(), window)
                by_desktop = not window.maximized  # else it is maximized again right away
                return
            by_desktop = False
            opened_at = now.width, now.height
            if (
                fixed
                and opened_at not in {size, *its_own}
                and last in {size, *its_own}  # a user's drag is seen on its way there
                and trimmed_to_screen(opened_at, resolution, self._screen_sizes(sdl=False))
            ):
                its_own.add(opened_at)
            last = opened_at
            if time.monotonic() > until or now.maximized or opened_at not in {size, *its_own}:
                run.placer.stop()
            elif window.maximized or opened_at != size:
                self._place_window(run.process.processId(), window)

        run.placer = QTimer(self)
        run.placer.setInterval(200)
        run.placer.timeout.connect(attempt)
        run.placer.start()

    def _take_sizes(self, run: _Run, text: str) -> str:
        """`text` without the debug lines the SDL client prints, noting the window sizes in them.

        The debug output is a few hundred lines a second at most; it is not shown, kept or
        counted as the program's last words."""
        lines = (run.unfinished + text).splitlines(keepends=True)
        run.unfinished = ""
        if lines and not lines[-1].endswith("\n") and lines[-1].startswith("["):
            run.unfinished = lines.pop()  # a log line: wait for the rest of it
        kept = []
        for line in lines:
            if not is_debug_line(line):
                kept.append(line)
                continue
            run.events.read(line)
            window = run.events.window()
            if window is None:
                # An older FreeRDP logs only this: under WSL a window as wide as a screen counts
                # as maximized, which is all there is to tell it by.
                window = layout_size(line)
                widths = [width for width, _height, _scale in self._screens()]
                if window is not None and self._under_wsl() and window.width in widths:
                    window = replace(window, maximized=True)
            elif run.events.fullscreen and self._reopens_maximized(run.profile):
                window = replace(window, maximized=True)
            if window is not None:
                run.saw(window)
        return "".join(kept)

    def _reopens_maximized(self, profile: Profile) -> bool:
        """True if a window closed in full screen opens maximized: under WSL, when it follows the
        window size. With a chosen resolution it opens as it was before full screen."""
        return self._under_wsl() and not scales_picture(profile, _extra_arguments(profile))

    def _read(self, run: _Run) -> None:
        text = bytes(run.process.readAll()).decode(errors="replace")
        if run.reads_sizes:
            text = self._take_sizes(run, text)
            text += bytes(run.process.readAllStandardError()).decode(errors="replace")
        sys.stdout.write(text)
        sys.stdout.flush()
        run.text = (run.text + text)[-_OUTPUT_LIMIT:]
        if run.certificate is None and _TRUST_PROMPT in run.text:
            run.certificate = parse_certificate(run.text)
            if run.certificate is not None:
                run.process.terminate()  # nobody can answer it there: krdpc asks instead
        *lines, run.partial = (run.partial + text).split("\n")
        run.tail.extend(line for line in lines if line.strip())

    def _error(self, run: _Run, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart and run in self._runs:
            self._runs.remove(run)
            self.failed.emit(run.profile.id, _MISSING)

    def _finished(self, run: _Run, code: int, status: QProcess.ExitStatus) -> None:
        self._read(run)
        if run.partial.strip():
            run.tail.append(run.partial)
        if run in self._runs:
            self._runs.remove(run)
        profile = run.profile
        for timer in (run.watcher, run.placer):
            if timer is not None:
                timer.stop()
        if run.window is not None:
            if run.window.maximized and run.resized is not None:
                self._remember_window(profile, run.resized)  # the size to un-maximize to
            self._remember_window(profile, run.window)
        if profile.after_command:
            QProcess.startDetached("/bin/sh", ["-c", profile.after_command])
        if self._stopping:
            self.ended.emit(profile.id)
            return
        if run.certificate is not None:
            self.certificate_untrusted.emit(profile.id, run.certificate)
            return
        details = "\n".join(run.tail)
        refused = code in LOGIN_REFUSED_CODES
        if status == QProcess.ExitStatus.CrashExit:
            problem = f"{_program(run)} stopped unexpectedly."
        elif code in NORMAL_EXIT_CODES or (
            code == _WINDOW_CLOSED_CODE and _NETWORK_DISCONNECT in run.text
        ):
            self.ended.emit(profile.id)
            return
        elif (errors := option_errors(run.text)) is not None:
            # The usage text that follows the errors would only bury them.
            problem, details = _OPTIONS_NOT_UNDERSTOOD, "\n".join(errors)
        elif code == 1 and _ended_during_sign_in(run):
            problem, refused = _PASSWORD_MAYBE_WRONG, True
        else:
            problem = explain_exit(code, _program(run))
        certificate = parse_certificate(run.text)
        if certificate is not None:
            self.certificate_untrusted.emit(profile.id, certificate)
            return
        if refused:
            self.login_rejected.emit(profile.id)
        self.failed.emit(profile.id, f"{problem}\n\n{details}" if details else problem)
