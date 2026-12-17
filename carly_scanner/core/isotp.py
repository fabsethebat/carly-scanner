"""ELM327 response parsing and ISO-TP (ISO 15765-2) multi-frame reassembly.

The ELM327 performs ISO-TP flow control itself, but it prints the individual
CAN frames. With headers on (``ATH1``) each line is ``<CAN-ID> <PCI> <data…>``;
we reassemble per CAN-ID here so responses from several ECUs that arrive
interleaved are kept apart.

Also handles the headers-off format (``014`` / ``0: 49 02 …`` / ``1: …``)
so the parser works regardless of adapter state.
"""

from __future__ import annotations

from dataclasses import dataclass, field

ELM_ERRORS = (
    "NO DATA",
    "CAN ERROR",
    "BUS ERROR",
    "BUS BUSY",
    "BUFFER FULL",
    "DATA ERROR",
    "<DATA ERROR",
    "<RX ERROR",
    "FB ERROR",
    "UNABLE TO CONNECT",
    "STOPPED",
    "ACT ALERT",
    "LV RESET",
    "ERR",
    "?",
)
_NOISE_PREFIXES = ("SEARCHING", "BUS INIT", "OK")


TESTER_ADDRESS = 0xF1


class IsoTpError(Exception):
    pass


@dataclass
class EcuMessage:
    """One reassembled diagnostic message from one ECU."""

    can_id: int | None  # None when headers were off
    data: bytes
    ext_addr: int | None = None  # first byte when CAN extended addressing is used
    complete: bool = True

    def hex(self) -> str:
        return self.data.hex(" ").upper()


@dataclass
class ParseResult:
    messages: list[EcuMessage] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def no_data(self) -> bool:
        return not self.messages


def split_lines(raw: str) -> list[str]:
    out = []
    for line in raw.replace("\r", "\n").split("\n"):
        line = line.strip()
        if line:
            out.append(line)
    return out


def _is_hex(s: str) -> bool:
    if not s:
        return False
    try:
        int(s, 16)
    except ValueError:
        return False
    return True


def _classify(line: str) -> str | None:
    """Return an error string for ELM status lines, '' for noise, None for data."""
    u = line.upper()
    for p in _NOISE_PREFIXES:
        if u.startswith(p):
            return ""
    for e in ELM_ERRORS:
        if u.startswith(e):
            return u
    return None


def _tokens(line: str, header_len: int | None) -> tuple[str | None, bytes]:
    """Split a data line into (header, payload bytes). header_len in hex chars."""
    if " " in line:
        toks = line.split()
        header = None
        if header_len and len(toks[0]) == header_len and len(toks[0]) != 2:
            header = toks[0]
            toks = toks[1:]
        elif header_len == 8 and len(toks) >= 4 and all(len(t) == 2 for t in toks[:4]):
            # 29-bit headers printed as four bytes
            header = "".join(toks[:4])
            toks = toks[4:]
        if not all(len(t) == 2 and _is_hex(t) for t in toks):
            raise IsoTpError(f"bad data line {line!r}")
        return header, bytes(int(t, 16) for t in toks)
    s = line
    header = None
    if header_len:
        header, s = s[:header_len], s[header_len:]
    if len(s) % 2 or not _is_hex(s):
        raise IsoTpError(f"bad data line {line!r}")
    return header, bytes.fromhex(s)


