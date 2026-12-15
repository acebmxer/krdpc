from krdpc.certificate import format_thumbprint, parse_certificate

THUMB = "ab:cd:ef:01:23:45:67:89:ab:cd:ef:01:23:45:67:89:ab:cd:ef:01:23:45:67:89:ab:cd:ef:01:23:45:67:89"

OUTPUT = f"""[00:00:00:000] [1:2] [WARN][com.freerdp.crypto] - [verify_cb]: failure
   Certificate details for 192.0.2.10:3389 (RDP-Server):
        Common Name: (null)
        Subject:     C = XX, L = Default City, O = Example Ltd
        Issuer:      C = XX, L = Default City, O = Example Ltd
        Valid from:  Jul 27 21:49:36 2026 GMT
        Valid to:    Jul 28 21:49:36 2026 GMT
        Thumbprint:  {THUMB.upper()}
The above X.509 certificate could not be verified.
"""


def test_reads_the_details():
    info = parse_certificate(OUTPUT)
    assert info.subject == "C = XX, L = Default City, O = Example Ltd"
    assert info.issuer == info.subject
    assert info.valid_from == "Jul 27 21:49:36 2026 GMT"
    assert info.valid_to == "Jul 28 21:49:36 2026 GMT"
    assert info.thumbprint == THUMB.replace(":", "")
    assert info.changed is False


def test_notices_a_changed_certificate():
    changed = OUTPUT + "@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @\n"
    assert parse_certificate(changed).changed is True


CHANGED_OUTPUT = """[00:00:00:000] [1:2] [ERROR][com.freerdp.crypto] - [tls_print_certificate_error]: New host key for 192.0.2.10:3389
[00:00:00:000] [1:2] [ERROR][com.freerdp.crypto] - [tls_print_certificate_error]: @    WARNING: NEW HOST IDENTIFICATION!     @
!!!Certificate for 192.0.2.10:3389 (RDP-Server) has changed!!!

New Certificate details:
\tCommon Name: (null)
\tSubject:     C = XX, L = Default City, O = Example Ltd
\tIssuer:      C = XX, L = Default City, O = Example Ltd
\tValid from:  Nov  4 11:05:29 2026 GMT
\tValid to:    Nov  1 11:05:29 2036 GMT
\tThumbprint:  70:93:eb:ea:2e:7c:42:c5:63:ee:ce:ee:5e:31:0b:c1:6e:d7:2c:55:cd:cd:ed:e5:f1:00:e1:ae:ae:56:1f:66

Old Certificate details:
\tSubject:     CN = Old
\tIssuer:      CN = Old
\tValid from:  Oct 18 04:32:08 2026 GMT
\tValid to:    Oct 17 04:32:08 2036 GMT
\tThumbprint:  88:73:78:bb:3e:64:10:b6:0f:8b:39:0c:de:40:e3:67:82:4b:a4:30:6b:0d:4c:80:49:49:f7:e7:56:fb:e1:8b

The above X.509 certificate does not match the certificate used for previous connections.
"""


def test_reads_the_new_certificate_when_a_saved_one_has_changed():
    info = parse_certificate(CHANGED_OUTPUT)
    assert info.thumbprint == "7093ebea2e7c42c563eeceee5e310bc16ed72c55cdcdede5f100e1aeae561f66"
    assert info.subject == "C = XX, L = Default City, O = Example Ltd"
    assert info.valid_from == "Nov  4 11:05:29 2026 GMT"
    assert info.changed is True


def test_no_certificate_in_ordinary_output():
    assert parse_certificate("[ERROR] connect failed\n") is None


def test_a_thumbprint_of_the_wrong_length_is_ignored():
    assert parse_certificate("Certificate details for x:1\nThumbprint:  ab:cd\n") is None


def test_format_thumbprint():
    assert format_thumbprint("abcdef") == "ab:cd:ef"
