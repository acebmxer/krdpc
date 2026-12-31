"""Reading the certificate xfreerdp could not verify out of its output."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class CertificateInfo:
    common_name: str
    subject: str
    issuer: str
    valid_from: str
    valid_to: str
    thumbprint: str  # SHA-256 as 64 lowercase hex digits
    changed: bool  # xfreerdp says it differs from one it saw before


def _field(text: str, label: str) -> str:
    match = re.search(rf"^\s*{re.escape(label)}:\s+(.*?)\s*$", text, re.MULTILINE)
    return match.group(1) if match else ""


# What xfreerdp prints when the certificate is not the one it saved for that computer: the
# new one's details, then the saved one's, instead of the "Certificate details for ..." of a
# first visit.
_NEW_DETAILS = "New Certificate details:"
_OLD_DETAILS = "Old Certificate details:"
_CHANGED_MARKERS = ("HOST IDENTIFICATION HAS CHANGED", "has changed!!!", _NEW_DETAILS)


def parse_certificate(output: str) -> CertificateInfo | None:
    """The certificate details xfreerdp printed, or None if it printed none."""
    if _NEW_DETAILS in output:
        # Only the new certificate's details: the saved one has fields of the same names.
        details = output.split(_NEW_DETAILS, 1)[1].split(_OLD_DETAILS, 1)[0]
    elif "Certificate details for" in output:
        details = output
    else:
        return None
    digits = _field(details, "Thumbprint").replace(":", "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digits):
        return None
    return CertificateInfo(
        common_name=_field(details, "Common Name"),
        subject=_field(details, "Subject"),
        issuer=_field(details, "Issuer"),
        valid_from=_field(details, "Valid from"),
        valid_to=_field(details, "Valid to"),
        thumbprint=digits,
        changed=any(marker in output for marker in _CHANGED_MARKERS),
    )


def format_thumbprint(thumbprint: str) -> str:
    """`ab:cd:...` for showing to a person."""
    return ":".join(thumbprint[i : i + 2] for i in range(0, len(thumbprint), 2))
