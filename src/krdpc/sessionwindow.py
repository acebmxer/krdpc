"""Reading the size of a running xfreerdp window, and reusing it on the next connection.

xfreerdp has no option to remember its window and says nothing about its size when it ends,
so krdpc looks at the window while the session runs (through the X11 display, which on a
Wayland desktop is Xwayland) and keeps the last size and maximized state it saw.

FreeRDP's SDL client opens a native Wayland window that cannot be read from outside. It does
log every size it asks the remote computer for, but only at the debug level (checked with
FreeRDP 3.33.1: a log filter for just that channel does not work), so for it krdpc asks for
debug output. FreeRDP 3.22 and later also log the window's own events there (resized, maximized,
full screen), which are read when there are any: a window that scales a chosen resolution never
asks for another size.
"""

import ctypes
import ctypes.util
import re
from dataclasses import dataclass

from krdpc.command import SCALE_OPTION, scales_picture
from krdpc.profile import Profile

# A window smaller than this is a splash or a progress box, not the session.
_MINIMUM = 200

# What makes the SDL client print the size lines, and the line that carries the size.
SDL_LOG_OPTION = "/log-level:DEBUG"
_DEBUG_LINE = "[DEBUG]"
_LAYOUT_SIZE = re.compile(r"\[disp_send_display_control_monitor_layout_pdu\].* W/H=(\d+)x(\d+)")

# A window event in that output: its name, then the window's position and size in pixels and,
# in braces, in the units a window is opened with.
_WINDOW_EVENT = re.compile(r"SDL_EVENT_WINDOW_(\w+): \[\d+\] .*?\{-?\d+x-?\d+-(\d+)x(\d+)\}")

# How much of the screen a window may take when it opens at a size nobody chose. The rest is for
# its title bar and the desktop's panel, whose sizes a Wayland desktop does not tell.
_SCREEN_SHARE = 0.9

# The most that borders, a title bar and a panel take off the width and height of a screen.
_BORDERS = (20, 120)

# The window FreeRDP opens when no size is asked for.
_FIRST_SIZE = (1024, 768)

# Options that already decide the window's size or position: the user's own, kept.
_SIZE_OPTIONS = ("/size:", "/w:", "/h:", "+workarea", "-workarea", "/workarea", "+multimon")


@dataclass(frozen=True)
class SessionWindow:
    """The size an xfreerdp window has or had, and whether it is or was maximized."""

    width: int
    height: int
    maximized: bool = False

    def usable(self) -> bool:
        return self.width >= _MINIMUM and self.height >= _MINIMUM


def is_debug_line(line: str) -> bool:
    """True for a line printed only because `SDL_LOG_OPTION` was asked for."""
    return _DEBUG_LINE in line


def layout_size(line: str) -> SessionWindow | None:
    """The window size in an SDL client's "monitor layout" log line, or None for any other line."""
    found = _LAYOUT_SIZE.search(line)
    return SessionWindow(int(found.group(1)), int(found.group(2))) if found else None


class SdlWindowEvents:
    """Follows the SDL client's window through the events in its debug output."""

    def __init__(self) -> None:
        self._size: tuple[int, int] | None = None
        self._maximized = False
        self._just_restored = False
        self.fullscreen = False

    def read(self, line: str) -> None:
        found = _WINDOW_EVENT.search(line)
        if not found:
            return
        event = found.group(1)
        if event == "ENTER_FULLSCREEN":
            # A maximized window is reported as restored right before it goes full screen.
            self._maximized = self._maximized or self._just_restored
            self.fullscreen = True
        elif event == "LEAVE_FULLSCREEN":
            self._maximized = False  # reported again if it still is
            self.fullscreen = False
        elif self.fullscreen:
            return  # neither the size nor the state to go back to
        elif event in ("MAXIMIZED", "RESTORED"):
            self._just_restored = self._maximized and event == "RESTORED"
            self._maximized = event == "MAXIMIZED"
        elif event in ("SHOWN", "RESIZED", "PIXEL_SIZE_CHANGED"):
            self._just_restored = False
            self._size = int(found.group(2)), int(found.group(3))

    def window(self) -> SessionWindow | None:
        """The window as it was last seen outside full screen."""
        return SessionWindow(*self._size, self._maximized) if self._size else None


