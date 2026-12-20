"""Candidate E-series D-CAN module addresses.

!!! UNVERIFIED !!!
These address → name pairs are *candidates* from commonly published E-series
diagnostic address lists. None of them have been confirmed against the real
car. The UI therefore always shows the raw address, marks every name as
UNVERIFIED, and the full scan (0x00-0x7F) does not depend on this table at
all — it only uses it to label addresses that answered.

Confirm a name by comparing with a known-good tool (ISTA/INPA/Carly) and then
move it into ``VERIFIED`` below together with a note of how it was verified.
"""

from __future__ import annotations

UNVERIFIED = "UNVERIFIED"

# address -> candidate name (UNVERIFIED)
CANDIDATES: dict[int, str] = {
    0x00: "JBBF (junction box)",
    0x01: "MRS / ACSM (airbag)",
    0x12: "DME / DDE (engine)",
    0x18: "EGS (automatic transmission)",
    0x29: "DSC (stability/ABS)",
    0x40: "CAS (car access)",
    0x60: "KOMBI (instrument)",
    0x72: "FRM (footwell module / lights)",
    0x78: "IHKA (climate control)",
}

# address -> (name, how it was verified). Empty until confirmed on the real car.
VERIFIED: dict[int, tuple[str, str]] = {}

QUICK_SCAN = sorted(CANDIDATES)
FULL_SCAN = list(range(0x00, 0x80))


def module_name(addr: int) -> tuple[str, bool]:
    """Return ``(label, verified)``."""
    if addr in VERIFIED:
        return VERIFIED[addr][0], True
    if addr in CANDIDATES:
        return f"{CANDIDATES[addr]} — {UNVERIFIED}", False
    return f"unknown module — {UNVERIFIED}", False
