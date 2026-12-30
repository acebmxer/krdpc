"""Turn a profile into the `xfreerdp` command line."""

import shlex
from pathlib import PurePath

from krdpc.profile import Profile


class CommandError(ValueError):
    """A profile that cannot be turned into a command; the message is for the user."""


# Scales the picture to the window. A size after it means different things: FreeRDP's SDL client
# takes it as the remote desktop's resolution and /size as the window's size; xfreerdp the other
# way round, but it then opens the window at the resolution anyway (3.34).
SCALE_OPTION = "/smart-sizing"

# How the picture and the window fit each other, in the ways xfreerdp accepts them.
_FIT_OPTIONS = ("/smart-sizing", "+smart-sizing", "/dynamic-resolution", "+dynamic-resolution")

# What each quality level turns off or on. xfreerdp options verified against 3.33.1.
_QUALITY = {
    "poor": ["-wallpaper", "-themes", "-fonts"],
    "medium": ["-wallpaper", "-themes"],
    "good": ["-wallpaper"],
    "best": ["+aero", "+menu-anims"],
}

_SOUND = {
    "off": ["/audio-mode:none"],
    "local": ["/audio-mode:redirect", "/sound"],
    "remote": ["/audio-mode:server"],
}


def scales_picture(profile: Profile, extra: list[str]) -> bool:
    """True if the remote desktop keeps the chosen resolution, scaled to the window."""
    return (
        profile.resolution_mode == "fixed"
        and not profile.multimon
        and not any(arg.startswith(_FIT_OPTIONS) for arg in extra)
    )


def build_command(
    profile: Profile,
    executable: str = "xfreerdp",
    password: str | None = None,
    gateway_password: str | None = None,
) -> list[str]:
    """The arguments that start `profile`, the executable first.

    A password is included only when one is given, and the caller must then hand
    the arguments to xfreerdp through a pipe (`/args-from:stdin`), never on its
    command line, where any program could read them.
    """
    if not profile.server.strip():
        raise CommandError("This computer has no server address.")
    for secret in (password, gateway_password):
        if secret and ("\n" in secret or "\r" in secret):
            raise CommandError("A password cannot contain a line break.")

    try:
        extra = shlex.split(profile.extra_arguments)
    except ValueError as error:
        raise CommandError(f"The extra arguments are not valid: {error}.") from None

    args = [executable, f"/v:{profile.server.strip()}", f"/t:{profile.name}"]
    if profile.username:
        args.append(f"/u:{profile.username}")
    # Always sent, even empty: without a domain xfreerdp stops to ask for one.
    args.append(f"/d:{profile.domain}")
    if password is not None:
        args.append(f"/p:{password}")

    if profile.fullscreen:
        args.append("/f")
    elif profile.maximize:
        args.append("+workarea")
    if profile.resolution_mode == "fixed":
        args.append(f"/size:{profile.resolution_width}x{profile.resolution_height}")
    # A chosen size is the remote desktop's resolution, and stays that whatever size the window
    # is: the picture is scaled to the window. /size alone would lock the window to that size
    # (#35), and with /dynamic-resolution the remote desktop would follow the window. Several
    # monitors set the resolution themselves. xfreerdp refuses the two options together, so
    # one in the extra arguments replaces ours.
    if scales_picture(profile, extra):
        args.append(SCALE_OPTION)
    elif not any(arg.startswith(_FIT_OPTIONS) for arg in extra):
        args.append("/dynamic-resolution")
    if profile.multimon:
        args.append("+multimon")
    if profile.color_depth != "auto":
        args.append(f"/bpp:{profile.color_depth}")
    args += _QUALITY[profile.quality]

    args.append("+clipboard" if profile.clipboard else "-clipboard")
    args += _SOUND[profile.sound]
    if profile.microphone:
        args.append("/microphone")
    if profile.drive:
        args.append(_drive_argument(profile.drive))
    if profile.share_printers:
        args.append("/printer")
    if profile.share_usb:
        args.append("/usb:auto")

    if profile.security != "auto":
        args.append(f"/sec:{profile.security}")
    if profile.ignore_certificate:
        args.append("/cert:ignore")
    elif profile.trusted_certificate:
        args.append(f"/cert:fingerprint:sha256:{profile.trusted_certificate}")
    if profile.gateway_server:
        args.append(_gateway_argument(profile, gateway_password))
    if profile.network != "auto":
        args.append(f"/network:{profile.network}")
    if profile.reconnect_attempts:
        args += ["+auto-reconnect", f"/auto-reconnect-max-retries:{profile.reconnect_attempts}"]
    if profile.timeout:
        args.append(f"/timeout:{profile.timeout * 1000}")
    if profile.console:
        args.append("+admin")
    if profile.client_name:
        args.append(f"/client-hostname:{profile.client_name}")
    if profile.keyboard_layout:
        args.append(f"/kbd:layout:{profile.keyboard_layout}")
    if profile.program:
        args.append(f"/shell:{profile.program}")

    args += extra
    if any(("\n" in arg or "\r" in arg) for arg in args):
        raise CommandError("A setting contains a line break, which xfreerdp cannot take.")
    return args


def _drive_argument(path: str) -> str:
    """`/drive:<name>,<path>`; the share is named after the folder."""
    name = PurePath(path).name.replace(",", " ").strip() or "share"
    return f"/drive:{name},{path}"


def _gateway_argument(profile: Profile, gateway_password: str | None) -> str:
    parts = [("g", profile.gateway_server), ("u", profile.gateway_username)]
    parts.append(("d", profile.gateway_domain))
    if gateway_password:
        parts.append(("p", gateway_password))
    for _, value in parts:
        if "," in value:
            raise CommandError("The gateway settings and password cannot contain commas.")
    return "/gateway:" + ",".join(f"{key}:{value}" for key, value in parts if value)
