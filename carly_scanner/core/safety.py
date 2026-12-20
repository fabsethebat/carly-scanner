"""Command safety guard.

Everything sent to an adapter passes through :func:`check_command`. It is a
*whitelist*: anything not explicitly known to be read-only is refused. This is
the single choke point that enforces the project's hard rules:

* no writes / coding / security access / routines / resets / bootloader
  (UDS 0x2E, 0x27, 0x31, 0x11, 0x14, 0x28, 0x2F, 0x3B, 0x34-0x37, 0x3D, 0x85 ...)
* no adapter-firmware commands (AT@BL, ATBLUS, AT HEALTH, ATPP..., ATBRD ...)
* OBD mode 04 (clear DTCs) only against the mock, or against real hardware
  when the user explicitly started the program with ``--allow-clear-dtc``.

:func:`check_command` is stateless — it assumes ``payload[0]`` is the service.
Whether that holds depends on the adapter's addressing mode, so
:class:`carly_scanner.core.session.Session` adds a second, stateful check: no
diagnostic payload while the header is 0x6xx (or unknown) and no CAN extended
address (``ATCEA``) is set, because the ECU would read the bytes shifted by one.
"""

from __future__ import annotations

import re


class BlockedCommand(Exception):
    """A command was refused by the safety guard."""


# AT commands (without the leading "AT", upper case, spaces removed).
# Exact matches:
_AT_EXACT = {
    "Z",
    "WS",
    "D",
    "I",
    "@1",
    "@2",
    "E0",
    "E1",
    "L0",
    "L1",
    "S0",
    "S1",
    "H0",
    "H1",
    "DP",
    "DPN",
    "RV",
    "AT0",
    "AT1",
    "AT2",
    "CAF1",
    "AR",
    "CRA",
    "CEA",
    "CFC0",
    "CFC1",
    "PC",
    "M0",
    "R0",
    "R1",
    "D0",
    "D1",
    "AL",
    "NL",
}
# Regex matches (parameterised commands):
_AT_PATTERNS = [
    re.compile(r"^SPA?[0-9A-C]$"),  # set protocol / auto with fallback
    re.compile(r"^TPA?[0-9A-C]$"),  # try protocol
    re.compile(r"^ST[0-9A-F]{2}$"),  # response timeout
    re.compile(r"^SH([0-9A-F]{3}|[0-9A-F]{6}|[0-9A-F]{8})$"),  # header
    re.compile(r"^CRA[0-9A-FX]{3}([0-9A-FX]{5})?$"),  # receive filter
    re.compile(r"^CEA[0-9A-F]{2}$"),  # CAN extended address
    re.compile(r"^FCSH([0-9A-F]{3}|[0-9A-F]{8})$"),  # flow control header
    re.compile(r"^FCSD([0-9A-F]{2}){1,5}$"),  # flow control data
    re.compile(r"^FCSM[0-2]$"),  # flow control mode
]

# Read-only services. Value = allowed sub-function / first-byte set (None = any).
_SERVICES: dict[int, set[int] | None] = {
    0x01: None,  # OBD current data
    0x02: None,  # OBD freeze frame
    0x03: None,  # OBD stored DTCs
    0x06: None,  # OBD test results
    0x07: None,  # OBD pending DTCs
    0x09: None,  # OBD vehicle info
    0x0A: None,  # OBD permanent DTCs
    0x10: {0x01, 0x03, 0x81, 0x83},  # UDS session: default / extended only (never 0x02 programming)
    0x17: None,  # KWP2000 ReadStatusOfDTC
    0x18: None,  # KWP2000 ReadDTCByStatus
    0x19: None,  # UDS ReadDTCInformation (all sub-functions are reads)
    0x1A: None,  # KWP2000 ReadECUIdentification
    0x21: None,  # KWP2000 ReadDataByLocalIdentifier
    0x22: None,  # UDS ReadDataByIdentifier
    0x3E: None,  # TesterPresent (also used for module discovery)
}
_CLEAR_DTC_OBD = 0x04

_HEX = re.compile(r"^[0-9A-F]+$")


def normalize(cmd: str) -> str:
    return cmd.replace(" ", "").replace("\r", "").replace("\n", "").upper()


def check_command(cmd: str, *, is_real: bool, allow_clear: bool = False) -> None:
    """Raise :class:`BlockedCommand` unless ``cmd`` is known to be safe."""
    # Exactly one printable line: a CR/LF inside would make the adapter execute
    # several commands while the guard only judged their concatenation.
    if any(not (0x20 <= ord(ch) < 0x7F) for ch in cmd) or ">" in cmd:
        raise BlockedCommand(f"control characters / multiple commands not allowed: {cmd!r}")
    c = normalize(cmd)
    if not c:
        raise BlockedCommand("empty command")
    if c.startswith("AT"):
        body = c[2:]
        if body == "CAF0":
            # Raw (unformatted) CAN would let payload bytes bypass the service check.
            raise BlockedCommand("ATCAF0 is not allowed (bypasses service whitelist)")
        if body in _AT_EXACT or any(p.match(body) for p in _AT_PATTERNS):
            return
        raise BlockedCommand(f"AT command not on whitelist: {cmd!r}")
    if c.startswith("ST") or c.startswith("VT"):
        raise BlockedCommand(f"OBDLink/vLinker extension commands are not allowed: {cmd!r}")
    if not _HEX.match(c):
        raise BlockedCommand(f"not a hex payload: {cmd!r}")
    if len(c) % 2 == 1:
        # ELM327 allows a single trailing hex digit = expected response count.
        c = c[:-1]
    if len(c) < 2:
        raise BlockedCommand(f"payload too short: {cmd!r}")
    data = bytes.fromhex(c)
    sid = data[0]
    if sid == _CLEAR_DTC_OBD:
        if len(data) != 1:
            raise BlockedCommand("mode 04 takes no parameters")
        if is_real and not allow_clear:
            raise BlockedCommand(
                "mode 04 (clear DTCs) against real hardware requires --allow-clear-dtc"
            )
        return
    if sid not in _SERVICES:
        raise BlockedCommand(f"service 0x{sid:02X} is not on the read-only whitelist")
    allowed_sub = _SERVICES[sid]
    if allowed_sub is not None and (len(data) < 2 or data[1] not in allowed_sub):
        raise BlockedCommand(f"service 0x{sid:02X} sub-function not allowed: {cmd!r}")