def chooses_size(extra: list[str]) -> bool:
    """True if the extra arguments say how large the window is: krdpc then leaves it alone."""
    return any(arg == "/f" or arg.startswith(_SIZE_OPTIONS) for arg in extra)


def _fits(window: SessionWindow, screens: list[tuple[int, int]]) -> bool:
    """True if a window left at this size can be shown so again: on a screen, or across several.

    One as high as the screen has no room for its title bar: that is a size FreeRDP gave it."""
    if not screens:
        return True
    if any(window.width <= width and window.height < height for width, height in screens):
        return True
    widths, heights = zip(*screens, strict=True)
    across = window.width > max(widths) or window.height > max(heights)
    return across and window.width <= sum(widths) and window.height <= sum(heights)


def opening_window(
    profile: Profile,
    remembered: SessionWindow | None,
    extra: list[str],
    screens: list[tuple[int, int]],
) -> SessionWindow | None:
    """The window to open for a computer with a chosen resolution, or None to leave it alone.

    As it was last left; otherwise as large as the resolution, made smaller in the same shape
    when that would not fit on the (first) screen. The remote desktop keeps its resolution.
    """
    if not scales_picture(profile, extra) or profile.fullscreen or chooses_size(extra):
        return None
    width, height = profile.resolution_width, profile.resolution_height
    maximized = profile.maximize or (remembered is not None and remembered.maximized)
    if remembered is not None and remembered.usable() and _fits(remembered, screens):
        return SessionWindow(remembered.width, remembered.height, maximized)
    if screens:
        share = min(_SCREEN_SHARE * screens[0][0] / width, _SCREEN_SHARE * screens[0][1] / height)
        if share < 1:
            width, height = round(width * share), round(height * share)
    return SessionWindow(width, height, maximized)


def trimmed_to_screen(
    size: tuple[int, int], asked: tuple[int, int], screens: list[tuple[int, int]]
) -> bool:
    """True if `size` is what a desktop can make of a window asked for at `asked`.

    KDE takes the borders, title bar and panel off one that would not fit on the screen."""
    for screen in screens:
        most = min(asked[0], screen[0]), min(asked[1], screen[1])
        least = min(asked[0], screen[0] - _BORDERS[0]), min(asked[1], screen[1] - _BORDERS[1])
        if least != asked and all(
            low <= now <= high for low, now, high in zip(least, size, most, strict=True)
        ):
            return True
    return False


def window_to_restore(
    remembered: SessionWindow | None, screens: list[tuple[int, int]]
) -> SessionWindow:
    """The window a maximized one that follows the window size goes back to when un-maximized.

    As large as it was before, if that fits; otherwise as it opens the first time."""
    if remembered is not None and remembered.usable() and _fits(remembered, screens):
        return SessionWindow(remembered.width, remembered.height)
    return SessionWindow(*_FIRST_SIZE)


def sdl_opening_arguments(own: list[str], profile: Profile, window: SessionWindow) -> list[str]:
    """krdpc's options for the SDL client, changed to open `window` at the chosen resolution."""
    resolution = f"{profile.resolution_width}x{profile.resolution_height}"
    changed = {
        f"/size:{resolution}": f"/size:{window.width}x{window.height}",
        SCALE_OPTION: f"{SCALE_OPTION}:{resolution}",
    }
    return [changed.get(arg, arg) for arg in own]


def sdl_log_arguments(extra: list[str]) -> list[str]:
    """The option that makes the SDL client report its window size, unless the user set logging."""
    return [] if any(arg.startswith("/log-") for arg in extra) else [SDL_LOG_OPTION]