class _Assembler:
    def __init__(self) -> None:
        self.expected = 0
        self.buf = bytearray()
        self.next_seq = 1
        self.done: list[bytes] = []
        self.partial = False

    def feed(self, frame: bytes) -> None:
        if not frame:
            return
        pci = frame[0] >> 4
        if pci == 0:  # single frame
            ln = frame[0] & 0x0F
            if ln == 0 and len(frame) > 1:  # CAN-FD escape: length in next byte
                ln = frame[1]
                self.done.append(bytes(frame[2 : 2 + ln]))
            else:
                if ln > len(frame) - 1:
                    raise IsoTpError(f"single frame truncated ({len(frame) - 1}/{ln})")
                self.done.append(bytes(frame[1 : 1 + ln]))
        elif pci == 1:  # first frame
            if len(frame) < 2:
                raise IsoTpError("truncated first frame")
            if self.partial:
                self.done.append(bytes(self.buf))  # flush unterminated message
            self.expected = ((frame[0] & 0x0F) << 8) | frame[1]
            self.buf = bytearray(frame[2:])
            self.next_seq = 1
            self.partial = True
            self._maybe_finish()
        elif pci == 2:  # consecutive frame
            if not self.partial:
                raise IsoTpError("consecutive frame without first frame")
            seq = frame[0] & 0x0F
            if seq != self.next_seq:
                raise IsoTpError(f"sequence error: got {seq}, expected {self.next_seq}")
            self.next_seq = (self.next_seq + 1) & 0x0F
            self.buf.extend(frame[1:])
            self._maybe_finish()
        elif pci == 3:  # flow control from the other side — ignore
            return
        else:
            raise IsoTpError(f"unknown PCI 0x{frame[0]:02X}")

    def _maybe_finish(self) -> None:
        if len(self.buf) >= self.expected:
            self.done.append(bytes(self.buf[: self.expected]))
            self.buf = bytearray()
            self.partial = False


def parse_response(
    raw: str,
    *,
    headers: bool = True,
    header_len: int = 3,
    ext_addressing: bool = False,
) -> ParseResult:
    """Parse the text an ELM327 printed for one request.

    ``headers``: whether ATH1 was active.  ``header_len``: 3 for 11-bit CAN,
    8 for 29-bit.  ``ext_addressing``: first data byte of every frame is an
    ISO 15765 extended address (BMW D-CAN), which is stripped before the PCI.
    """
    res = ParseResult()
    lines = split_lines(raw)
    if headers:
        asm: dict[str, _Assembler] = {}
        ext: dict[str, int] = {}
        order: list[str] = []
        for line in lines:
            cls = _classify(line)
            if cls is not None:
                if cls:
                    res.errors.append(cls)
                continue
            try:
                hdr, frame = _tokens(line, header_len)
            except IsoTpError as e:
                res.errors.append(str(e))
                continue
            key = hdr or "?"
            # Strip the extended-address byte only if it is there: it is the tester
            # address 0xF1 in replies, and a PCI byte can never start with 0xF.
            # Robust whether or not the adapter already removed it from the display.
            if ext_addressing and frame and frame[0] == TESTER_ADDRESS:
                ext[key] = frame[0]
                frame = frame[1:]
            if key not in asm:
                asm[key] = _Assembler()
                order.append(key)
            try:
                asm[key].feed(frame)
            except IsoTpError as e:
                res.errors.append(f"{key}: {e}")
        for key in order:
            a = asm[key]
            can_id = int(key, 16) if _is_hex(key) else None
            for msg in a.done:
                res.messages.append(EcuMessage(can_id, msg, ext.get(key)))
            if a.partial:
                res.errors.append(f"{key}: incomplete multi-frame ({len(a.buf)}/{a.expected})")
                res.messages.append(EcuMessage(can_id, bytes(a.buf), ext.get(key), False))
        return res

    # headers off -------------------------------------------------------
    multi: bytearray | None = None
    expected = 0
    for line in lines:
        cls = _classify(line)
        if cls is not None:
            if cls:
                res.errors.append(cls)
            continue
        s = line.replace(" ", "")
        if ":" in line:
            idx, _, rest = line.partition(":")
            if multi is None:
                multi = bytearray()
            try:
                _, b = _tokens(rest.strip(), None)
            except IsoTpError as e:
                res.errors.append(str(e))
                continue
            multi.extend(b)
            del idx
        elif multi is None and len(s) == 3 and _is_hex(s):
            expected = int(s, 16)
            multi = bytearray()
        else:
            try:
                _, b = _tokens(line, None)
            except IsoTpError as e:
                res.errors.append(str(e))
                continue
            res.messages.append(EcuMessage(None, b))
    if multi is not None:
        data = bytes(multi[:expected]) if expected else bytes(multi)
        res.messages.append(EcuMessage(None, data, complete=len(multi) >= expected))
    return res
