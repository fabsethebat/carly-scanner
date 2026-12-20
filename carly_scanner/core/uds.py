"""Read-only UDS (ISO 14229) and KWP2000 (ISO 14230 over CAN) client.

Only these services are implemented (and the safety guard permits nothing else):

UDS:  0x10 session (default/extended only), 0x19 ReadDTCInformation,
      0x22 ReadDataByIdentifier, 0x3E TesterPresent
KWP:  0x18 ReadDTCByStatus, 0x1A ReadECUIdentification

Addressing is left to the caller (see ``profiles/bmw``) via an async
``address`` callback that prepares the adapter for one target ECU.

Why not udsoncan / can-isotp? Both expect a raw CAN interface (socketcan etc.).
The ELM327 performs ISO-TP in firmware and only exposes "send payload, print
frames", so neither library's transport layer fits; we keep our own thin client
and reuse only standard definitions (NRCs, DTC status bits) written out below.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from carly_scanner.core.isotp import EcuMessage
from carly_scanner.core.session import Session

# ISO 14229-1 negative response codes (standard names).
NRC = {
    0x10: "generalReject",
    0x11: "serviceNotSupported",
    0x12: "subFunctionNotSupported",
    0x13: "incorrectMessageLengthOrInvalidFormat",
    0x14: "responseTooLong",
    0x21: "busyRepeatRequest",
    0x22: "conditionsNotCorrect",
    0x24: "requestSequenceError",
    0x25: "noResponseFromSubnetComponent",
    0x26: "failurePreventsExecutionOfRequestedAction",
    0x31: "requestOutOfRange",
    0x33: "securityAccessDenied",
    0x35: "invalidKey",
    0x36: "exceededNumberOfAttempts",
    0x37: "requiredTimeDelayNotExpired",
    0x70: "uploadDownloadNotAccepted",
    0x72: "generalProgrammingFailure",
    0x78: "requestCorrectlyReceived-ResponsePending",
    0x7E: "subFunctionNotSupportedInActiveSession",
    0x7F: "serviceNotSupportedInActiveSession",
}

# ISO 14229-1 DTC status bits (bit 0 .. bit 7).
DTC_STATUS_BITS = [
    "testFailed",
    "testFailedThisOperationCycle",
    "pendingDTC",
    "confirmedDTC",
    "testNotCompletedSinceLastClear",
    "testFailedSinceLastClear",
    "testNotCompletedThisOperationCycle",
    "warningIndicatorRequested",
]


def uds_status_text(status: int) -> str:
    names = [n for i, n in enumerate(DTC_STATUS_BITS) if status & (1 << i)]
    return ", ".join(names) or "—"


@dataclass
class UdsResponse:
    request: bytes
    data: bytes = b""  # positive response payload incl. SID+0x40
    nrc: int | None = None
    can_id: int | None = None
    raw: list[str] = field(default_factory=list)  # hex of every message received
    error: str | None = None

    @property
    def ok(self) -> bool:
        return bool(self.data) and self.nrc is None

    @property
    def responded(self) -> bool:
        return bool(self.data) or self.nrc is not None

    def describe(self) -> str:
        if self.ok:
            return "positive"
        if self.nrc is not None:
            return f"NRC 0x{self.nrc:02X} {NRC.get(self.nrc, '(unknown NRC)')}"
        return self.error or "no response"


@dataclass
class DtcRecord:
    """One fault code as reported by a module. ``code`` is shown as hex — the
    meaning of manufacturer codes is NOT known to this program."""

    code: int
    code_bytes: int  # 2 (KWP) or 3 (UDS)
    status: int
    status_text: str
    raw: bytes

    @property
    def code_hex(self) -> str:
        return f"{self.code:0{self.code_bytes * 2}X}"


AddressFn = Callable[[], Awaitable[None]]


class UdsClient:
    def __init__(
        self,
        session: Session,
        address: AddressFn,
        *,
        ext_addressing: bool = False,
        timeout: float = 3.0,
    ) -> None:
        self.s = session
        self.address = address
        self.ext = ext_addressing
        self.timeout = timeout

    async def request(self, payload: bytes, *, expect: int | None = None) -> UdsResponse:
        async with self.s.transaction():
            await self.address()
            res = await self.s.request(
                payload, expect=expect, timeout=self.timeout, ext_addressing=self.ext
            )
        return interpret(payload, res.messages, res.errors)

    # -- UDS -------------------------------------------------------------
    async def tester_present(self) -> UdsResponse:
        return await self.request(b"\x3e\x00", expect=1)

    async def session_control(self, sub: int) -> UdsResponse:
        if sub not in (0x01, 0x03):
            raise ValueError("only default (0x01) / extended (0x03) sessions are permitted")
        return await self.request(bytes([0x10, sub]))

    async def read_dtcs_uds(self, mask: int = 0xFF) -> tuple[UdsResponse, list[DtcRecord]]:
        r = await self.request(bytes([0x19, 0x02, mask]))
        out: list[DtcRecord] = []
        if r.ok and len(r.data) >= 3 and r.data[1] == 0x02:
            body = r.data[3:]  # after 59 02 <availability mask>
            for i in range(0, len(body) - 3, 4):
                rec = body[i : i + 4]
                code = int.from_bytes(rec[:3], "big")
                out.append(DtcRecord(code, 3, rec[3], uds_status_text(rec[3]), bytes(rec)))
        return r, out

    async def read_did(self, did: int) -> UdsResponse:
        return await self.request(bytes([0x22, did >> 8, did & 0xFF]))

    # -- KWP2000 ---------------------------------------------------------
    async def read_dtcs_kwp(self) -> tuple[UdsResponse, list[DtcRecord]]:
        # 18 02 FF FF: ReadDTCByStatus, all statuses, all groups. BMW E-series modules
        # want group FFFF (verified on E87 D-CAN); the ISO 14230 form FF00 is rejected.
        r = await self.request(b"\x18\x02\xff\xff")
        out: list[DtcRecord] = []
        if r.ok and len(r.data) >= 2:
            body = r.data[2:]  # after 58 <count>
            for i in range(0, len(body) - 2, 3):
                rec = body[i : i + 3]
                code = int.from_bytes(rec[:2], "big")
                # KWP status bit meanings are manufacturer specific → raw only.
                out.append(DtcRecord(code, 2, rec[2], "meaning UNVERIFIED", bytes(rec)))
        return r, out

    async def read_ident_kwp(self, option: int = 0x80) -> UdsResponse:
        return await self.request(bytes([0x1A, option]))


def interpret(request: bytes, msgs: list[EcuMessage], errors: list[str]) -> UdsResponse:
    """Pick the final answer: skip 0x78 'response pending' NRCs."""
    r = UdsResponse(request)
    sid = request[0]
    final: EcuMessage | None = None
    for m in msgs:
        r.raw.append(m.hex())
        d = m.data
        if len(d) >= 3 and d[0] == 0x7F and d[1] == sid and d[2] == 0x78:
            continue
        if d and (d[0] == sid + 0x40 or (d[0] == 0x7F and len(d) >= 3 and d[1] == sid)):
            final = m
    if final is None:
        r.error = "; ".join(errors) if errors else "no response"
        return r
    r.can_id = final.can_id
    if final.data[0] == 0x7F:
        r.nrc = final.data[2]
    else:
        r.data = final.data
    if not final.complete:
        r.error = "incomplete multi-frame response"
    return r