def window_arguments(
    profile: Profile,
    window: SessionWindow | None,
    extra: list[str],
    screens: list[tuple[int, int]],
) -> list[str]:
    """The options that open the window as it was last left, or none.

    A maximized window opens as large as the screen allows (`+workarea`), and the launcher has it
    maximized; any other size that fits on the screens is asked for with `/size`, which "follow
    the window size" computers still resize from. For a computer with a
    chosen resolution `/size` is not the window's size: see `opening_window`. Full screen and
    several monitors keep what the settings say, and so do extra arguments that choose a size.
    """
    if (
        window is None
        or not (window.maximized or window.usable())
        or profile.resolution_mode == "fixed"
        or profile.fullscreen
        or profile.maximize
        or profile.multimon
        or chooses_size(extra)
    ):
        return []
    if window.maximized:
        return ["+workarea"]
    return [f"/size:{window.width}x{window.height}"] if _fits(window, screens) else []


# ---- reading a window ---------------------------------------------------------------------


_MAXIMIZED_STATES = (b"_NET_WM_STATE_MAXIMIZED_HORZ", b"_NET_WM_STATE_MAXIMIZED_VERT")


class _ClientMessage(ctypes.Structure):
    """Xlib's XClientMessageEvent, padded to the size of an XEvent (24 longs)."""

    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("message_type", ctypes.c_ulong),
        ("format", ctypes.c_int),
        ("data", ctypes.c_long * 5),
        ("padding", ctypes.c_long * 12),
    ]


class _X11:
    """Just enough of libX11 to read a window's size, state and process, and to change them."""

    CLIENT_MESSAGE = 33
    # SubstructureNotifyMask | SubstructureRedirectMask: how a window manager is addressed.
    TO_WINDOW_MANAGER = (1 << 19) | (1 << 20)

    ANY_PROPERTY_TYPE = 0
    SUCCESS = 0

    def __init__(self, library: ctypes.CDLL) -> None:
        self.lib = library
        library.XOpenDisplay.restype = ctypes.c_void_p
        library.XOpenDisplay.argtypes = [ctypes.c_char_p]
        library.XCloseDisplay.argtypes = [ctypes.c_void_p]
        library.XDefaultRootWindow.restype = ctypes.c_ulong
        library.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        library.XInternAtom.restype = ctypes.c_ulong
        library.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        library.XFree.argtypes = [ctypes.c_void_p]
        library.XGetWindowProperty.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_long,
            ctypes.c_long,
            ctypes.c_int,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte)),
        ]
        library.XGetGeometry.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
        ]

        library.XResizeWindow.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_uint,
            ctypes.c_uint,
        ]
        library.XSendEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_long,
            ctypes.POINTER(_ClientMessage),
        ]

    def maximize(self, display, window: int, on: bool) -> None:
        """Ask the window manager to maximize a window, or to un-maximize it (`_NET_WM_STATE`)."""
        horizontal, vertical = (
            self.lib.XInternAtom(display, name, 0) for name in _MAXIMIZED_STATES
        )
        message = _ClientMessage(
            type=self.CLIENT_MESSAGE,
            window=window,
            message_type=self.lib.XInternAtom(display, b"_NET_WM_STATE", 0),
            format=32,
            data=(int(on), horizontal, vertical, 1, 0),  # 1: add, 0: remove
        )
        root = self.lib.XDefaultRootWindow(display)
        self.lib.XSendEvent(
            display, root, 0, self.TO_WINDOW_MANAGER, ctypes.byref(message)
        )  # sent when the display is closed

    def values(self, display, window: int, name: str) -> list[int]:
        """A property made of 32-bit numbers (atoms, window ids, a process id); empty if unset."""
        lib = self.lib
        actual_type, actual_format = ctypes.c_ulong(), ctypes.c_int()
        count, remaining = ctypes.c_ulong(), ctypes.c_ulong()
        data = ctypes.POINTER(ctypes.c_ubyte)()
        status = lib.XGetWindowProperty(
            display,
            window,
            lib.XInternAtom(display, name.encode(), 0),
            0,
            1024,
            0,
            self.ANY_PROPERTY_TYPE,
            ctypes.byref(actual_type),
            ctypes.byref(actual_format),
            ctypes.byref(count),
            ctypes.byref(remaining),
            ctypes.byref(data),
        )
        if status != self.SUCCESS or not data:
            return []
        try:
            if actual_format.value != 32:
                return []
            # Xlib stores 32-bit items as C longs.
            items = ctypes.cast(data, ctypes.POINTER(ctypes.c_long))
            return [items[index] & 0xFFFFFFFF for index in range(count.value)]
        finally:
            lib.XFree(data)

    def size(self, display, window: int) -> tuple[int, int] | None:
        root, x, y = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_int()
        width, height = ctypes.c_uint(), ctypes.c_uint()
        border, depth = ctypes.c_uint(), ctypes.c_uint()
        ok = self.lib.XGetGeometry(
            display,
            window,
            ctypes.byref(root),
            ctypes.byref(x),
            ctypes.byref(y),
            ctypes.byref(width),
            ctypes.byref(height),
            ctypes.byref(border),
            ctypes.byref(depth),
        )
        return (width.value, height.value) if ok else None


