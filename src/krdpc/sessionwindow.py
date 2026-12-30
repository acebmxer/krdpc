"""Reading the size of a running xfreerdp window, and reusing it on the next connection.

xfreerdp has no option to remember its window and says nothing about its size when it ends,
so krdpc looks at the window while the session runs (through the X11 display, which on a
Wayland desktop is Xwayland) and keeps the last size and maximized state it saw.

FreeRDP's SDL client opens a native Wayland window that cannot be read from outside. It does
log every size it asks the remote computer for, but only at the debug level (checked with
FreeRDP 3.33.1: a log filter for just that channel does not work), so for it krdpc asks for
debug output and reads those lines. Its window cannot be read as maximized, only by size.
"""

import ctypes
import ctypes.util
import re
from dataclasses import dataclass

from krdpc.profile import Profile

# A window smaller than this is a splash or a progress box, not the session.
_MINIMUM = 200

# What makes the SDL client print the size lines, and the line that carries the size.
SDL_LOG_OPTION = "/log-level:DEBUG"
_DEBUG_LINE = "[DEBUG]"
_LAYOUT_SIZE = re.compile(r"\[disp_send_display_control_monitor_layout_pdu\].* W/H=(\d+)x(\d+)")

# Options that already decide the window's size or position: the user's own, kept.
_SIZE_OPTIONS = ("/size:", "/w:", "/h:", "+workarea", "-workarea", "/workarea", "+multimon")


@dataclass(frozen=True)
class SessionWindow:
    """The last size an xfreerdp window had, and whether it was maximized."""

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


def sdl_log_arguments(extra: list[str]) -> list[str]:
    """The option that makes the SDL client report its window size, unless the user set logging."""
    return [] if any(arg.startswith("/log-") for arg in extra) else [SDL_LOG_OPTION]


def window_arguments(profile: Profile, window: SessionWindow | None, extra: list[str]) -> list[str]:
    """The options that open the window as it was last left, or none.

    A maximized window opens maximized (`+workarea`); any other size is asked for with
    `/size`, which "follow the window size" computers still resize from. A computer with a
    fixed size, full screen or several monitors keeps what its settings say, and so does one
    whose extra arguments already choose a size.
    """
    if (
        window is None
        or not (window.maximized or window.usable())
        or profile.resolution_mode == "fixed"
        or profile.fullscreen
        or profile.maximize
        or profile.multimon
        or any(arg == "/f" or arg.startswith(_SIZE_OPTIONS) for arg in extra)
    ):
        return []
    if window.maximized:
        return ["+workarea"]
    return [f"/size:{window.width}x{window.height}"]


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
    """Just enough of libX11 to read a window's size, state and process, and to maximize it."""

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

        library.XSendEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_long,
            ctypes.POINTER(_ClientMessage),
        ]

    def maximize(self, display, window: int) -> None:
        """Ask the window manager to maximize a window (`_NET_WM_STATE`, action 1: add)."""
        horizontal, vertical = (
            self.lib.XInternAtom(display, name, 0) for name in _MAXIMIZED_STATES
        )
        message = _ClientMessage(
            type=self.CLIENT_MESSAGE,
            window=window,
            message_type=self.lib.XInternAtom(display, b"_NET_WM_STATE", 0),
            format=32,
            data=(1, horizontal, vertical, 1, 0),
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

    None when there is no X11 display, the process has no window (yet) or anything about
    reading it fails: remembering the size is a convenience, never a reason to fail.
    """
    found = _with_display(lambda x11, display: _session_window(x11, display, process_id))
    return found[1] if found else None


def maximize_session_window(process_id: int) -> bool:
    """Ask the desktop to maximize the window of this process; False if there is none (yet)."""

    def maximize(x11: _X11, display) -> bool:
        found = _session_window(x11, display, process_id)
        if found is None:
            return False
        x11.maximize(display, found[0])
        return True

    return bool(_with_display(maximize))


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
