"""Candidate BMW diagnostic addresses, one table per chassis generation.

!!! UNVERIFIED !!!
These address → name pairs are *candidates* taken from commonly published
BMW diagnostic address lists (EDIABAS / ISTA style ECU lists). None of them
has been confirmed against a real car. The UI therefore always shows the raw
address and marks every name as UNVERIFIED.

The tables only control two things: the **labels** shown for addresses that
answered, and the **quick-scan** address list. The full scan (0x00-0x7F) does
not depend on them at all.

Confirm a name by comparing with a known-good tool (ISTA/INPA/Carly) and then
move it into that table's ``verified`` dict together with a note of how it
was verified. Do not add addresses that are not in widely published lists.
"""

from __future__ import annotations

from dataclasses import dataclass, field

UNVERIFIED = "UNVERIFIED"


@dataclass(frozen=True)
class ChassisTable:
    key: str  # "e" / "f" / "g"
    title: str
    # address -> candidate name (UNVERIFIED)
    candidates: dict[int, str]
    # address -> (name, how it was verified). Empty until confirmed on a real car.
    verified: dict[int, tuple[str, str]] = field(default_factory=dict)

    @property
    def quick_scan(self) -> list[int]:
        return sorted(set(self.candidates) | set(self.verified))

    def name(self, addr: int) -> tuple[str, bool]:
        """Return ``(label, verified)``."""
        if addr in self.verified:
            return self.verified[addr][0], True
        if addr in self.candidates:
            return f"{self.candidates[addr]} — {UNVERIFIED}", False
        return f"unknown module — {UNVERIFIED}", False


# E-series with D-CAN on the OBD socket (production from 03/2007 onwards,
# e.g. E8x/E9x/E6x/E7x). Earlier E-series reach their modules over K-line only.
E_SERIES = ChassisTable(
    key="e",
    title="E-series D-CAN (03/2007+)",
    candidates={
        0x00: "JBBF (junction box)",
        0x01: "MRS / ACSM (airbag)",
        0x02: "SZL (steering column switch cluster)",
        0x12: "DME / DDE (engine)",
        0x18: "EGS (automatic transmission)",
        0x29: "DSC (stability/ABS)",
        0x40: "CAS (car access)",
        0x60: "KOMBI (instrument)",
        0x64: "PDC (park distance control)",
        0x72: "FRM (footwell module / lights)",
        0x78: "IHKA (climate control)",
    },
)

# F-series (UDS throughout; same 0x6F1 + extended-address scheme on D-CAN,
# routed by the central gateway).
F_SERIES = ChassisTable(
    key="f",
    title="F-series",
    candidates={
        0x01: "ACSM (airbag)",
        0x10: "ZGW (central gateway)",
        0x12: "DME / DDE (engine)",
        0x18: "EGS (automatic transmission)",
        0x29: "DSC (stability/ABS)",
        0x30: "EPS (electric power steering)",
        0x40: "FEM / BDC (body domain controller)",
        0x60: "KOMBI (instrument)",
        0x63: "HU (head unit CIC / NBT)",
        0x78: "IHKA (climate control)",
    },
)

# G-series: module diagnostics mainly over DoIP (Ethernet). Not implemented —
# deliberately no labels and no quick-scan list. The full scan still runs.
G_SERIES = ChassisTable(key="g", title="G-series (not supported)", candidates={})

TABLES: dict[str, ChassisTable] = {t.key: t for t in (E_SERIES, F_SERIES, G_SERIES)}

# Backwards-compatible names (E-series table).
CANDIDATES = E_SERIES.candidates
VERIFIED = E_SERIES.verified
QUICK_SCAN = E_SERIES.quick_scan
FULL_SCAN = list(range(0x00, 0x80))


def module_name(addr: int, table: ChassisTable = E_SERIES) -> tuple[str, bool]:
    """Return ``(label, verified)`` for ``addr`` in ``table`` (default E-series)."""
    return table.name(addr)