def _load() -> _X11 | None:
    name = ctypes.util.find_library("X11")
    if name is None:
        return None
    try:
        return _X11(ctypes.CDLL(name))
    except OSError:
        return None


def _session_window(x11: _X11, display, process_id: int) -> tuple[int, SessionWindow] | None:
    """The id and state of this process's largest window, or None if it has none (yet)."""
    root = x11.lib.XDefaultRootWindow(display)
    maximized_atoms = {x11.lib.XInternAtom(display, name, 0) for name in _MAXIMIZED_STATES}
    best: tuple[int, SessionWindow] | None = None
    for window in x11.values(display, root, "_NET_CLIENT_LIST"):
        if process_id not in x11.values(display, window, "_NET_WM_PID"):
            continue
        size = x11.size(display, window)
        if size is None:
            continue
        state = set(x11.values(display, window, "_NET_WM_STATE"))
        found = SessionWindow(size[0], size[1], maximized_atoms <= state)
        if found.usable() and (
            best is None or found.width * found.height > best[1].width * best[1].height
        ):
            best = window, found
    return best


def read_session_window(process_id: int) -> SessionWindow | None:
    """The size and maximized state of the window of this process, or None.

    None when there is no X11 display, the process has no window (yet), it is in full screen
    (not a size to go back to) or anything about reading it fails: remembering the size is a
    convenience, never a reason to fail.
    """

    def read(x11: _X11, display) -> SessionWindow | None:
        found = _session_window(x11, display, process_id)
        if found is None:
            return None
        fullscreen = x11.lib.XInternAtom(display, b"_NET_WM_STATE_FULLSCREEN", 0)
        if fullscreen in x11.values(display, found[0], "_NET_WM_STATE"):
            return None
        return found[1]

    return _with_display(read)


def place_session_window(process_id: int, wanted: SessionWindow) -> bool:
    """Ask the desktop to give the window of this process this size, and to maximize it if so
    wanted; False if there is no window (yet).

    A maximized window is un-maximized first: the size is the one it goes back to later."""

    def place(x11: _X11, display) -> bool:
        found = _session_window(x11, display, process_id)
        if found is None:
            return False
        window, now = found
        if now.maximized:
            x11.maximize(display, window, False)
        if now.maximized or (now.width, now.height) != (wanted.width, wanted.height):
            x11.lib.XResizeWindow(display, window, wanted.width, wanted.height)
        if wanted.maximized:
            x11.maximize(display, window, True)
        return True

    return bool(_with_display(place))


def _with_display(action):
    """What `action(x11, display)` returns, or None without an X11 display or if it fails."""
    x11 = _load()
    if x11 is None:
        return None
    display = x11.lib.XOpenDisplay(None)
    if not display:
        return None
    try:
        return action(x11, display)
    except (OSError, ValueError, ctypes.ArgumentError):
        return None
    finally:
        x11.lib.XCloseDisplay(display)
